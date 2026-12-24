"""Developer-only cross-platform QA. Never check out the evidence branch."""

import argparse
import io
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import tarfile
from zipfile import BadZipFile, ZipFile

import handoff_data as data
from handoff_data import Failure, require

REPO = Path(__file__).resolve().parents[3]
CODE = "refs/heads/integration/cross-platform"
QA = "refs/heads/qa/cross-platform"
ALLOWED = {"task.json", "mac.zip", "windows.zip"}
PHASES = {"waiting_windows", "windows_failed", "waiting_mac", "mac_failed", "matched"}


def git(*args, raw=None):
    result = subprocess.run(["git", *args], cwd=REPO, input=raw, capture_output=True, timeout=120)
    if result.returncode:
        # Never relay a remote URL, auth prompt or user path in a QA report.
        raise Failure("push_rejected_check_status" if args[0] == "push" else "git_failed")
    return result.stdout


def fetch():
    refs = {name: oid for oid, name in (line.split() for line in
            git("ls-remote", "--refs", "origin", CODE, QA).decode().splitlines())}
    require(CODE in refs, "integration_missing")
    git("fetch", "--no-tags", "--no-write-fetch-head", "origin", *refs)
    return refs[CODE], refs.get(QA)


def read_files(head):
    files = {}
    for line in git("ls-tree", head).decode().splitlines():
        meta, _, name = line.partition("\t")
        mode, kind, oid = meta.split()
        require(name in ALLOWED and mode == "100644" and kind == "blob"
                and int(git("cat-file", "-s", oid)) <= data.MAX_BYTES, "invalid_qa_tree")
        files[name] = git("cat-file", "blob", oid)
    return files


def publish(parent, files, message):
    # Build the exact tree without touching a checkout, index or local branch.
    require(set(files) <= ALLOWED and "task.json" in files, "unexpected_file")
    lines = []
    for name, raw in sorted(files.items()):
        require(len(raw) <= data.MAX_BYTES, "oversize_file")
        oid = git("hash-object", "-w", "--stdin", raw=raw).decode().strip()
        lines.append(f"100644 blob {oid}\t{name}\n")
    tree = git("mktree", raw="".join(lines).encode()).decode().strip()
    parents = ["-p", parent] if parent else []
    oid = git("commit-tree", tree, *parents, "-m", message).decode().strip()
    # A simultaneous writer creates a sibling, rejected by a normal push.
    git("push", "--no-follow-tags", "origin", f"{oid}:{QA}")
    return oid


def snapshot(revision, work, *, create):
    raw = git("-c", "core.autocrlf=false", "archive", "--format=zip", revision)
    src = work / "src"
    with ZipFile(io.BytesIO(raw)) as source:
        require(source.comment.decode() == revision, "revision_mismatch")
        if create:
            src.mkdir()
            source.extractall(src)
        expected = {item.filename for item in source.infolist() if not item.is_dir()}
        actual = {p.relative_to(src).as_posix() for p in src.rglob("*") if not p.is_dir()}
        require(actual == expected, "source_mismatch")
        for item in source.infolist():
            if not item.is_dir():
                file = src / item.filename
                if create and os.name == "posix" and (item.external_attr >> 16) & 0o111:
                    file.chmod(0o755)
                require(not file.is_symlink() and file.is_file()
                        and file.read_bytes() == source.read(item), "source_mismatch")
    return src / "cli"


