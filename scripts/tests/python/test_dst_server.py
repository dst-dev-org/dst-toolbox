"""Run with unittest discovery; no game files or network access needed."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

VERIFY = Path(__file__).resolve().parents[2] / "tools/verify"
sys.path.insert(0, str(VERIFY))
import dst_server_env as env
import run_dst_server as cli
from dst_server_protocol import Protocol

SNAP = "session/ABC/0000000002"


class Wire(unittest.TestCase):
    def setUp(self):
        self.p = Protocol("id", SNAP, True, 11000)
        self.p.line("[00:00:03]: Lan Server Started on port: 11000")
        self.p.line("[00:00:04]: Loading world: " + SNAP)

    def send(self, kind, **fields):
        msg = json.dumps(dict(event=kind, **fields))
        self.p.line("[00:00:10]: @@DST1|id|" + msg + "@@\t")

    def begin(self):
        self.send("READY", session="ABC", snapshot=SNAP)
        self.send("BEGIN")

    def fail_code(self, code):
        self.assertEqual(code, self.p.failure[1].code)

    def test_positive_and_late_error(self):
        self.begin()
        self.send("ASSERT", passed=True, name="物品|\n内容")
        self.send("DONE", count=1, failed=0)
        self.assertTrue(self.p.done)
        self.assertIsNone(self.p.failure)
        self.p.line("LUA ERROR stack traceback:")
        self.fail_code("lua_error")

    def test_lookalikes(self):
        for line in ('PASS', 'ordinary ERROR', 'RemoteCommandInput: "@@DST1|id|{}@@"',
                     '@@DST1|old|{"event":"DONE"}@@'):
            self.p.line(line)
        self.assertFalse(self.p.done)
        self.assertIsNone(self.p.failure)

    def test_stack_keeps_first_message_and_excludes_shutdown(self):
        self.p.line("MOD ERROR: example")
        self.p.line('[string "../mods/example/modmain.lua"]:1: wrong argument')
        self.p.line("LUA ERROR stack traceback:")
        self.p.line("        ../mods/example/modmain.lua(1,1)")
        self.p.line("[00:00:01]: Shutting down")
        self.assertEqual(1, self.p.errors)
        self.assertIn("wrong argument", self.p.stack[1])
        self.assertEqual(4, len(self.p.stack))

    def test_empty(self):
        self.begin()
        self.send("DONE", count=0, failed=0)
        self.fail_code("no_assertions")

    def test_order(self):
        self.send("DONE", count=0, failed=0)
        self.fail_code("protocol_error")

    def test_missing_frame(self):
        self.begin()
        self.send("DONE", count=1, failed=0)
        self.fail_code("count_mismatch")

    def test_async_missing_done(self):
        self.begin()
        self.send("ASSERT", passed=True)
        self.send("ERROR", code="missing_done", detail="call t.done()")
        self.fail_code("missing_done")

    def test_duplicate_done(self):
        self.begin()
        self.send("ASSERT", passed=True)
        for _ in range(2):
            self.send("DONE", count=1, failed=0)
        self.fail_code("protocol_error")

    def test_bad_json(self):
        self.p.line("@@DST1|id|{")
        self.fail_code("protocol_error")

    def test_regeneration(self):
        self.p.line("Generating world with these parameters:")
        self.fail_code("unexpected_worldgen")

    def test_wrong_file(self):
        self.p.line("Loading world: session/ABC/1")
        self.begin()
        self.fail_code("wrong_snapshot")

    def test_truncation_keeps_failure(self):
        self.begin()
        for _ in range(22):
            self.send("ASSERT", passed=True)
        self.send("ASSERT", passed=False, name="bad")
        self.send("DONE", count=23, failed=1)
        self.fail_code("assertion_failed")
        self.assertEqual(20, len(self.p.assertions))
        self.assertEqual("bad", self.p.assertions[-1]["name"])

    def test_port_fallback(self):
        self.p.line("Lan Server Started on port: 10999")
        self.fail_code("port_mismatch")

    def test_collect_twice(self):
        run = cli.Run()
        self.p.ready = self.p.generated = True
        self.p.count = 1
        for _ in range(2):
            run.collect(self.p, "test")
        self.assertNotIn("test_script", run.data["not_checked"])
        self.assertNotIn("worldgen", run.data["not_checked"])
        self.assertIn("client_ui", run.data["not_checked"])

    def test_abnormal_start(self):
        self.p.line("Mod: test (Test) Error loading mod!")
        self.fail_code("lua_error")


class Inputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.server, self.work = self.base / "game", self.base / "work"
        self.args = ["--server-root", str(self.server), "--work-root", str(self.work)]

    def call(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            status = cli.main([*self.args, *args])
        self.assertEqual(len(buf.getvalue().splitlines()), 1)
        return status, json.loads(buf.getvalue())

    def test_cli_errors(self):
        for args in (["--timeout", "nan"], ["--lua", "a", "--script", "b"], ["--unknown"]):
            status, result = self.call(*args)
            self.assertEqual((2, "invalid_arguments"), (status, result["code"]))
            self.assertFalse(result["passed"])

    def test_taskkill_race_still_waits_for_exit(self):
        proc = Mock(pid=321)
        proc.poll.side_effect = [None, 0]
        with patch.object(cli.os, "name", "nt"), patch.object(subprocess, "run") as taskkill:
            taskkill.return_value = subprocess.CompletedProcess([], 128)
            cli.terminate(proc)
            self.assertFalse(taskkill.call_args.kwargs["check"])
            proc.wait.assert_called_once_with(timeout=4)
            self.assertFalse(cli.group_alive(proc))

    def test_test_timeout_arguments(self):
        self.assertEqual(cli.parse([]).test_timeout, 20)
        self.assertEqual(cli.parse(["--test-timeout", "45.5"]).test_timeout, 45.5)
        for value in ("nan", "inf", "0", "-1"):
            status, data = self.call("--test-timeout", value)
            self.assertEqual((status, data["code"]), (2, "invalid_arguments"))

    def test_override_values(self):
        text = env.overrides({"sample": None}, {"sample": {"x": False, "text": '"\n\\'}})
        self.assertIn('["x"]=false', text)
        self.assertIn(r'"\034\010\092"', text)
        for v in [None, float("nan"), {}, []]:
            with self.assertRaises(ValueError):
                env.lua(v)
        with self.assertRaises(ValueError):
            env.overrides({}, {"other": {}})

    def test_report_budget(self):
        d = cli.Run().data
        d["log_tail"] = ["示例" * 150] * 20
        d["assertions"] = [{"name": "例" * 400, "passed": True}] * 19 + [{"passed": False}]
        result = cli.report_json(d)
        self.assertLessEqual(len(result.encode()), 16384)
        self.assertFalse(json.loads(result)["assertions"][-1]["passed"])
        self.assertTrue(d["truncated"])

    def test_duplicate_json(self):
        f = self.base / "a.json"
        f.write_text('{"x":1,"x":2}')
        with self.assertRaises(ValueError):
            env.read_object(f)

    def test_client_rejected(self):
        steam = self.server / "steamapps"
        steam.mkdir(parents=True)
        (steam / "appmanifest_343050.acf").write_text('"appid" "322330"\n"buildid" "1"\n"StateFlags" "4"')
        self.assertEqual("invalid_manifest", self.call()[1]["code"])
        self.assertFalse(self.work.exists())

    def test_explicit_paths_win(self):
        with patch.dict(os.environ, DST_SERVER_ROOT="bad", DST_SERVER_WORK_ROOT="bad"):
            self.assertEqual(env.paths(cli.parse(self.args)), (self.server, self.work, {}))
        with self.assertRaises(ValueError):
            env.paths(cli.parse(self.args + ["--work-root", str(self.server / "nested")]))

    def test_copy_refuses_links(self):
        mod = self.base / "sample"
        mod.mkdir()
        try:
            (mod / "bad").symlink_to(self.base, target_is_directory=True)
        except OSError:
            self.skipTest("symlink unavailable")
        with self.assertRaises(ValueError):
            env.copy_tree(mod, self.work, time.monotonic() + 2)

    def test_snapshot_corruption(self):
        for name in ("shardindex", "shardindex_time", SNAP, SNAP + ".meta"):
            f = self.server / "save" / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"sample")
        env.publish(self.work, self.server, SNAP)
        self.assertEqual(SNAP, env.template(self.work))
        (self.work / "save" / SNAP).write_bytes(b"changed")
        with self.assertRaises(env.Failure):
            env.template(self.work)

    def test_cycle_arguments(self):
        pair = ["--before", "a", "--after", "b"]
        for args in (pair[:2], pair[2:], pair + ["--lua", ""], pair + ["--script", "x"]):
            status, data = self.call(*args)
            self.assertEqual((status, data["code"]), (2, "invalid_arguments"))

    def fake_installation(self):
        # Emulate the executable layout, the private Lua trigger, a save, and the log stream.
        self.server.mkdir()
        exe = Path("bin/fake")
        manifest = (self.server, exe, "1234", "fakekey")
        (self.server / exe.parent).mkdir()
        (self.server / "data").mkdir()
        (self.server / "data/fake").write_bytes(b"original")
        fake = self.server / exe
        fake.write_text('#!/usr/bin/env python3\n' + FAKE, encoding="utf-8")
        fake.chmod(0o700)
        return patch.object(env, "installation", return_value=manifest)

    def cycle(self, case, world="fresh"):
        before, after = self.base / "before.lua", self.base / "after.lua"
        before.write_text("first")
        after.write_text("second")
        with patch.dict(os.environ, FAKE_CASE=case):
            return self.call("--world", world, "--before", str(before), "--after", str(after))

    @unittest.skipUnless(os.name == "posix", "POSIX fake server")
    def test_cycle_reuses_mount_and_preserves_results(self):
        with self.fake_installation():
            for world in ("fresh", "cached"):
                status, data = self.cycle("ok", world)
                self.assertEqual(status, 0, data)
                runs = data["runs"][-2:]
                self.assertEqual([r["boot"] for r in runs], [1, 2])
                self.assertEqual([r["exit_code"] for r in runs], [0, 0])
                self.assertEqual(runs[0]["port"], runs[1]["port"])
                self.assertEqual(data["counts"]["assertions"], 2)
                self.assertEqual([a["phase"] for a in data["assertions"]], ["before", "after"])
                self.assertEqual(data["world"]["actual"], "loaded" if world == "cached" else "generated")
                self.assertNotIn("save_load", data["not_checked"])
                self.assertIn("online_save", data["not_checked"])

    @unittest.skipUnless(os.name == "posix", "POSIX fake server")
    def test_cycle_blocks_missing_empty_stale_or_wrong_session_save(self):
        with self.fake_installation():
            for case in ("no_save", "empty", "stale", "other_session", "missing_meta", "nonzero"):
                with self.subTest(case=case):
                    status, data = self.cycle(case)
                    self.assertEqual((status, data["stage"]), (2, "save"), data)
                    self.assertEqual(len(data["runs"]), 1)
                    self.assertIn("save_load", data["not_checked"])

    @unittest.skipUnless(os.name == "posix", "POSIX fake server")
    def test_cycle_rejects_reload_fallback(self):
        with self.fake_installation():
            for case, code in (("old", "wrong_snapshot"), ("regen", "unexpected_worldgen"),
                               ("wrong_ready", "wrong_snapshot")):
                with self.subTest(case=case):
                    status, data = self.cycle(case)
                    self.assertEqual((status, data["stage"], data["code"]), (2, "reload", code), data)
                    self.assertEqual(len(data["runs"]), 2)
                    self.assertEqual(data["runs"][1]["exit_code"], 0)
                    self.assertIn("save_load", data["not_checked"])

    @unittest.skipUnless(os.name == "posix", "POSIX fake server")
    def test_cycle_stops_on_failed_assertion(self):
        with self.fake_installation():
            for phase, boots in (("before", 1), ("after", 2)):
                status, data = self.cycle(phase)
                self.assertEqual((status, data["stage"], data["code"]), (1, phase, "assertion_failed"), data)
                self.assertEqual(len(data["runs"]), boots)
                self.assertEqual(data["counts"]["assertions"], boots)
                self.assertEqual(data["counts"]["failed"], 1)
                self.assertIn("save_load", data["not_checked"])
                self.assertFalse(list(self.work.rglob("busy")))

    @unittest.skipUnless(os.name == "posix", "POSIX fake server")
    def test_fake_server_cold_hot_and_timeout(self):
        with self.fake_installation():
            for state in ("miss", "hit"):
                status, result = self.call()
                self.assertEqual(0, status, result)
                self.assertEqual(state, result["world"]["cache"])
                self.assertTrue(result["passed"])
            snapshot = self.work / "runner-v1/world-fakekey/save" / SNAP
            for corrupt in (b"first", b"second"):
                snapshot.write_bytes(corrupt)
                status, result = self.call()
                self.assertEqual((0, "rebuilt"), (status, result["world"]["cache"]))
                invalid = list((self.work / "runner-v1").glob("invalid-*"))
                self.assertEqual(len(invalid), 1)
                self.assertEqual((invalid[0] / "save" / SNAP).read_bytes(), corrupt)
            status, result = self.call("--lua", "delay", "--test-timeout", ".05")
            self.assertEqual((status, result["stage"], result["code"]), (2, "test", "timeout"))
            status, result = self.call("--lua", "delay", "--test-timeout", "2")
            self.assertEqual(status, 0, result)
            status, result = self.call("--lua", "hang", "--timeout", "1")
            self.assertEqual(2, status)
            self.assertEqual("timeout", result["code"])
            self.assertEqual(0, self.call()[0])
        self.assertEqual(b"original", (self.server / "data/fake").read_bytes())
        self.assertFalse(list(self.work.rglob("mods")))
        self.assertFalse(list(self.work.rglob("run-*")))


FAKE = r'''
import json, os, sys, re, time
from pathlib import Path
root = Path(sys.argv[sys.argv.index("-persistent_storage_root")+1]) / "AI/Test/Master"
port = (root / "server.ini").read_text().split("server_port = ")[1].splitlines()[0]
print("Lan Server Started on port:", port)
snap = "session/ABC/0000000002"
case = os.getenv("FAKE_CASE")
new = "session/ABC/0000000003"
second = (root / "save" / new).exists()
if second and case == "regen":
    print("Generating world with these parameters:")
elif (root / "save").exists():
    if second and case != "old":
        snap = new
    print("Loading world:", snap)
else:
    print("Generating world with these parameters:")
    for name in ("shardindex", "shardindex_time", snap, snap + ".meta"):
        p = root / "save" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"world")
print("Sim unpaused", flush=True)
command = input()
if second and case in ("regen", "old"):
    assert command == "c_shutdown(false)"
    sys.exit(0)
nonce = re.search("check_([0-9a-f]+)", command)[1]
script = (Path("../mods") / ("check_"+nonce+".lua")).read_text(encoding="utf-8")
def emit(event, **fields):
    print("@@DST1|"+nonce+"|"+json.dumps(dict(event=event, **fields))+"@@", flush=True)
if second and case == "wrong_ready":
    snap = "session/ABC/0000000002"
if case == "stale":
    (root / "save" / new).write_bytes(b"old")
emit("READY", snapshot=snap, session="ABC")
emit("BEGIN")
if '"hang"' in script:
    time.sleep(20)
if '"first"' in script or '"second"' in script:
    assert ('"second"' in script) == second
    marker = Path("../mods/keep")
    if second:
        assert marker.read_text() != nonce
    else:
        marker.write_text(nonce)
    failed = case == ("after" if second else "before")
    emit("ASSERT", passed=not failed)
    emit("DONE", count=1, failed=int(failed))
    save = not second and not failed
    assert input() == ("c_shutdown(true)" if save else "c_shutdown(false)")
    if save and case != "no_save":
        target = root / "save" / (new.replace("ABC", "XYZ") if case == "other_session" else new)
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"" if case == "empty" else b"new")
        if case != "missing_meta":
            target.with_suffix(".meta").write_bytes(b"meta")
    sys.exit(7 if case == "nonzero" else 0)
if '"delay"' in script:
    time.sleep(.3)
    emit("ASSERT", passed=True)
    emit("DONE", count=1, failed=0)
else:
    emit("DONE", count=0, failed=0)
assert input() == "c_shutdown(false)"
'''
