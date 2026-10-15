"""Exercise source preparation in temporary synthetic Steam installations."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile


SOURCE_SCRIPT = Path(os.environ["DST_SETUP_SCRIPT"]) if os.environ.get("DST_SETUP_SCRIPT") else None
SOURCE_SH_SCRIPT = (
    Path(os.environ["DST_SETUP_SH_SCRIPT"])
    if os.environ.get("DST_SETUP_SH_SCRIPT")
    else (SOURCE_SCRIPT.with_name("setup_raw.sh") if SOURCE_SCRIPT and SOURCE_SCRIPT.with_name("setup_raw.sh").is_file() else None)
)
POWERSHELL = os.environ.get("DST_TEST_POWERSHELL") or shutil.which("pwsh") or shutil.which("powershell")
BASH = shutil.which("bash")
FILES = ("class.lua", "entityscript.lua", "components/example.lua", "prefabs/example.lua")
OTHER_DRIVE_TEMP = os.environ.get("DST_TEST_OTHER_DRIVE_TEMP")


@unittest.skipUnless(POWERSHELL and SOURCE_SCRIPT and SOURCE_SCRIPT.is_file(), "set DST_SETUP_SCRIPT to an installed Skill setup_raw.ps1")
class SourcePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dst-setup-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "wiki workspace"
        self.script = self.project / "scripts/setup_raw.ps1"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(SOURCE_SCRIPT, self.script)
        self.game = self.root / "Steam Library/steamapps/common/Don't Starve Together"
        self.game.mkdir(parents=True)
        self.current = self.project / "raw/current"
        self.archives = self.project / "raw/archive"
        self.zip = self.game / "data/databundles/scripts.zip"
        self.zip.parent.mkdir(parents=True)
        self.prepare_install("101")

    def prepare_install(self, build, files=FILES):
        manifest = self.game.parents[1] / "appmanifest_322330.acf"
        manifest.write_text(f'"AppState" {{ "buildid" "{build}" }}', encoding="utf-8")
        with zipfile.ZipFile(self.zip, "w") as archive:
            for name in files:
                archive.writestr("scripts/" + name, f"-- synthetic build {build}\n")

    def prepare_current(self, build="101", files=FILES):
        self.current.mkdir(parents=True)
        (self.current / "BUILD.txt").write_text(build + "\n", encoding="ascii")
        for name in files:
            path = self.current / "scripts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("-- previous snapshot\n", encoding="utf-8")

    def run_setup(self, *options, knowledge_root=None, game_path=None, steam_path=None):
        command = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script),
                   "-KnowledgeRoot", str(self.project if knowledge_root is None else knowledge_root)]
        if steam_path is not None:
            command.extend(["-SteamPath", str(steam_path)])
        if game_path is not None or steam_path is None:
            command.extend(["-GamePath", str(self.game if game_path is None else game_path)])
        result = subprocess.run(
            [*command, *options], cwd=self.root,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
        return result.returncode, result.stdout.decode("utf-8", errors="replace")

    def run_in_session(self, *arguments):
        args = " ".join(arguments)
        command = ("$ProgressPreference='Continue'; "
                   f"try {{ & \"{self.script}\" {args} }} catch {{ }}; "
                   "Write-Output ('PREF=' + $ProgressPreference)")
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
        )
        return result.returncode, result.stdout.decode("utf-8", errors="replace")

    def assert_no_staging(self):
        self.assertEqual(list((self.project / "raw").glob(".setup-*")), [])

    def test_progress_preference_restored_after_failure_and_success(self):
        code, output = self.run_in_session('-KnowledgeRoot "relative"')
        self.assertIn("PREF=Continue", output)
        code, output = self.run_in_session(
            f'-KnowledgeRoot "{self.project}"', f'-GamePath "{self.game}"')
        self.assertEqual(code, 0, output)
        self.assertIn("PREF=Continue", output)

    def test_first_install_prepares_source(self):
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")
        self.assertTrue(all((self.current / "scripts" / file).is_file() for file in FILES))
        self.assertFalse(self.archives.exists())
        self.assert_no_staging()

    def test_same_build_skips_without_changing_snapshot(self):
        self.prepare_current()
        before = (self.current / "scripts/class.lua").read_bytes()
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertIn("[Skip]", output)
        self.assertEqual((self.current / "scripts/class.lua").read_bytes(), before)
        self.assertFalse(self.archives.exists())
        self.assert_no_staging()

    def test_update_keeps_old_snapshot_and_existing_archive(self):
        self.prepare_current()
        existing_archive = self.archives / "build-101"
        existing_archive.mkdir(parents=True)
        marker = existing_archive / "keep.txt"
        marker.write_text("older archive", encoding="utf-8")
        self.prepare_install("102")
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "102")
        self.assertEqual(marker.read_text(), "older archive")
        new_archives = [p for p in self.archives.iterdir() if p != existing_archive]
        self.assertEqual(len(new_archives), 1)
        self.assertEqual((new_archives[0] / "scripts/class.lua").read_text(), "-- previous snapshot\n")
        self.assert_no_staging()

    def test_force_preserves_same_build_snapshot(self):
        self.prepare_current()
        code, output = self.run_setup("-Force")
        self.assertEqual(code, 0, output)
        self.assertNotIn("[Skip]", output)
        self.assertEqual((self.archives / "build-101/scripts/class.lua").read_text(), "-- previous snapshot\n")
        self.assert_no_staging()

    def test_incomplete_same_build_gets_repaired(self):
        self.prepare_current(files=("class.lua",))
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertNotIn("[Skip]", output)
        self.assertTrue(all((self.current / "scripts" / file).is_file() for file in FILES))
        self.assertTrue((self.archives / "build-101/scripts/class.lua").is_file())
        self.assert_no_staging()

    def test_failed_preparations_preserve_current(self):
        for failure in ("missing", "corrupt", "incomplete"):
            with self.subTest(failure=failure):
                self.prepare_install("102")
                if not self.current.exists():
                    self.prepare_current()
                if failure == "missing":
                    self.zip.unlink()
                elif failure == "corrupt":
                    self.zip.write_bytes(b"not a zip file")
                else:
                    self.prepare_install("102", files=("class.lua",))
                code, output = self.run_setup()
                self.assertNotEqual(code, 0, output)
                self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")
                self.assertEqual((self.current / "scripts/class.lua").read_text(), "-- previous snapshot\n")
                self.assertFalse(self.archives.exists())
                self.assert_no_staging()

    def test_snapshot_without_build_is_preserved(self):
        self.prepare_current()
        (self.current / "BUILD.txt").unlink()
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertEqual((self.archives / "build-unidentified/scripts/class.lua").read_text(), "-- previous snapshot\n")
        self.assert_no_staging()

    def assert_current_preserved(self):
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")
        self.assertEqual((self.current / "scripts/class.lua").read_text(), "-- previous snapshot\n")
        self.assertFalse(self.archives.exists())
        self.assert_no_staging()

    def test_relative_paths_fail_before_snapshot_changes(self):
        self.prepare_current()
        paths = ["relative/path"]
        if os.name == "nt":
            paths.extend([f"{self.root.drive}relative", r"\root-relative"])
        for path in paths:
            for argument, expected in (("knowledge_root", "KnowledgeRoot"),
                                       ("game_path", "GamePath"), ("steam_path", "SteamPath")):
                with self.subTest(argument=argument, path=path):
                    code, output = self.run_setup(**{argument: path})
                    self.assertNotEqual(code, 0, output)
                    self.assertIn(f"{expected} must be absolute.", output)
                    self.assert_current_preserved()
        self.assertFalse((self.root / "relative").exists())

    def test_missing_or_file_install_paths_give_focused_errors(self):
        self.prepare_current()
        file_path = self.root / "not a directory"
        file_path.write_text("keep", encoding="ascii")
        for path in (self.root / "missing directory", file_path):
            for argument, expected in (("game_path", "Game"), ("steam_path", "Steam")):
                with self.subTest(argument=argument, path=path):
                    code, output = self.run_setup(**{argument: path})
                    self.assertNotEqual(code, 0, output)
                    self.assertIn(f"{expected} path not found:", output)
                    self.assert_current_preserved()
        self.assertEqual(file_path.read_text(), "keep")

    def test_explicit_steam_path_finds_game(self):
        code, output = self.run_setup(steam_path=self.game.parents[2])
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")

    def test_explicit_game_path_takes_precedence_over_unused_steam_path(self):
        code, output = self.run_setup(game_path=self.game, steam_path="relative/unused")
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")

    def test_libraryfolders_discovers_separate_game_library(self):
        steam_root = self.root / "Steam client"
        steamapps = steam_root / "steamapps"
        steamapps.mkdir(parents=True)
        library = str(self.game.parents[2]).replace("\\", "\\\\")
        (steamapps / "libraryfolders.vdf").write_text(
            f'"libraryfolders" {{ "0" {{ "path" "{library}" }} }}', encoding="utf-8")
        code, output = self.run_setup(steam_path=steam_root)
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")

    def test_unknown_build_does_not_skip_unknown_snapshot(self):
        self.prepare_current(build="unknown")
        (self.game.parents[1] / "appmanifest_322330.acf").unlink()
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertNotIn("[Skip]", output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "unknown")
        self.assertEqual((self.archives / "build-unknown/scripts/class.lua").read_text(),
                         "-- previous snapshot\n")
        self.assert_no_staging()

    @unittest.skipUnless(os.name == "nt" and OTHER_DRIVE_TEMP,
                         "set DST_TEST_OTHER_DRIVE_TEMP to a writable directory on another drive")
    def test_script_and_game_on_different_drives(self):
        other_parent = Path(OTHER_DRIVE_TEMP)
        self.assertTrue(other_parent.is_absolute() and other_parent.is_dir())
        self.assertNotEqual(other_parent.drive.lower(), self.root.drive.lower())
        with tempfile.TemporaryDirectory(prefix="dst-setup-cross-drive-", dir=other_parent) as directory:
            other_root = Path(directory)
            self.game = other_root / "Steam Library/steamapps/common/Don't Starve Together"
            self.game.mkdir(parents=True)
            self.zip = self.game / "data/databundles/scripts.zip"
            self.zip.parent.mkdir(parents=True)
            self.prepare_install("101")
            self.prepare_current()
            self.prepare_install("102")
            game_before = {p.relative_to(other_root): p.read_bytes()
                           for p in other_root.rglob("*") if p.is_file()}
            steam_root = self.root / "Steam client"
            steamapps = steam_root / "steamapps"
            steamapps.mkdir(parents=True)
            library = str(self.game.parents[2]).replace("\\", "\\\\")
            (steamapps / "libraryfolders.vdf").write_text(
                f'"libraryfolders" {{ "0" {{ "path" "{library}" }} }}', encoding="utf-8")

            for location in (self.project, other_root / "knowledge with spaces"):
                with self.subTest(knowledge_drive=location.drive):
                    location.mkdir(parents=True, exist_ok=True)
                    code, output = self.run_setup(knowledge_root=location)
                    self.assertEqual(code, 0, output)
                    current = location / "raw/current"
                    self.assertEqual((current / "BUILD.txt").read_text().strip(), "102")
                    self.assertTrue(all((current / "scripts" / name).is_file() for name in FILES))
                    before = {p.relative_to(current): p.read_bytes()
                              for p in current.rglob("*") if p.is_file()}
                    code, output = self.run_setup(knowledge_root=location, steam_path=steam_root)
                    self.assertEqual(code, 0, output)
                    self.assertIn("[Skip]", output)
                    self.assertEqual(before, {p.relative_to(current): p.read_bytes()
                                              for p in current.rglob("*") if p.is_file()})
                    self.assertEqual(list((location / "raw").glob(".setup-*")), [])

            archived = self.archives / "build-101/scripts/class.lua"
            self.assertEqual(archived.read_text(), "-- previous snapshot\n")
            # Use script-side Steam metadata to extract from the other drive.
            code, output = self.run_setup("-Force", steam_path=steam_root)
            self.assertEqual(code, 0, output)
            self.assertNotIn("[Skip]", output)
            self.assertTrue((self.archives / "build-102/scripts/class.lua").is_file())
            self.assert_no_staging()
            self.assertEqual(game_before, {p: (other_root / p).read_bytes() for p in game_before})


@unittest.skipUnless(os.name == "posix" and BASH and SOURCE_SH_SCRIPT and SOURCE_SH_SCRIPT.is_file(),
                     "set DST_SETUP_SH_SCRIPT (or DST_SETUP_SCRIPT alongside setup_raw.sh) on POSIX")
class PosixSourcePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dst-setup-sh-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / "wiki workspace"
        self.script = self.project / "scripts/setup_raw.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(SOURCE_SH_SCRIPT, self.script)
        self.game = self.root / "Steam Library/steamapps/common/Don't Starve Together"
        self.game.mkdir(parents=True)
        self.current = self.project / "raw/current"
        self.archives = self.project / "raw/archive"
        self.zip = self.game / "data/databundles/scripts.zip"
        self.zip.parent.mkdir(parents=True)
        self.prepare_install("101")

    def prepare_install(self, build, files=FILES, zip_path=None):
        manifest = self.game.parents[1] / "appmanifest_322330.acf"
        manifest.write_text(f'"AppState" {{ "buildid" "{build}" }}\n', encoding="utf-8")
        target_zip = self.zip if zip_path is None else zip_path
        target_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target_zip, "w") as archive:
            for name in files:
                archive.writestr("scripts/" + name, f"-- synthetic build {build}\n")

    def prepare_current(self, build="101", files=FILES):
        self.current.mkdir(parents=True, exist_ok=True)
        (self.current / "BUILD.txt").write_text(build + "\n", encoding="ascii")
        for name in files:
            path = self.current / "scripts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("-- previous snapshot\n", encoding="utf-8")

    def run_setup(self, *options, knowledge_root=None, game_path=None, steam_path=None):
        command = [BASH, str(self.script),
                   "--knowledge-root", str(self.project if knowledge_root is None else knowledge_root)]
        if steam_path is not None:
            command.extend(["--steam-path", str(steam_path)])
        if game_path is not None or steam_path is None:
            command.extend(["--game-path", str(self.game if game_path is None else game_path)])
        result = subprocess.run(
            [*command, *options], cwd=self.root,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
        return result.returncode, result.stdout.decode("utf-8", errors="replace")

    def assert_no_staging(self):
        raw_dir = self.project / "raw"
        if raw_dir.exists():
            self.assertEqual(list(raw_dir.glob(".setup-*")), [])

    def test_first_install_and_skip_and_update_and_force(self):
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")
        self.assertTrue(all((self.current / "scripts" / file).is_file() for file in FILES))
        self.assert_no_staging()

        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertIn("[Skip]", output)

        existing_archive = self.archives / "build-101"
        existing_archive.mkdir(parents=True)
        (existing_archive / "keep.txt").write_text("older archive", encoding="utf-8")
        self.prepare_install("102")
        code, output = self.run_setup()
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "102")
        self.assertEqual((existing_archive / "keep.txt").read_text(), "older archive")
        self.assertEqual(len(list(self.archives.iterdir())), 2)

        code, output = self.run_setup("--force")
        self.assertEqual(code, 0, output)
        self.assertNotIn("[Skip]", output)
        self.assertTrue((self.archives / "build-102/scripts/class.lua").is_file())
        self.assert_no_staging()

    def test_macos_app_bundle_and_vdf_discovery(self):
        self.zip.unlink()
        app_zip = self.game / "dontstarve_steam.app/Contents/data/databundles/scripts.zip"
        self.prepare_install("202", zip_path=app_zip)
        steam_root = self.root / "Steam Client"
        (steam_root / "steamapps").mkdir(parents=True)
        library = str(self.game.parents[2])
        (steam_root / "steamapps/libraryfolders.vdf").write_text(
            f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{library}"\n  }}\n}}\n',
            encoding="utf-8",
        )
        code, output = self.run_setup(steam_path=steam_root)
        self.assertEqual(code, 0, output)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "202")
        self.assertTrue((self.current / "scripts/class.lua").is_file())
        self.assert_no_staging()

    def test_bad_layout_and_relative_path_preserve_existing_snapshot(self):
        self.prepare_current(build="101")
        self.prepare_install("103", files=("class.lua",))
        code, output = self.run_setup()
        self.assertNotEqual(code, 0)
        self.assertEqual((self.current / "BUILD.txt").read_text().strip(), "101")
        self.assert_no_staging()

        code, output = self.run_setup(knowledge_root="relative/path")
        self.assertNotEqual(code, 0)
        self.assertIn("absolute", output.lower())


if __name__ == "__main__":
    unittest.main()