def build(work, cli, host):
    env = os.environ.copy()
    for name in ("DST_NATIVE_RUN", "DST_TEST_BACKEND", "DST_TEST_STUB", "PYTHONOPTIMIZE"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = (["pwsh", "-NoProfile", "-File", "scripts/package/build-windows.ps1", "-Run"]
               if host == "windows" else ["bash", "scripts/package/build-macos.sh"])
    log = work / "build.log"
    print(f"Build log: {log}", file=sys.stderr)
    with log.open("xb") as stream:
        result = subprocess.run([*command, str(work / "build")], cwd=cli, env=env,
                                stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        tail = log.read_bytes()[-8192:]
        for code in ("preflight_directory_failed", "preflight_uv_failed"):
            if code.encode() in tail:
                raise Failure(code)
        raise Failure("build_failed")


FAILURES = {
    "preflight_directory_failed", "preflight_uv_failed", "build_failed", "invalid_work_path",
    "revision_mismatch", "source_mismatch", "incomplete_verification", "missing_archive",
    "archive_mismatch", "manifest_mismatch", "runtime_mismatch", "incomplete_qa", "selftest_failed",
    "invalid_selftest", "sample_mismatch", "invalid_sample", "exchange_size", "invalid_exchange",
    "missing_receipt", "receipt_mismatch", "mac_archive_mismatch", "git_failed", "local_error",
}


def validate_task(task, files):
    phase = task["phase"]
    hosts = {"mac"} if phase in ("waiting_windows", "windows_failed") else {"mac", "windows"}
    fields = {"schema", "phase", "revision", "tree"} | hosts
    if phase in ("mac_failed", "windows_failed"):
        fields.add("failure")
        require(isinstance(task.get("failure"), str) and task["failure"] in FAILURES, "invalid_failure")
    if phase == "matched":
        fields.add("reverse_checks")
        require(task.get("reverse_checks") == len(data.PEER), "invalid_summary")
    require(set(task) == fields and phase in PHASES and type(task["schema"]) is int and task["schema"] == 1
            and all(re.fullmatch("[0-9a-f]{40}", task[key]) for key in ("revision", "tree")), "invalid_task")
    require(set(files) == {"task.json"} | {host + ".zip" for host in hosts}, "unexpected_file")
    for host in hosts:
        summary = task[host]
        win = host == "windows"
        require(set(summary) == {"archive", "verified", "exchange", "checks", "provenance"} | ({"qa"} if win else set())
                and summary["provenance"] in ("legacy", "built")
                and re.fullmatch("[0-9a-f]{64}", summary["archive"])
                and type(summary["verified"]) is int and summary["verified"] >= (83 if win else 84)
                and summary["checks"] == len(data.PEER if win else data.LOCAL)
                and (not win or summary["qa"] == 31), "invalid_summary")
        raw = files[host + ".zip"]
        require(data.digest(raw) == summary["exchange"], "exchange_mismatch")
        data.samples(raw, host)


def load(head):
    files = read_files(head)
    task = json.loads(files["task.json"])
    validate_task(task, files)
    return task, files


def save(head, task, files):
    files["task.json"] = data.encode(task)
    validate_task(task, files)
    return publish(head, files, f"QA {task['revision'][:12]} {task['phase']}")


def prepare(work, host, revision, reuse):
    # Reject redirects before writing even the first source file or build log.
    require(".." not in work.parts, "invalid_work_path")
    for path in (*reversed(work.parents), work, work / "src", work / "build"):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (sys.platform == "darwin" and path in (Path("/tmp"), Path("/var")) and info.st_uid == 0
                and path.resolve(strict=True) == Path("/private") / path.name):
            continue
        require(stat.S_ISDIR(info.st_mode) and not (getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT), "invalid_work_path")
    if not reuse:
        require(not re.search(r"[\s,]", str(work)), "invalid_work_path")
        try:
            work.mkdir()
        except OSError as exc:
            raise Failure("preflight_directory_failed") from exc
    require(work.is_dir() and not work.is_symlink(), "invalid_work_path")
    cli = snapshot(revision, work, create=not reuse)
    if not reuse:
        build(work, cli, host)


def provenance(work, revision, archive, fresh, trust_legacy):
    """Prevent accidental mixing of a source snapshot and a different successful build."""
    path = work / "build/handoff.json"
    receipt = {"revision": revision, "archive": archive}
    if fresh:
        with path.open("xb") as stream:
            stream.write(data.encode(receipt))
    elif not path.exists():
        require(trust_legacy, "missing_receipt")
        return "legacy"
    require(json.loads(path.read_bytes()) == receipt, "receipt_mismatch")
    return "built"


def execute(args):
    code, head = fetch()
    task, files = load(head) if head else (None, {})
    if args.action == "status":
        return {"integration": code, "qa": head, "task": task}
    host = "windows" if args.action == "windows" else "mac"
    require((platform.system(), platform.machine().lower()) == data.HOSTS[host], "wrong_host")
    work = (args.completed or args.work).absolute()
    if args.action == "mac":
        require(not task or task["phase"] == "matched" or args.replace == head, "task_active")
        revision = args.revision or code
        require(re.fullmatch("[0-9a-f]{40}", revision), "invalid_revision")
        task = {"schema": 1, "revision": revision, "phase": "waiting_windows"}
        files = {}
    else:
        allowed = ({"waiting_windows", "windows_failed"} if host == "windows"
                   else {"waiting_mac", "mac_failed"})
        require(task and task["phase"] in allowed, "no_pending_task")
        revision = task["revision"]
    git("merge-base", "--is-ancestor", revision, code)
    tree = git("rev-parse", revision + "^{tree}").decode().strip()
    require(task.setdefault("tree", tree) == tree, "tree_mismatch")

    try:
        prepare(work, host, revision, args.completed is not None)
        verified = json.loads((work / "build/verify/verified.json").read_bytes())
        origin = provenance(work, revision, verified["archive"], args.completed is None, args.trust_legacy_build)
        peer = None if args.action == "mac" else files["mac.zip" if host == "windows" else "windows.zip"]
        summary, raw = data.run(work, host, peer)
        require(summary["archive"] == verified["archive"], "receipt_mismatch")
        if args.action == "finish":
            require(summary["archive"] == task["mac"]["archive"]
                    and origin == task["mac"]["provenance"], "mac_archive_mismatch")
            task["reverse_checks"] = summary["checks"]
            task["phase"] = "matched"
        else:
            files[host + ".zip"] = raw
            task[host] = dict(summary, provenance=origin, exchange=data.digest(raw))
            if host == "windows":
                task["phase"] = "waiting_mac"
    except (Failure, OSError, ValueError, TypeError, KeyError, BadZipFile, tarfile.TarError, subprocess.SubprocessError) as exc:
        if args.action != "mac":
            code = str(exc) if isinstance(exc, Failure) and str(exc) in FAILURES else "local_error"
            task.update(phase=host + "_failed", failure=code)
            save(head, task, files)
        raise
    task.pop("failure", None)
    return {"qa": save(head, task, files), "task": task}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    for action in ("mac", "windows", "finish"):
        cmd = commands.add_parser(action)
        paths = cmd.add_mutually_exclusive_group(required=True)
        cmd.add_argument("--trust-legacy-build", action="store_true",
                         help="explicitly trust a pre-handoff build without a local receipt")
        paths.add_argument("--completed", type=Path, help="existing trusted directory with src/ and build/")
        if action != "finish":
            paths.add_argument("--work", type=Path, help="new directory under a writable build root")
        if action == "mac":
            cmd.add_argument("--revision", help="full integration commit, defaults to remote tip")
            cmd.add_argument("--replace", help="explicitly supersede an open task at this QA commit")
    args = parser.parse_args()
    try:
        print(json.dumps(execute(args)))
        return 0
    except (Failure, OSError, ValueError, TypeError, KeyError, BadZipFile, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        print(json.dumps({"error": str(exc) if isinstance(exc, Failure) else "local_error"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
