"""Two disposable clones and a local bare remote. Never contact the developer remote."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import handoff as flow
import handoff_data as data


def git(cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.PIPE).decode().strip()


class Branch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.origin = self.root / "remote"
        git(self.root, "init", "--bare", str(self.origin))
        self.repos = [self.root / name for name in ("mac", "windows")]
        for repo in self.repos:
            git(self.root, "init", str(repo))
            git(repo, "config", "user.email", "qa@example.invalid")
            git(repo, "config", "user.name", "local-qa")
            git(repo, "config", "commit.gpgsign", "false")
            git(repo, "remote", "add", "origin", str(self.origin))
        mac = self.repos[0]
        (mac / "source").write_text("pinned")
        git(mac, "add", "--chmod=+x", "source")
        git(mac, "commit", "-m", "fixture")
        git(mac, "push", "origin", "HEAD:refs/heads/integration/cross-platform")
        self.rev = git(mac, "rev-parse", "HEAD")
        self.enterContext(patch.object(flow, "REPO", mac))

    def test_concurrent_updates_never_replace_peer_or_local_state(self):
        mac, win = self.repos
        (mac / "private.log").write_text("local")
        git(mac, "add", "private.log")
        before = git(mac, "status", "--porcelain")
        self.assertEqual(flow.fetch(), (self.rev, None))
        payload = {"task.json": b"{}"}
        initial = flow.publish(None, payload, "initial")
        with patch.object(flow, "REPO", win):
            self.assertEqual(flow.fetch(), (self.rev, initial))
            self.assertEqual(flow.read_files(initial), payload)
            update = flow.publish(initial, {"task.json": b"new"}, "next")
        with self.assertRaises(data.Failure):
            flow.publish(initial, {"task.json": b"stale"}, "stale")
        with self.assertRaises(data.Failure):
            flow.publish(update, {"task.json": b"{}", "private.log": b"secret"}, "bad")
        self.assertEqual(flow.fetch(), (self.rev, update))
        self.assertEqual(git(mac, "status", "--porcelain"), before)
        self.assertEqual(git(mac, "rev-parse", "HEAD"), self.rev)
        self.assertEqual(git(mac, "rev-list", "--count", update), "2")
        self.assertEqual(git(mac, "ls-tree", "--name-only", update), "task.json")

    def test_wrong_snapshot(self):
        run = self.root / "work"
        run.mkdir()
        flow.snapshot(self.rev, run, create=True)
        if sys.platform != "win32":
            self.assertTrue((run / "src/source").stat().st_mode & 0o111)
        (run / "src/source").write_text("changed")
        with self.assertRaisesRegex(data.Failure, "source_mismatch"):
            flow.snapshot(self.rev, run, create=False)

    def test_end_to_end_with_pinned_revision_and_retry(self):
        from argparse import Namespace

        def invoke(action, place, **opts):
            args = Namespace(action=action, work=None, completed=self.root / place,
                             replace=None, revision=None, **opts)
            with patch.object(flow.platform, "system", return_value="Windows" if action == "windows" else "Darwin"), \
                    patch.object(flow.platform, "machine", return_value="AMD64" if action == "windows" else "arm64"):
                return flow.execute(args)

        def selftest(work, host, peer):
            paired = peer is not None
            if paired:
                data.samples(peer, "mac" if host == "windows" else "windows")
            result = {"archive": "a" * 64, "verified": 84 if host == "mac" else 83,
                      "checks": len(data.PEER if paired else data.LOCAL)}
            if host == "windows":
                result["qa"] = 31
            return result, None if paired and host == "mac" else fixture(work, host)

        for place in ("first", "second"):
            work = self.root / place
            work.mkdir()
            flow.snapshot(self.rev, work, create=True)
        with patch.object(data, "run", side_effect=selftest):
            first = invoke("mac", "first")
            self.assertEqual(first["task"]["phase"], "waiting_windows")
            with self.assertRaisesRegex(data.Failure, "task_active"):
                invoke("mac", "first")
            with self.assertRaisesRegex(data.Failure, "no_pending_task"):
                invoke("finish", "first")
            mac, win = self.repos
            (mac / "source").write_text("new tip")
            git(mac, "commit", "-am", "advance")
            git(mac, "push", "origin", "HEAD:refs/heads/integration/cross-platform")
            with patch.object(flow, "REPO", win):
                with patch.object(data, "run", side_effect=OSError("secret path")):
                    with self.assertRaises(OSError):
                        invoke("windows", "second")
                status = invoke("status", "second")
                self.assertNotIn("secret", json.dumps(status))
                self.assertEqual(status["task"]["phase"], "windows_failed")
                reply = invoke("windows", "second")
                self.assertEqual(reply["task"]["revision"], self.rev)
                self.assertNotIn("failure", reply["task"])
                self.assertEqual(reply["task"]["phase"], "waiting_mac")
                with self.assertRaisesRegex(data.Failure, "no_pending_task"):
                    invoke("windows", "second")
            finished = invoke("finish", "first")
            self.assertEqual(finished["task"]["phase"], "matched")
            self.assertEqual(set(flow.read_files(finished["qa"])), flow.ALLOWED)


def fixture(folder, host):
    contents = {}
    for name in data.FILES:
        (folder / name).write_bytes(b"test")
        contents[name] = data.digest(b"test")
    (folder / "private.log").write_text("secret")
    system, machine = data.HOSTS[host]
    windows = host == "windows"
    report = dict(schema=1, kind="selftest", matched=True if windows else None, files=contents,
                  checks=sorted(data.PEER if windows else data.LOCAL), cli_version="0.6.0.dev1",
                  platform=system, machine=machine, private="secret")
    return data.exchange(folder, report, host)


class Evidence(unittest.TestCase):
    def test_tamper_and_extra_member(self):
        from io import BytesIO
        from zipfile import ZipFile

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = fixture(folder, "mac")
        self.assertNotIn("private", data.samples(raw, "mac"))
        with self.assertRaises(data.Failure):
            data.samples(raw, "windows")
        for name in ("rig.zip", "../private.log"):
            buffer = BytesIO()
            with ZipFile(BytesIO(raw)) as source, ZipFile(buffer, "w") as dest:
                for entry in source.namelist():
                    if entry != name:
                        dest.writestr(entry, source.read(entry))
                dest.writestr(name, b"tampered")
            with self.assertRaises(data.Failure):
                data.samples(buffer.getvalue(), "mac")
