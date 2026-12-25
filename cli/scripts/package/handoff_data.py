"""Validate the small, closed set of selftest files used by the Git handoff."""

import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from dst_toolbox.assets.archive import members
from dst_toolbox.assets.files import is_link
from dst_toolbox.assets.json_fields import unique_fields
from dst_toolbox.errors import Problem
from dst_toolbox.selftest_contract import FIELDS, FILES as SAMPLE_NAMES, LOCAL, PEER

FILES = set(SAMPLE_NAMES)
VERIFY_MIN = {"windows": 83, "mac": 84}
QA_CALLS = 31
HOSTS = {"mac": ("Darwin", "arm64"), "windows": ("Windows", "amd64")}
MAX_BYTES = 1024 * 1024


class Failure(Exception):
    """Only fixed codes from this implementation may enter a remote report."""


def require(ok, code):
    if not ok:
        raise Failure(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def decode(raw):
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
        require(isinstance(doc, dict), "invalid_json")
        return doc
    except (Problem, ValueError, RecursionError):
        raise Failure("invalid_json") from None


def validate(report, host, paired):
    expected = PEER if paired else LOCAL
    require(isinstance(report, dict) and set(report) == FIELDS
            and type(report["schema"]) is int and report["schema"] == 1 and report["kind"] == "selftest"
            and report["matched"] is (True if paired else None)
            and isinstance(report["machine"], str)
            and (report["platform"], report["machine"].lower()) == HOSTS[host]
            and isinstance(report["checks"], list) and all(isinstance(c, str) for c in report["checks"])
            and set(report["checks"]) == expected and len(report["checks"]) == len(expected)
            and isinstance(report["files"], dict) and set(report["files"]) == FILES
            and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in report["files"].values())
            and isinstance(report["cli_version"], str)
            and re.fullmatch(r"[0-9][a-zA-Z0-9.+-]{0,48}", report["cli_version"]), "invalid_selftest")


def samples(raw, host, dest=None):
    """Validate the complete bounded snapshot before writing any files."""
    require(len(raw) <= MAX_BYTES, "exchange_size")
    try:
        contents = dict(members(raw, expected=FILES | {"report.json"}, max_expanded=MAX_BYTES))
    except Problem:
        raise Failure("invalid_exchange") from None
    report = decode(contents.pop("report.json"))
    validate(report, host, host == "windows")
    require({name: digest(content) for name, content in contents.items()} == report["files"], "sample_mismatch")
    if dest:
        for name, content in contents.items():
            (dest / name).write_bytes(content)
        (dest / "report.json").write_bytes(encode(report))
    return report


def exchange(folder, report, host):
    """Never send the build tree, arbitrary reports, paths or logs."""
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name in sorted(FILES):
            path = folder / name
            require(not is_link(path) and path.is_file() and path.stat().st_size <= MAX_BYTES,
                    "invalid_sample")
            archive.writestr(name, path.read_bytes())
        archive.writestr("report.json", encode({k: report[k] for k in FIELDS}))
    raw = output.getvalue()
    samples(raw, host)
    return raw


def regular(path):
    require(not is_link(path) and path.is_file(), "invalid_work_path")
    return path


def verified_report(work):
    return decode(regular(work / "build/verify/verified.json").read_bytes())


def runtime(work, host):
    from bundle import inventory

    build = work / "build"
    win = host == "windows"
    verified = verified_report(work)
    calls = verified["calls"]
    require(type(calls) is int and isinstance(verified["checks"], list)
            and calls == len(verified["checks"]) and calls >= VERIFY_MIN[host], "incomplete_verification")
    require(not is_link(build / "output"), "invalid_work_path")
    packages = list((build / "output").glob("*-windows-x64.zip" if win else "*-macos-arm64.tar.gz"))
    require(len(packages) == 1, "missing_archive")
    package = regular(packages[0])
    sha = digest(package.read_bytes())
    require(sha == verified["archive"], "archive_mismatch")
    root = build / "verify/只读 安装" / ("dst-toolbox" if win else package.name.removesuffix(".tar.gz"))
    exe = root / ("dst-toolbox.exe" if win else "dst-toolbox")
    # Bind the verified archive to the entire installed tree used for selftest.
    member = root.name + "/manifest.json"
    if win:
        with ZipFile(package) as archive:
            with archive.open(member) as stream:
                manifest_bytes = stream.read(MAX_BYTES + 1)
            require(len(manifest_bytes) <= MAX_BYTES, "manifest_mismatch")
    else:
        with tarfile.open(package) as archive:
            entry = archive.getmember(member)
            require(entry.isfile() and entry.size <= MAX_BYTES, "manifest_mismatch")
            manifest_bytes = archive.extractfile(entry).read(MAX_BYTES + 1)
    regular(exe)
    require(regular(root / "manifest.json").read_bytes() == manifest_bytes, "manifest_mismatch")
    manifest = decode(manifest_bytes)
    require(manifest["platform"] == ("windows-x64" if win else "macos-arm64")
            and inventory(root) == (manifest["files"], manifest["links"]), "runtime_mismatch")
    summary = {"archive": sha, "verified": calls}
    if win:
        qa = decode(regular(build / "qa.json").read_bytes())
        require(type(qa["calls"]) is int and isinstance(qa["checks"], list)
                and qa["calls"] == len(qa["checks"]) == QA_CALLS and qa["skin_anim_preserved"] is True,
                "incomplete_qa")
        summary["qa"] = qa["calls"]
    return exe, summary


def run(work, host, peer=None):
    exe, summary = runtime(work, host)
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        base = Path(scratch)
        command = [str(exe), "--json", "selftest", "--out", "local"]
        if peer:
            folder = base / "peer"
            folder.mkdir()
            samples(peer, "windows" if host == "mac" else "mac", folder)
            command += ["--compare", "peer"]
        try:
            result = subprocess.run(command, cwd=base, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise Failure("selftest_timeout") from None
        with tempfile.NamedTemporaryFile(prefix="selftest-", suffix=".json", dir=work, delete=False) as log:
            log.write(result.stdout)
        if result.stderr:
            with Path(log.name).with_suffix(".stderr").open("xb") as errors:
                errors.write(result.stderr)
        require(not result.returncode and not result.stderr and result.stdout.count(b"\n") == 1,
                "selftest_failed")
        # Only the running tool's response and generated samples belong to
        # this failure class. Local receipts and incoming samples stay local.
        try:
            doc = decode(result.stdout)
            require(doc.get("passed") is True and doc.get("code") == "ok" and doc.get("command") == "selftest"
                    and doc.get("report_version") == 1, "invalid_selftest")
            report = doc.get("data")
            validate(report, host, peer is not None)
            summary["checks"] = len(report["checks"])
            if host == "mac" and peer:
                return summary, None
            return summary, exchange(base / "local", report, host)
        except Failure as exc:
            raise Failure("invalid_selftest") from exc
