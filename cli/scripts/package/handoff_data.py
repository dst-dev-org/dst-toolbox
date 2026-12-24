"""Validate the small, closed set of selftest files used by the Git handoff."""

import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

FILES = {"demo.zip", "rig.zip", "equipped.zip", "icons.xml", "icons.tex", "icon.png", "frame.png"}
LOCAL = {"texture", "dxt5", "lua", "local_atlas", "local-demo-roundtrip",
         "local-rig-roundtrip", "replace", "render"}
PEER = LOCAL | {"peer_atlas", "compare-demo", "peer-demo-roundtrip", "compare-rig",
                "peer-rig-roundtrip", "compare-equipped", "peer_pixels"}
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


def validate(report, host, paired):
    expected = PEER if paired else LOCAL
    require(report["schema"] == 1 and report["kind"] == "selftest"
            and report["matched"] is (True if paired else None)
            and (report["platform"], report["machine"].lower()) == HOSTS[host]
            and set(report["checks"]) == expected and len(report["checks"]) == len(expected)
            and set(report["files"]) == FILES
            and re.fullmatch(r"[0-9][a-zA-Z0-9.+-]{0,48}", report["cli_version"]), "invalid_selftest")


def samples(raw, host, dest=None):
    """Never extract paths provided by a peer. Read only the seven documented names."""
    require(len(raw) <= MAX_BYTES, "exchange_size")
    with ZipFile(io.BytesIO(raw)) as archive:
        names = archive.namelist()
        require(len(names) == len(FILES) + 1 and set(names) == FILES | {"report.json"}
                and sum(i.file_size for i in archive.infolist()) <= MAX_BYTES, "invalid_exchange")
        report = json.loads(archive.read("report.json"))
        validate(report, host, host == "windows")
        for name in sorted(FILES):
            content = archive.read(name)
            require(digest(content) == report["files"][name], "sample_mismatch")
            if dest:
                (dest / name).write_bytes(content)
        if dest:
            (dest / "report.json").write_bytes(encode(report))
    return report


def exchange(folder, report, host):
    """Never send the build tree, arbitrary reports, paths or logs."""
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name in sorted(FILES):
            path = folder / name
            require(not path.is_symlink() and path.is_file() and path.stat().st_size <= MAX_BYTES,
                    "invalid_sample")
            archive.writestr(name, path.read_bytes())
        keys = ("schema", "kind", "platform", "machine", "cli_version", "matched", "checks", "files")
        archive.writestr("report.json", encode({k: report[k] for k in keys}))
    raw = output.getvalue()
    samples(raw, host)
    return raw


def runtime(work, host):
    from bundle import inventory

    build = work / "build"
    win = host == "windows"
    verified = json.loads((build / "verify/verified.json").read_bytes())
    calls = verified["calls"]
    require(calls == len(verified["checks"]) and calls >= (83 if win else 84), "incomplete_verification")
    packages = list((build / "output").glob("*-windows-x64.zip" if win else "*-macos-arm64.tar.gz"))
    require(len(packages) == 1, "missing_archive")
    package = packages[0]
    sha = digest(package.read_bytes())
    require(sha == verified["archive"], "archive_mismatch")
    root = build / "verify/只读 安装" / ("dst-toolbox" if win else package.name.removesuffix(".tar.gz"))
    exe = root / ("dst-toolbox.exe" if win else "dst-toolbox")
    # Bind the verified archive to the entire installed tree used for selftest.
    member = root.name + "/manifest.json"
    if win:
        with ZipFile(package) as archive:
            manifest_bytes = archive.read(member)
    else:
        with tarfile.open(package) as archive:
            manifest_bytes = archive.extractfile(member).read()
    require((root / "manifest.json").read_bytes() == manifest_bytes, "manifest_mismatch")
    manifest = json.loads(manifest_bytes)
    require(manifest["platform"] == ("windows-x64" if win else "macos-arm64")
            and inventory(root) == (manifest["files"], manifest["links"]), "runtime_mismatch")
    summary = {"archive": sha, "verified": calls}
    if win:
        qa = json.loads((build / "qa.json").read_bytes())
        require(qa["calls"] == len(qa["checks"]) == 31 and qa["skin_anim_preserved"] is True,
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
        result = subprocess.run(command, cwd=base, capture_output=True, timeout=300)
        with tempfile.NamedTemporaryFile(prefix="selftest-", suffix=".json", dir=work, delete=False) as log:
            log.write(result.stdout)
        require(not result.returncode and not result.stderr and result.stdout.count(b"\n") == 1,
                "selftest_failed")
        doc = json.loads(result.stdout)
        require(doc["passed"] is True and doc["code"] == "ok" and doc["command"] == "selftest"
                and doc["report_version"] == 1, "invalid_selftest")
        report = doc["data"]
        validate(report, host, peer is not None)
        summary["checks"] = len(report["checks"])
        if host == "mac" and peer:
            return summary, None
        return summary, exchange(base / "local", report, host)
