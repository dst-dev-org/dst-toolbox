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


def repack(source, target, generation):
    """Change only container metadata so update can exercise a same-version rebuild."""
    shutil.copyfile(source, target)
    if WINDOWS:
        with zipfile.ZipFile(target, "a") as archive:
            archive.comment += f" lifecycle-test-{generation}".encode("ascii")
    else:
        # MTIME is outside the gzip member data. Verify the expanded bytes too.
        with target.open("r+b") as file:
            file.seek(4)
            stamp = file.read(1)[0]
            file.seek(4)
            file.write(bytes([stamp ^ generation]))
        with gzip.open(source) as a, gzip.open(target) as b:
            if hashlib.file_digest(a, "sha256").digest() != hashlib.file_digest(b, "sha256").digest():
                raise ValueError("repacked payload changed")


def check(args, base):
    home = base / "用户 test"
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

    def call(cmd, expected="ok"):
        result = subprocess.run(cmd, cwd=base, env=env, capture_output=True, timeout=600,
                                creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
        context = f"call {len(calls) + 1}, exit {result.returncode}"
        if result.stderr:
            # Bound diagnostics from the isolated test, especially host startup failures.
            detail = " ".join(result.stderr[:384].decode("utf-8", "replace").split())
            raise ValueError(f"{context}: unexpected stderr: {detail}")
        try:
            text = result.stdout.decode("utf-8")
            if len(text.splitlines()) != 1:
                raise ValueError("expected one line")
            report = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{context}: invalid UTF-8 JSON") from exc
        ok = expected == "ok"
        if result.returncode != (0 if ok else 2) or report["passed"] is not ok or report["code"] != expected:
            raise ValueError(f"call {len(calls) + 1}: expected {expected}, got {report.get('code')}")
        calls.append(report["code"])
        return report

    def ps(script, options, expected):
        # Test each script's own encoding and exit status, including Windows PowerShell 5.1.
        return call([shell, "-NoProfile", "-NonInteractive", "-File", script, *options], expected)

    def install(action, package=None, sha="", expected="ok"):
        if WINDOWS:
            opts = ["-Package", package, "-Sha256", sha] if package else []
            report = ps(HERE / "windows/install.ps1", ["-NoPath", "-Action", action, *opts], expected)
        else:
            opts = ["--package", package, "--sha256", sha] if package else []
            report = call(["/bin/bash", HERE / "macos/install.sh", action, "--no-path", *opts], expected)
        if report.get("action") != action or Path(report["root"]) != root:
            raise ValueError(f"incorrect installation path or action at {action}")
        if report.get("warnings") or report.get("recovery"):
            raise ValueError(f"unexpected cleanup or recovery state at {action}")
        return report

    def find(tool, action, expected="ok"):
        if WINDOWS:
            result = ps(tool, ["-Action", action], expected)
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
    if install("status")["sha256"] != args.sha256.lower():
        raise ValueError("checksum failure changed installation")
    upgrades = []
    for generation in (1, 2):
        candidate = base / (f"test-{generation}.zip" if WINDOWS else f"test-{generation}.tar.gz")
        repack(package, candidate, generation)
        pin = digest(candidate)
        upgrades.append(pin)
        if not install("update", candidate, pin)["changed"] or install("status")["sha256"] != pin:
            raise ValueError(f"upgrade {generation} did not activate the expected archive")
    for pin in upgrades:
        if install("rollback")["sha256"] != pin:
            raise ValueError("rollback did not select the previous archive")
    call([find(mod, "selftest"), "--json", "selftest"])
    if not install("uninstall")["changed"] or install("uninstall")["changed"]:
        raise ValueError("uninstall must be idempotent")
    if exe.exists() or config.read_bytes() != original or (root.exists() and any(root.iterdir())):
        raise ValueError("uninstall changed user files or left an active runtime")
    if list(root.parent.glob(".dst-stage-*")) or list(home.glob(".dst-profile-*")):
        raise ValueError("uninstall left staging files")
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
