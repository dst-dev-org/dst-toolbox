"""Run with Python 3.11+ on Apple Silicon. Only touch the disposable HOME."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import subprocess
import tarfile
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
CHECKS = "texture dxt5 lua local_atlas local-demo-roundtrip local-rig-roundtrip replace render".split()


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "macOS arm64")
class Install(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base / "用户 'A, B' $USER"
        self.home.mkdir()
        self.profile = self.home / ".zprofile"
        self.root = self.home / ".local/share/dst-toolbox"
        self.package = self.base / "候选包 1.tar.gz"

    def fixture(self, version="0.6.0", *, broken=False, extra=None, bad_link=False, before_output=""):
        data = {"checks": CHECKS if not broken else [], "available": True, "platform": "Darwin",
                "machine": "arm64", "system": "Darwin",
                "actions": ["doctor", "selftest", "assets.audit", "assets.anim.pack", "assets.anim.unpack"]}
        report = json.dumps({"passed": True, "code": "ok", "report_version": 1,
                             "cli_version": version, "command": "CMD", "data": data})
        script = '#!/bin/sh\n' + before_output + '\necho \'' + report.replace("CMD", "'\"$2\"'") + "'\n"
        files = {"dst-toolbox": script.encode(), "licenses/components.json": b"{}",
                 "_internal/PIL/.dylibs/libexample.dylib": b"example"}
        for name in ("ktech", "krane", "klei-scml-stage", "fullmoon-dst"):
            files["backend/" + name] = b"backend"
        link = "_internal/libexample.dylib"
        target = "../../escape" if bad_link else "PIL/.dylibs/libexample.dylib"
        manifest = {"cli_version": version, "platform": "macos-arm64", "channel": "local-preview",
                    "files": {k: sha256(v).hexdigest() for k, v in files.items()},
                    "components": "licenses/components.json", "links": {link: target}}
        files["manifest.json"] = json.dumps(manifest).encode()
        if extra:
            files[extra] = b"other"
        prefix = f"dst-toolbox-{version}-macos-arm64/"
        with tarfile.open(self.package, "w:gz") as tar:
            for name, body in files.items():
                info = tarfile.TarInfo(prefix + name)
                info.mode, info.size = 0o755, len(body)
                tar.addfile(info, BytesIO(body))
            info = tarfile.TarInfo(prefix + link)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
        self.pin()

    def pin(self):
        self.digest = sha256(self.package.read_bytes()).hexdigest()
        (self.base / "SHA256SUMS").write_text(f"{self.digest}  {self.package.name}\n")

    def call(self, action, *args, error=None):
        cmd = ["/bin/bash", str(HERE / "install.sh"), action]
        if action in ("install", "update") and "--package" not in args:
            cmd.extend(["--package", str(self.package)])
        env = dict(HOME=str(self.home), SHELL="/bin/zsh", PATH="/usr/bin:/bin", TMPDIR=str(self.base))
        result = subprocess.run(cmd + list(args), env=env, cwd=self.base, timeout=60,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2 if error else 0, (result.stdout, result.stderr))
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        value = json.loads(result.stdout)
        self.assertEqual(value["passed"], not error)
        self.assertEqual(value["code"], error or "ok")
        return value

    def test_lifecycle_and_profile(self):
        self.profile.write_bytes(b"# user settings")
        self.fixture()
        self.call("install")
        initial = (self.root / "current").resolve()
        self.call("install")
        self.assertEqual(self.profile.read_text().count("dst-toolbox/current"), 1)
        self.assertEqual(self.call("status")["version"], "0.6.0")
        with self.profile.open("a") as file:
            file.write("export KEEP=1\n")
        self.fixture("0.7.0")
        self.call("update")
        self.assertEqual(self.call("status")["version"], "0.7.0")
        self.call("rollback")
        self.assertEqual(initial, (self.root / "current").resolve())
        self.call("uninstall")
        self.assertFalse(self.root.exists())
        self.assertEqual(self.profile.read_text(), "# user settings\nexport KEEP=1\n")
        self.call("uninstall")

    def test_failure_preserves_current(self):
        self.fixture()
        self.call("install", "--no-path")
        self.fixture("0.6.1", broken=True)
        self.call("update", "--no-path", error="selftest_failed")
        self.fixture("0.5.1")
        self.call("update", "--no-path", error="downgrade")
        self.assertEqual(self.call("status")["version"], "0.6.0")
        self.call("rollback", error="no_previous")
        self.call("uninstall")
        self.assertFalse(self.profile.exists())

    def test_wrong_digest_or_unsafe_archive(self):
        self.fixture()
        self.call("install", "--sha256", "0" * 64, error="checksum_mismatch")
        self.call("install", "--package", "https://example.invalid/pkg", error="checksum_required")
        self.fixture(extra="../escape")
        self.call("install", error="invalid_archive")
        self.fixture(bad_link=True)
        self.call("install", error="invalid_archive")
        self.assertFalse(self.root.exists())
        self.assertFalse(self.profile.exists())

    def test_read_only_profile(self):
        self.profile.write_bytes(b"# locked")
        self.profile.chmod(0o444)
        self.fixture()
        self.call("install", error="profile_read_only")
        self.assertFalse(self.root.exists())
        self.assertEqual(self.profile.read_bytes(), b"# locked")
        self.call("install", "--no-path")
        self.call("uninstall")
        self.assertEqual(self.profile.read_bytes(), b"# locked")

    def test_changed_during_probe(self):
        self.fixture()
        self.call("install")
        retired = (self.root / "current").resolve()
        self.fixture("0.7.0")
        self.call("update")
        active = (self.root / "current").resolve()
        self.fixture("0.8.0", before_output='echo note > "$HOME"/.local/share/dst-toolbox/releases/' +
                     retired.name + '/user.txt')
        self.call("update", error="modified_install")
        self.assertEqual((retired / "user.txt").read_text(), "note\n")
        self.assertEqual((self.root / "current").resolve(), active)

    def test_unmanaged_or_modified(self):
        self.fixture()
        other = self.base / "other"
        other.mkdir()
        self.call("install", "--root", str(other), error="unmanaged_root")
        self.call("install", "--no-path")
        mine = self.root / "current/user.txt"
        mine.write_bytes(b"precious")
        self.call("uninstall", error="modified_install")
        self.assertEqual(mine.read_bytes(), b"precious")
        mine.unlink()
        (self.root / "current/dst-toolbox").write_bytes(b"modified")
        self.call("update", error="modified_install")

    def test_custom_root_and_same_version_replacement(self):
        folder = self.base / "portable"
        self.fixture()
        self.call("install", "--root", str(folder), "--no-path")
        before = (folder / "current").resolve()
        self.fixture(broken=True)
        self.call("install", "--root", str(folder), error="use_update")
        self.call("update", "--root", str(folder), error="selftest_failed")
        self.assertEqual((folder / "current").resolve(), before)
        self.call("uninstall", "--root", str(folder))
        self.assertFalse(self.profile.exists())

    @unittest.skipUnless(os.environ.get("DST_MAC_PACKAGE"), "use DST_MAC_PACKAGE for real archive")
    def test_real_package(self):
        path = Path(os.environ["DST_MAC_PACKAGE"]).resolve()
        self.call("install", "--package", str(path))
        found = subprocess.check_output(["/bin/zsh", "-fc", 'source "$HOME/.zprofile"; command -v dst-toolbox'],
                                        env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, text=True)
        self.assertEqual(found.strip(), str(self.root / "current/dst-toolbox"))
        self.assertEqual(len(list((self.root / "current/_internal").glob("*.dylib"))), 14)
        self.call("uninstall")
        self.assertFalse(self.profile.exists())


if __name__ == "__main__":
    unittest.main()
