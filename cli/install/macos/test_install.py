"""Run with Python 3.11+ on Apple Silicon. Only touch the disposable HOME."""
from hashlib import sha256
import fcntl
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

    def call(self, action, *args, error=None, **overrides):
        cmd = ["/bin/bash", str(HERE / "install.sh"), action]
        if action in ("install", "update") and "--package" not in args:
            cmd.extend(["--package", str(self.package)])
        env = dict(HOME=str(self.home), SHELL="/bin/zsh", PATH="/usr/bin:/bin", TMPDIR=str(self.base))
        env.update(overrides)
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

    def test_shell_and_encoding(self):
        self.fixture()
        sums = self.base / "SHA256SUMS"
        sums.write_bytes(b"\xef\xbb\xbf" + sums.read_bytes())
        report = self.call("install", PERL_UNICODE="SDA", PERLIO=":utf8",
                           HOME=str(self.home)+"/", SHELL="/bin/bash")
        self.assertEqual(report["root"], str(self.root))
        self.assertTrue((self.home / ".bash_profile").is_file())
        self.call("uninstall", "--root", str(self.root)+"/", PERL_UNICODE="A")
        self.assertFalse((self.home / ".bash_profile").exists())
        self.call("status", error="invalid_path", HOME="")
        self.assertIn("path_not_registered", self.call("install", SHELL="/bin/fish")["warnings"])
        self.assertFalse(self.profile.exists())
        self.call("uninstall")

    def test_profile_roundtrip(self):
        self.fixture()
        for data in (b"# no final newline", b"# windows\r\n", b"# mac\n"):
            self.profile.write_bytes(data)
            self.call("install")
            self.call("uninstall")
            self.assertEqual(self.profile.read_bytes(), data)
        self.profile.chmod(0o444)
        self.call("install", "--package", str(self.base / "absent"), error="profile_read_only")

    def test_profile_missing_last_newline(self):
        self.fixture()
        self.profile.write_bytes(b"# keep")
        self.call("install")
        self.profile.write_bytes(self.profile.read_bytes().removesuffix(b"\n"))
        self.call("uninstall")
        self.assertEqual(self.profile.read_bytes(), b"# keep")

    def test_regular_file_root_is_unmanaged(self):
        path = self.base / "user file"
        path.write_bytes(b"keep")
        for action in ("status", "uninstall", "install"):
            self.call(action, "--root", str(path), error="unmanaged_root")
            self.assertEqual(path.read_bytes(), b"keep")

    def test_lock_and_untracked_metadata(self):
        self.fixture()
        self.call("install")
        fd = os.open(self.root.parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.call("uninstall", error="install_busy")
        finally:
            os.close(fd)
        note = self.root / ".DS_Store"
        note.write_bytes(b"user")
        result = self.call("uninstall", error="unmanaged_root")
        self.assertIn(".DS_Store", result["detail"])
        self.assertEqual(note.read_bytes(), b"user")

    def test_third_version_and_repeated_rollback(self):
        for v in ("0.6.0", "0.7.0", "0.8.0"):
            self.fixture(v)
            self.call("update" if self.root.exists() else "install")
        self.assertEqual(len(list((self.root / "releases").iterdir())), 2)
        for expected in ("0.7.0", "0.8.0"):
            self.assertEqual(self.call("rollback")["version"], expected)
        self.call("uninstall")

    def instrument_update(self, point, effect, expected):
        # Inject failures only in a disposable copy, never in the real installer.
        script = (HERE / "install.sh").read_text()
        self.assertEqual(script.count(point), 1)
        interrupted = self.base / "interrupt.sh"
        interrupted.write_text(script.replace(point, point + "\n        " + effect))
        proc = subprocess.run(["/bin/bash", interrupted, "update", "--package", self.package],
                              env=dict(HOME=str(self.home), SHELL="/bin/zsh", TMPDIR=str(self.base)),
                              capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        return proc.stdout

    def interrupted_update(self, point):
        self.instrument_update(point, "require POSIX; POSIX::_exit(77);", 77)

    def test_new_files_on_both_sides_of_failed_upgrade(self):
        self.fixture()
        self.call("install")
        first = (self.root / "current").resolve()
        self.fixture("0.7.0")
        self.call("update")
        active = (self.root / "current").resolve()
        self.fixture("0.8.0")
        out = self.instrument_update('my $moved = rename $old_dir, "$work/retired";',
                                     'write_file("$work/retired/user.txt", "one");\n'
                                     'write_file("$root/current/late.txt", "two");', 2)
        report = json.loads(out)
        self.assertEqual((self.root / "current").resolve(), active)
        self.assertEqual((first / "user.txt").read_text(), "one")
        self.assertEqual(report["code"], "modified_install")
        saved = Path(report["recovery"])
        self.assertTrue(saved.is_relative_to(self.base))
        self.assertEqual([p.read_text() for p in saved.rglob("late.txt")], ["two"])

    def test_interrupted_update(self):
        for point, version, previous in (
            ("# The candidate may already have been visible to another caller. Never", "0.7.0", "0.6.0"),
            ("if ($fresh && $previous) {", "0.8.0", "0.7.0"),
            ('my $moved = rename $old_dir, "$work/retired";', "0.8.0", "0.7.0"),
        ):
            with self.subTest(point=point):
                self.fixture()
                self.call("install")
                self.fixture("0.7.0")
                self.call("update")
                self.fixture("0.8.0")
                self.interrupted_update(point)
                state = self.call("status")
                self.assertEqual((state["version"], state["previous"]), (version, previous))
                self.assertIn("interrupted_update", state["warnings"])
                self.assertEqual(self.call("rollback")["version"], previous)
                self.assertEqual(len(list((self.root / "releases").iterdir())), 2)
                self.call("uninstall")

    def test_failed_candidate_move_cancels_intent(self):
        self.fixture()
        self.call("install")
        self.fixture("0.7.0")
        out = self.instrument_update('begin_switch($work, $active, $previous, $pin, $candidate);',
                                     '$candidate = "$work/missing";', 2)
        self.assertEqual(json.loads(out)["code"], "write_failed")
        self.assertFalse((self.root / ".switch.json").exists())
        self.assertEqual(self.call("status")["version"], "0.6.0")
        self.call("uninstall")

    def test_recovery_preserves_changes(self):
        self.fixture()
        self.call("install")
        first = (self.root / "current").resolve()
        self.fixture("0.7.0")
        self.call("update")
        self.fixture("0.8.0")
        self.interrupted_update("if ($fresh && $previous) {")
        note = first / "notes.txt"
        note.write_text("keep")
        self.call("rollback", error="modified_install")
        self.assertEqual(note.read_text(), "keep")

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
