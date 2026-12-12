"""Strict stdout protocol for a single Master process."""
from collections import deque
import json
from pathlib import Path
import re
from dst_server_env import Failure, SNAP, lua

LUA = Path(__file__).with_name("dst_server_test.lua")
PREFIX = re.compile(r"^\[\d+:\d+:\d+\]:\s*")
FATAL = re.compile(r"^(?:\[string .*\]:\d+:\s*)?LUA ERROR\b|^MOD ERROR:|^Mod: .*Error loading mod!|"
                   r"^Disabling .* because it had an error\.|^Worldgen had an error|"
                   r"^ERROR: Failed to (?:run code from|load) modoverrides\.lua|^.*SCRIPT CRASH:")


def runner(slot, nonce, options, script, name, snapshot):
    path = slot / "mods" / ("check_" + nonce + ".lua")
    source = "nil" if script is None else lua(script)
    expected = lua(snapshot) if snapshot else "nil"
    text = LUA.read_text(encoding="utf-8")
    path.write_text(text + "\nstart(" + ",".join((lua(nonce), options, source, lua(name), expected)) + ")\n",
                    encoding="utf-8")
    return 'assert(kleiloadlua("../mods/' + path.name + '"))()\n'


class Protocol:
    def __init__(self, nonce, snapshot, scripted, port):
        self.marker = "@@DST1|" + nonce + "|"
        self.expected = snapshot
        self.save_floor = None
        self.snapshot = self.loaded = self.version = None
        self.port = port
        self.bound = self.generated = self.ready = self.done = False
        self.scripted = scripted
        self.stage = "boot"
        self.count = self.failed = self.lines = self.errors = 0
        self.assertions = []
        self.stack = []
        self.reading_stack = False
        self.tail = deque(maxlen=20)
        self.failure = None

    def fail(self, code, detail="", status=2):
        if self.failure is None:
            self.failure = (self.stage, Failure(code, detail, status))

    def line(self, raw):
        line = PREFIX.sub("", raw.strip())
        if not line or line.startswith(("RemoteCommandInput:", "Command Line Arguments:")):
            return
        if line.startswith(self.marker):
            try:
                if not line.endswith("@@"):
                    raise ValueError
                data = json.loads(line[len(self.marker):-2])
                if not isinstance(data, dict):
                    raise ValueError
                self.event(data)
            except (ValueError, KeyError, TypeError):
                self.fail("protocol_error")
            return
        if line.startswith("@@DST1|"):
            return
        if line.startswith("Version: "):
            self.version = line.split(": ", 1)[1][:30]
        if "Lan Server Started on port:" in line:
            self.bound = line.split()[-1] == str(self.port)
            if not self.bound:
                self.fail("port_mismatch")
        if line.startswith("Loading world:"):
            self.loaded = line.split(":", 1)[1].strip().replace("\\", "/")
            if self.expected and self.loaded != self.expected:
                self.fail("wrong_snapshot")
        if line.startswith(("Generating world with these parameters", "Generation complete, injecting")):
            self.generated = True
            if self.expected:
                self.fail("unexpected_worldgen")
        self.lines += 1
        self.tail.append(line[:300])
        if FATAL.search(line) and not self.errors:
            # One exception may be echoed by both the mod and the game loader.
            self.errors = 1
            self.reading_stack = True
            self.fail("lua_error", line[:300], 1)
            if len(self.tail) > 1 and self.tail[-2].startswith("[string "):
                self.stack.append(self.tail[-2])
            self.stack.append(line[:280])
        elif self.reading_stack:
            if len(self.stack) < 10 and (raw.startswith((" ", "\t", "[string ", "LUA ERROR"))
                                         or ".lua(" in line):
                self.stack.append(line[:280])
            else:
                self.reading_stack = False

    def event(self, data):
        event = data["event"]
        if self.done:
            self.fail("protocol_error")
        elif event == "ERROR":
            code = data["code"]
            if code not in ("script_error", "missing_done", "config_mismatch", "mod_not_loaded",
                            "unexpected_mod", "wrong_world", "unexpected_player"):
                raise ValueError
            if code == "script_error":
                self.errors = 1
                if not self.stack:
                    self.stack = str(data["detail"]).splitlines()[:8]
            self.fail(code, data["detail"], 1 if code in ("script_error", "config_mismatch",
                                                           "mod_not_loaded") else 2)
            self.done = True
        elif event == "READY" and self.stage == "boot":
            snap = data["snapshot"]
            if not SNAP.fullmatch(snap) or snap.split("/")[1] != data["session"]:
                self.fail("invalid_snapshot")
            elif not self.bound:
                self.fail("port_unverified")
            elif self.expected and (snap != self.expected or self.loaded != snap or self.generated):
                self.fail("wrong_snapshot")
            elif not self.expected and (not self.generated or self.loaded):
                self.fail("worldgen_unverified")
            else:
                self.snapshot = snap
                self.ready = True
                self.stage = "ready"
        elif event == "BEGIN" and self.stage == "ready":
            self.stage = "test"
        elif event == "ASSERT" and self.stage == "test" and isinstance(data["passed"], bool):
            self.count += 1
            self.failed += int(not data["passed"])
            item = {k: v for k, v in data.items() if k in ("name", "passed", "actual", "expected", "at")}
            if len(self.assertions) < 20:
                self.assertions.append(item)
            elif not data["passed"]:
                self.assertions[-1] = item
        elif event == "DONE" and self.stage == "test":
            if (self.count, self.failed) != (data["count"], data["failed"]):
                self.fail("count_mismatch")
            elif self.scripted and not self.count:
                self.fail("no_assertions")
            elif self.failed:
                self.fail("assertion_failed", status=1)
            self.done = True
        else:
            self.fail("protocol_error")
