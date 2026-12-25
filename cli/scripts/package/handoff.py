"""Developer-only cross-platform QA. Never check out the evidence branch."""

import argparse
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
import zlib
from zipfile import BadZipFile, ZipFile

import handoff_data as data
from handoff_data import Failure, require
from dst_toolbox.assets import backend
from dst_toolbox.errors import Problem

REPO = Path(__file__).resolve().parents[3]
CODE = "refs/heads/integration/cross-platform"
QA = "refs/heads/qa/cross-platform"
ALLOWED = {"task.json", "mac.zip", "windows.zip"}
PREFLIGHT_CODES = {
    71: "preflight_directory_failed",
    72: "preflight_uv_failed",
    73: "preflight_junction_failed",
    74: "preflight_toolchain_failed",
    75: "preflight_shell_failed",
    76: "preflight_vc_failed",
}
PHASES = {"waiting_windows", "windows_failed", "waiting_mac", "mac_failed", "matched"}


def git(*args, raw=None):
    result = subprocess.run(["git", *args], cwd=REPO, input=raw, capture_output=True, timeout=120,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
    if result.returncode:
        # Never relay a remote URL, auth prompt or user path in a QA report.
        raise Failure("push_rejected_check_status" if args[0] == "push" else "git_failed")
    return result.stdout


def fetch():
    refs = {name: oid for oid, name in (line.split() for line in
            git("ls-remote", "--refs", "origin", CODE, QA).decode().splitlines())}
    require(CODE in refs, "integration_missing")
    # Fetch precisely the two advertised snapshots, ignoring suffix matches.
    oids = [refs[name] for name in (CODE, QA) if name in refs]
    require(all(re.fullmatch("[0-9a-f]{40}", oid) for oid in oids), "invalid_revision")
    git("fetch", "--no-tags", "--no-write-fetch-head", "--", "origin", *oids)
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
        actual = set()
        for path in src.rglob("*"):
            require(not data.is_link(path), "source_mismatch")
            if not path.is_dir():
                actual.add(path.relative_to(src).as_posix())
        require(actual == expected, "source_mismatch")
        for item in source.infolist():
            if not item.is_dir():
                file = src / item.filename
                if create and os.name == "posix" and (item.external_attr >> 16) & 0o111:
                    file.chmod(0o755)
                require(not file.is_symlink() and file.is_file()
                        and file.read_bytes() == source.read(item), "source_mismatch")
    return src / "cli"


def build(work, cli, host, revision=None):
    env = os.environ.copy()
    for name in ("DST_NATIVE_RUN", "DST_TEST_BACKEND", "DST_TEST_STUB", "PYTHONOPTIMIZE"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("DST_HANDOFF_SOURCE", None)
    if host == "windows" and revision:
        tree = git("rev-parse", revision + "^{tree}").decode().strip()
        env["DST_HANDOFF_SOURCE"] = f"{revision} {tree}"
    command = (["pwsh", "-NoProfile", "-NonInteractive", "-File", "scripts/package/build-windows.ps1", "-Run"]
               if host == "windows" else ["bash", "scripts/package/build-macos.sh"])
    log = work / "build.log"
    with log.open("xb") as stream:
        try:
            status = backend.invoke(Path(command[0]), cli, [*command[1:], str(work / "build")], 3600,
                                    stdout=stream, stderr=subprocess.STDOUT, env=env)
        except Problem as exc:
            if exc.code in {"backend_job_unavailable", "backend_unavailable"}:
                raise Failure(exc.code) from None
            raise Failure("build_timeout" if exc.code == "backend_timeout" else "build_failed") from None
    if status:
        raise Failure(PREFLIGHT_CODES.get(status, "build_failed"))


# Only failures from an actual run may advance a remote task.
RUN_FAILURES = {"build_failed", "build_timeout", "selftest_failed", "selftest_timeout", "invalid_selftest"}
FAILURES = RUN_FAILURES | {
    "preflight_directory_failed", "preflight_uv_failed", "invalid_work_path",
    "revision_mismatch", "source_mismatch", "incomplete_verification", "missing_archive",
    "archive_mismatch", "manifest_mismatch", "runtime_mismatch", "incomplete_qa",
    "sample_mismatch", "invalid_sample", "exchange_size", "invalid_exchange",
    "missing_receipt", "receipt_mismatch", "mac_archive_mismatch", "git_failed", "local_error",
}


def validate_task(task, files):
    phase = task.get("phase")
    require(isinstance(phase, str) and phase in PHASES, "invalid_task")
    hosts = {"mac"} if phase in ("waiting_windows", "windows_failed") else {"mac", "windows"}
    fields = {"schema", "phase", "revision", "tree"} | hosts
    if phase in ("mac_failed", "windows_failed"):
        fields.add("failure")
        require(isinstance(task.get("failure"), str) and task["failure"] in FAILURES, "invalid_failure")
    if phase == "matched":
        fields.add("reverse_checks")
        require(type(task.get("reverse_checks")) is int and task["reverse_checks"] == len(data.PEER), "invalid_summary")
    require(set(task) == fields and type(task["schema"]) is int and task["schema"] == 1
            and all(isinstance(task[key], str) and re.fullmatch("[0-9a-f]{40}", task[key])
                    for key in ("revision", "tree")), "invalid_task")
    require(set(files) == {"task.json"} | {host + ".zip" for host in hosts}, "unexpected_file")
    for host in hosts:
        summary = task[host]
        win = host == "windows"
        required = {"archive", "verified", "exchange", "checks", "provenance"} | ({"qa"} if win else set())
        require(isinstance(summary, dict) and set(summary) == required
                and summary["provenance"] in ("legacy", "built")
                and isinstance(summary["archive"], str) and re.fullmatch("[0-9a-f]{64}", summary["archive"])
                and type(summary["verified"]) is int and summary["verified"] >= data.VERIFY_MIN[host]
                and type(summary["checks"]) is int and summary["checks"] == len(data.PEER if win else data.LOCAL)
                and (not win or (type(summary["qa"]) is int and summary["qa"] == data.QA_CALLS)), "invalid_summary")
        raw = files[host + ".zip"]
        require(data.digest(raw) == summary["exchange"], "exchange_mismatch")
        data.samples(raw, host)


def load(head):
    files = read_files(head)
    require("task.json" in files, "invalid_task")
    task = data.decode(files["task.json"])
    validate_task(task, files)
    return task, files


def save(head, task, files):
    files["task.json"] = data.encode(task)
    validate_task(task, files)
    return publish(head, files, f"QA {task['revision'][:12]} {task['phase']}")


def prepare(work, host, revision, reuse):
    # Reject redirects before writing even the first source file or build log.
    require(".." not in work.parts, "invalid_work_path")
    for path in (work, work / "src", work / "build"):
        require(not data.is_link(path) and (not path.exists() or path.is_dir()), "invalid_work_path")
    if not reuse:
        require(not re.search(r"[\s,]", str(work)), "invalid_work_path")
        try:
            work.mkdir()
        except OSError as exc:
            raise Failure("preflight_directory_failed") from exc
    require(work.is_dir() and not work.is_symlink(), "invalid_work_path")
    cli = snapshot(revision, work, create=not reuse)
    if not reuse:
        build(work, cli, host, revision)


def provenance(work, revision, archive, fresh):
    """Prevent accidental mixing of a source snapshot and a different successful build."""
    path = work / "build/handoff.json"
    receipt = {"revision": revision, "archive": archive}
    require(not data.is_link(path), "invalid_work_path")
    if fresh:
        with path.open("xb") as stream:
            stream.write(data.encode(receipt))
    require(path.is_file(), "missing_receipt")
    require(data.decode(path.read_bytes()) == receipt, "receipt_mismatch")
    return "built"


def execute(args):
    code, head = fetch()
    # A replacement names the exact parent and never consumes the old payload.
    if args.action == "mac" and args.replace is not None:
        require(args.replace == head, "task_active")
        task, files = None, {}
    else:
        task, files = load(head) if head else (None, {})
    if args.action == "status":
        return {"integration": code, "qa": head, "task": task}
    host = "windows" if args.action == "windows" else "mac"
    require((platform.system(), platform.machine().lower()) == data.HOSTS[host], "wrong_host")
    work = (args.completed or args.work).absolute()
    if args.action == "mac":
        require(not task or task["phase"] == "matched", "task_active")
        revision = args.revision or code
        require(re.fullmatch("[0-9a-f]{40}", revision), "invalid_revision")
        task = {"schema": 1, "revision": revision, "phase": "waiting_windows"}
        files = {}
    else:
        allowed = ({"waiting_windows", "windows_failed"} if host == "windows"
                   else {"waiting_mac", "mac_failed"})
        require(task and task["phase"] in allowed, "no_pending_task")
        require(all(task[h]["provenance"] == "built" for h in data.HOSTS if h in task), "legacy_task")
        revision = task["revision"]
    git("merge-base", "--is-ancestor", revision, code)
    tree = git("rev-parse", revision + "^{tree}").decode().strip()
    require(task.setdefault("tree", tree) == tree, "tree_mismatch")

    try:
        prepare(work, host, revision, args.completed is not None)
        verified = data.verified_report(work)
        origin = provenance(work, revision, verified["archive"], args.completed is None)
        if args.action == "finish":
            require(verified["archive"] == task["mac"]["archive"], "mac_archive_mismatch")
        peer = None if args.action == "mac" else files["mac.zip" if host == "windows" else "windows.zip"]
        summary, raw = data.run(work, host, peer)
        require(summary["archive"] == verified["archive"], "receipt_mismatch")
        if args.action == "finish":
            task["reverse_checks"] = summary["checks"]
            task["phase"] = "matched"
        else:
            files[host + ".zip"] = raw
            task[host] = dict(summary, provenance=origin, exchange=data.digest(raw))
            if host == "windows":
                task["phase"] = "waiting_mac"
    except Failure as exc:
        if args.action != "mac" and str(exc) in RUN_FAILURES:
            failed = dict(task, phase=host + "_failed", failure=str(exc))
            try:
                save(head, failed, files.copy())
            except HANDOFF_ERRORS:
                print("failure_report_not_sent", file=sys.stderr)
        raise
    task.pop("failure", None)
    return {"qa": save(head, task, files), "task": task}


HANDOFF_ERRORS = (Failure, OSError, ValueError, TypeError, KeyError, BadZipFile, tarfile.TarError,
                  subprocess.SubprocessError, EOFError, RuntimeError, OverflowError, zlib.error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    for action in ("mac", "windows", "finish"):
        cmd = commands.add_parser(action)
        paths = cmd.add_mutually_exclusive_group(required=True)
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
    except HANDOFF_ERRORS as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, Failure) else "local_error"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
