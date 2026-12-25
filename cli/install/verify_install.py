"""Maintainer check using a trusted native package and two separate Skill roots."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def repack(source, target):
    """Change only container metadata so update can exercise a same-version rebuild."""
    shutil.copyfile(source, target)
    if WINDOWS:
        with zipfile.ZipFile(target, "a") as archive:
            archive.comment += b" lifecycle-test"
    else:
        # MTIME is outside the gzip member data. Verify the expanded bytes too.
        with target.open("r+b") as file:
            file.seek(4)
            stamp = file.read(1)[0]
            file.seek(4)
            file.write(bytes([stamp ^ 1]))
        with gzip.open(source) as a, gzip.open(target) as b:
            if hashlib.file_digest(a, "sha256").digest() != hashlib.file_digest(b, "sha256").digest():
                raise ValueError("repacked payload changed")


def check(args, base):
    home = base / "home test"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home),
               TEMP=str(base), TMPDIR=str(base), TMP=str(base))
    tools = []
    if WINDOWS:
        shell = shutil.which(args.shell)
        if not shell:
            raise ValueError("PowerShell not found")
        # os.environ is case-insensitive on Windows. A plain dict copy is not.
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        root = home / "dst-toolbox"
        exe = root / "current/dst-toolbox.exe"
    else:
        env.update(PATH="/usr/bin:/bin", SHELL="/bin/zsh")
        root = home / ".local/share/dst-toolbox"
        exe = root / "current/dst-toolbox"

    for name in ("wiki", "mod"):
        src = getattr(args, name) / "scripts" / ("find_toolbox.ps1" if WINDOWS else "find_toolbox.sh")
        dest = base / name / "scripts" / src.name
        dest.parent.mkdir(parents=True)
        shutil.copyfile(src, dest)
        tools.append(dest)
    if digest(tools[0]) != digest(tools[1]):
        raise ValueError("the Skills have different copies of the discovery script")

    config = home / ".dst-wiki/config.json"
    config.parent.mkdir()
    original = b'{"knowledge_root":"unused","toolbox_root":"unused","keep":true}\n'
    config.write_bytes(original)
    calls = []

    def call(cmd, expected="ok", **extra):
        result = subprocess.run(cmd, cwd=base, env=env | extra, capture_output=True, timeout=300)
        if len(result.stdout.splitlines()) != 1:
            raise ValueError(f"invalid output at call {len(calls) + 1}, exit {result.returncode}")
        report = json.loads(result.stdout)
        ok = expected == "ok"
        if result.returncode != (0 if ok else 2) or report["passed"] is not ok or report["code"] != expected:
            raise ValueError(f"call {len(calls) + 1}: expected {expected}, got {report.get('code')}")
        calls.append(report["code"])
        return report

    def ps(script, command, expected, **extra):
        # Only constant options in -Command. Even PowerShell 5.1 reports non-ASCII paths in UTF-8.
        return call([shell, "-NoProfile", "-NonInteractive", "-Command",
                     "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
                     "& $env:CHECK_SCRIPT " + command + "; exit $LASTEXITCODE"],
                    expected, CHECK_SCRIPT=str(script), **extra)

    def install(action, package=None, sha="", expected="ok"):
        if WINDOWS:
            opts = "-NoPath -Action $env:CHECK_ACTION"
            if package:
                opts += " -Package $env:CHECK_PACKAGE -Sha256 $env:CHECK_SHA"
            return ps(HERE / "windows/install.ps1", opts, expected, CHECK_ACTION=action,
                      CHECK_PACKAGE=str(package or ""), CHECK_SHA=sha)
        opts = ["--package", package, "--sha256", sha] if package else []
        return call(["/bin/bash", HERE / "macos/install.sh", action, "--no-path", *opts], expected)

    def find(tool, action, expected="ok"):
        if WINDOWS:
            result = ps(tool, "-Action $env:CHECK_ACTION", expected, CHECK_ACTION=action)
        else:
            result = call(["/bin/bash", tool, "--action", action], expected)
        if expected == "ok":
            if result["source"] != "default" or Path(result["cli"]) != exe or result["action"] != action:
                raise ValueError("wrong executable, action or discovery source")
            return Path(result["cli"])
        if result.get("fallback") != "manual":
            raise ValueError("manual fallback missing")

    wiki, mod = tools
    for tool in tools:
        find(tool, "wiki.read", "cli_missing")
    package = args.package
    if digest(package) != args.sha256.lower():
        raise ValueError("wrong input checksum")
    first = install("install", package, args.sha256)
    if not first["changed"] or install("install", package, args.sha256)["changed"]:
        raise ValueError("install must be idempotent")
    page = base / "knowledge/wiki/reference/components/tiny.md"
    page.parent.mkdir(parents=True)
    (base / "knowledge/wiki/index.md").write_text("# Guide\n", encoding="utf-8")
    page.write_text("---\ntitle: tiny\ntype: component\n---\n# tiny\n## Demo\nExample only.\n"
                    "## 验证记录\nFixture only.\n", encoding="utf-8")
    doc = call([find(wiki, "wiki.read"), "--json", "wiki", "read", "reference/components/tiny#Demo",
                "--knowledge-root", base / "knowledge"])
    if doc["data"]["native_report"]["results"][0]["path"] != "reference/components/tiny.md":
        raise ValueError("wrong Wiki entry")
    tex = base / "demo.tex"
    # Use an ordinary project input, outside the managed installation and its current link.
    png = base / "input.png"
    shutil.copyfile(exe.resolve().parent / "examples/scml/art/body.png", png)
    call([find(mod, "assets.tex.pack"), "--json", "assets", "tex", "pack",
          png, "--compression", "rgba", "--out", tex])
    call([find(mod, "assets.validate"), "--json", "assets", "validate", tex])
    find(wiki, "no.such.action", "action_unavailable")
    install("update", package, "0" * 64, "checksum_mismatch")
    second = base / ("test.zip" if WINDOWS else "test.tar.gz")
    repack(package, second)
    if not install("update", second, digest(second))["changed"]:
        raise ValueError("expected a different archive")
    if install("status")["sha256"] != digest(second) or install("rollback")["sha256"] != first["sha256"]:
        raise ValueError("archive switch failed")
    call([find(mod, "selftest"), "--json", "selftest"])
    install("uninstall")
    if install("uninstall")["changed"] or exe.exists() or config.read_bytes() != original:
        raise ValueError("uninstall changed user files or left an active runtime")
    for tool in tools:
        find(tool, "wiki.read", "cli_missing")
    return {"passed": True, "calls": len(calls), "version": first["version"], "sha256": first["sha256"],
            "platform": "windows-x64" if WINDOWS else "macos-arm64", "helper": digest(wiki)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("package", "wiki", "mod"):
        parser.add_argument("--" + option, required=True, type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--shell", choices=("powershell", "pwsh"), default="powershell")
    with tempfile.TemporaryDirectory(prefix="dst-") as directory:
        output = check(parser.parse_args(), Path(directory).resolve())
    print(json.dumps(output))
