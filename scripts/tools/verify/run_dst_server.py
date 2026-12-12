"""Run a trusted local DST Master smoke test or Lua check in a disposable cluster."""
import argparse
import json
import math
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

import dst_server_env as env
from dst_server_env import Failure
from dst_server_protocol import Protocol, runner, PREFIX


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure("invalid_arguments", message)


def parse(argv):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--server-root")
    parser.add_argument("--work-root")
    parser.add_argument("--mod", action="append", default=[], metavar="DIR")
    parser.add_argument("--config", type=Path, help="JSON options keyed by mod directory name")
    parser.add_argument("--world", choices=("cached", "fresh"), default="cached")
    parser.add_argument("--shards", choices=("master",), default="master")
    parser.add_argument("--keep", choices=("never", "failure", "always"), default="never")
    parser.add_argument("--timeout", type=float, default=300, help="overall seconds before forced cleanup")
    parser.add_argument("--test-timeout", type=float, default=20, metavar="SECONDS",
                        help="Lua test budget (default 20 seconds, capped by --timeout)")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--lua")
    inputs.add_argument("--script", type=Path)
    inputs.add_argument("--before", type=Path, metavar="FILE", help="assert before saving and restarting")
    parser.add_argument("--after", type=Path, metavar="FILE", help="assert after loading the new snapshot")
    args = parser.parse_args(argv)
    if bool(args.before) != bool(args.after):
        parser.error("--before and --after must be supplied together")
    for flag, seconds in (("--timeout", args.timeout), ("--test-timeout", args.test_timeout)):
        if not math.isfinite(seconds) or seconds <= 0:
            parser.error(f"{flag} must be finite and positive")

    def read_script(path):
        with path.open("rb") as f:
            raw = f.read(262145)
        if len(raw) > 262144:
            parser.error("script exceeds 256 KiB")
        return raw.decode("utf-8-sig")

    if args.before:
        args.lua = read_script(args.before)
        args.post = read_script(args.after)
    elif args.script:
        args.lua = read_script(args.script)
    if args.lua is not None and len(args.lua.encode()) > 262144:
        parser.error("script exceeds 256 KiB")
    return args


def read_pipe(stream, output):
    try:
        with stream:
            while raw := stream.readline(65536):
                output.put(raw.decode("utf-8", "replace"))
    finally:
        output.put(None)


def terminate(proc):
    if os.name == "nt":
        if proc.poll() is None:
            # The process can exit between poll() and taskkill. Confirm via wait() below.
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=.4)
            except subprocess.TimeoutExpired:
                pass
            if group_alive(proc):
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=4)


def group_alive(proc):
    if os.name == "nt":
        return proc.poll() is None
    try:
        os.killpg(proc.pid, 0)
        return True
    except ProcessLookupError:
        return False


def pump(proc, protocol, command, deadline, test_timeout, save_master=None):
    output = queue.Queue(maxsize=512)
    reader = threading.Thread(target=read_pipe, args=(proc.stdout, output), daemon=True)
    reader.start()
    triggered = False
    stop_sent = False
    eof = False
    limit = min(deadline, time.monotonic() + (60 if protocol.expected else 150))
    while not eof or proc.poll() is None:
        now = time.monotonic()
        if now >= limit:
            if protocol.failure is None:
                protocol.fail("timeout")
            return False
        if eof:
            time.sleep(.03)
            continue
        try:
            line = output.get(timeout=min(.2, limit - now))
        except queue.Empty:
            continue
        if line is None:
            eof = True
            continue
        previous = protocol.stage
        protocol.line(line)
        if not triggered and not protocol.failure and PREFIX.sub("", line.strip()).startswith(
                ("Telling Client our new session identifier:", "Sim paused", "Sim unpaused")):
            if protocol.expected and protocol.loaded != protocol.expected:
                protocol.fail("wrong_snapshot")
            else:
                triggered = True
                try:
                    proc.stdin.write(command.encode("ascii"))
                    proc.stdin.flush()
                except BrokenPipeError:
                    protocol.fail("stdin_closed")
        if previous != "test" and protocol.stage == "test":
            limit = min(deadline, time.monotonic() + test_timeout)
        if not stop_sent and (protocol.failure or protocol.done):
            if proc.poll() is None:
                try:
                    save = save_master is not None and not protocol.failure
                    if save:
                        latest = env.latest_snapshot(save_master, protocol.snapshot)
                        protocol.save_floor = max(int(latest.name), int(Path(protocol.snapshot).name))
                    proc.stdin.write(b"c_shutdown(true)\n" if save else b"c_shutdown(false)\n")
                    proc.stdin.flush()
                    stop_sent = True
                except BrokenPipeError:
                    protocol.fail("stdin_closed")
            limit = min(deadline, now + (5 if protocol.failure else 15))
            protocol.stage = "shutdown"
    if not stop_sent or proc.returncode != 0 or not protocol.done:
        protocol.fail("unexpected_exit", proc.returncode)
    return True


class Run:
    def __init__(self):
        self.start = time.monotonic()
        self.private = []
        self.stage = "preflight"
        self.data = {
            "report_version": 1, "passed": False, "server": {"appid": 343050, "buildid": None, "version": None},
            "world": {}, "mods": [], "runs": [], "timings_s": {}, "assertions": [], "lua_errors": [],
            "log_tail": [], "artifacts": None, "truncated": False,
            "counts": {"assertions": 0, "failed": 0, "lua_errors": 0},
            "omitted": {"assertions": 0, "log_lines": 0},
            "not_checked": ["client_ui", "textures", "animations", "keyboard_mouse", "remote_replication",
                            "real_player_session", "client_rpc", "caves", "save_load", "online_save",
                            "unasserted_registration", "worldgen", "test_script"],
        }

    def scrub(self, line):
        for value in self.private + [str(Path.home())]:
            line = line.replace(value, "<private>")
        return re.sub(r"(?i)(?:password|token|cluster_key|authorization)\b.*", "<redacted>", line)[:500]

    def collect(self, protocol, label):
        data = self.data
        data["server"]["version"] = protocol.version
        data["counts"]["assertions"] += protocol.count
        data["counts"]["failed"] += protocol.failed
        data["counts"]["lua_errors"] += protocol.errors
        for item in protocol.assertions:
            result = {k: self.scrub(v) if isinstance(v, str) else v for k, v in item.items()}
            if label in ("before", "after"):
                result["phase"] = label
            data["assertions"].append(result)
        if protocol.stack:
            data["lua_errors"] = [{"stage": self.stage, "stack": list(map(self.scrub, protocol.stack))}]
        if protocol.failure:
            data["log_tail"] = [self.scrub(line) for line in protocol.tail if not line.startswith(
                ("~", "Skipping portal[", "MarkAndSweepPrefabs:", "Available disk space", "lua_gc took",
                 "lua_close took", "CurlRequestManager::", "HttpClient2 ", "Updates "))]
        data["omitted"]["assertions"] += protocol.count - len(protocol.assertions)
        if protocol.failure:
            data["omitted"]["log_lines"] += protocol.lines - len(data["log_tail"])
        data["truncated"] = any(data["omitted"].values())
        if label in ("test", "before") and protocol.ready:
            data["world"]["actual"] = "loaded" if protocol.loaded else "generated"
            if protocol.generated and "worldgen" in data["not_checked"]:
                data["not_checked"].remove("worldgen")
            if protocol.scripted and protocol.count and "test_script" in data["not_checked"]:
                data["not_checked"].remove("test_script")

    def boot(self, label, mods, options, script, template=None, snapshot=None):
        self.stage = "template" if label == "template" else "prepare"
        storage = self.run / label
        numbers = env.ports()
        master = env.cluster(storage, options, numbers)
        if template:
            env.copy_tree(template / "save", master / "save", self.deadline)
        self.safe = True
        busy = self.slot / "busy"
        busy.touch(exist_ok=False)
        try:
            env.mount(self.slot, mods, self.deadline)
            cycle = label == "test" and self.args.before
            phase = "before" if cycle else label
            first = self.launch(phase, storage, master, numbers[0], options, script, snapshot)
            if cycle:
                self.stage = "save"
                saved = env.saved_snapshot(master, first.snapshot, first.save_floor)
                self.data["world"]["saved"] = saved
                self.launch("after", storage, master, numbers[0], options, self.args.post, saved)
                self.data["not_checked"].remove("save_load")
            return master, first.snapshot
        finally:
            if self.safe:
                if (self.slot / "mods").exists():
                    shutil.rmtree(self.slot / "mods")
                busy.unlink()

    def launch(self, label, storage, master, port, options, script, snapshot):
        start = time.monotonic()
        self.stage = {"template": "template", "after": "reload"}.get(label, "boot")
        nonce = secrets.token_hex(16)
        proto = Protocol(nonce, snapshot, script is not None, port)
        path = {"before": self.args.before, "after": self.args.after}.get(label, self.args.script)
        name = path.name if path else "inline.lua"
        exe = self.slot / self.exe
        cmd = [str(exe), "-persistent_storage_root", str(storage), "-conf_dir", "AI", "-cluster", "Test",
               "-shard", "Master", "-offline", "-skip_update_server_mods", "-disabledatacollection",
               "-bind_ip", "127.0.0.1", "-monitor_parent_process", str(os.getpid())]
        child_env = dict(os.environ, HOME=str(self.run), TMPDIR=str(self.run), TEMP=str(self.run),
                         TMP=str(self.run), XDG_CACHE_HOME=str(self.run))
        try:
            command = runner(self.slot, nonce, options, script, name, snapshot)
            if time.monotonic() >= self.deadline:
                raise Failure("timeout")
            proc = subprocess.Popen(cmd, cwd=exe.parent, env=child_env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    start_new_session=os.name != "nt")
            self.safe = False
            completed = False
            try:
                completed = pump(proc, proto, command, self.deadline, self.args.test_timeout,
                                 master if label == "before" else None)
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                if proc.poll() is None or group_alive(proc):
                    if completed:
                        proto.fail("lingering_process")
                    terminate(proc)
                self.safe = not group_alive(proc)
                if not self.safe:
                    raise Failure("cleanup_incomplete")
                self.data["runs"].append(dict(phase=label, shard="Master", ready=proto.ready,
                                             exit_code=proc.returncode, port=port,
                                             boot={"template": 0, "after": 2}.get(label, 1),
                                             snapshot=proto.snapshot))
            if not completed or proc.returncode:
                self.data["abnormal_exit"] = True
            if proto.failure:
                stage, error = proto.failure
                if label == "before":
                    self.stage = {"shutdown": "save", "test": "before"}.get(stage, stage)
                elif label == "after":
                    self.stage = {"boot": "reload", "test": "after"}.get(stage, stage)
                elif label != "template":
                    self.stage = stage
                if not completed or proc.returncode:
                    error.status = 2
                raise error
            return proto
        finally:
            self.collect(proto, label)
            self.data["timings_s"][label] = round(time.monotonic() - start, 3)

    def execute(self, argv):
        args = self.args = parse(argv)
        self.deadline = self.start + args.timeout
        server, work, mods = env.paths(args)
        self.private = list(map(str, [work, server, *mods.values()]))
        options = env.overrides(mods, env.read_object(args.config) if args.config else {})
        base, self.exe, build, key = env.installation(server)
        self.data["server"]["buildid"] = build
        self.data["mods"] = list(mods)
        world = self.data["world"] = {"requested": args.world, "cache": "bypass"}
        self.stage = "prepare"
        wait_start = time.monotonic()
        with env.exclusive(work, self.deadline) as root:
            self.data["timings_s"]["wait"] = round(time.monotonic() - wait_start, 3)
            prepare_start = time.monotonic()
            self.data["copy_mode"] = "reuse" if (root / key).exists() else "private_copy"
            self.slot = env.prepare(root, base, self.exe, key, self.deadline)
            self.run = Path(tempfile.mkdtemp(dir=root, prefix="run-"))
            self.data["timings_s"]["prepare"] = round(time.monotonic() - prepare_start, 3)
            success = False
            try:
                cache = snap = None
                if args.world == "cached":
                    self.stage = "template"
                    cache = root / ("world-" + key)
                    world["cache"] = "hit"
                    if cache.exists():
                        try:
                            snap = env.template(cache)
                        except (KeyError, ValueError, TypeError, Failure, FileNotFoundError):
                            env.no_link(cache)
                            world["cache"] = "rebuilt"
                    else:
                        world["cache"] = "miss"
                    if not snap:
                        master, snapshot = self.boot("template", {}, "{}", None)
                        # Validate the replacement before rotating the one diagnostic copy.
                        replacement = self.run / "replacement"
                        env.publish(replacement, master, snapshot)
                        snap = env.template(replacement)
                        if world["cache"] == "rebuilt":
                            previous = root / "invalid-latest"
                            if previous.exists():
                                env.no_link(previous)
                                if not (previous / ".dst-invalid").is_file():
                                    raise Failure("work_root_conflict", previous.name)
                                shutil.rmtree(previous)
                            cache.rename(previous)
                            (previous / ".dst-invalid").touch(exist_ok=False)
                        replacement.rename(cache)
                self.boot("test", mods, options, args.lua, cache, snap)
                if env.installation(server)[3] != key:
                    raise Failure("installation_changed")
                success = True
            finally:
                previous = self.stage
                self.stage = "cleanup"
                if (self.slot / "busy").exists():
                    self.data["artifacts"] = str(self.run)
                elif args.keep == "always" or (args.keep == "failure" and not success):
                    self.data["artifacts"] = str(self.run)
                    for path in self.run.glob("*/AI/Test/cluster.ini"):
                        path.unlink()
                    for log in self.run.glob("*/AI/Test/Master/*log*.txt"):
                        env.no_link(log)
                        with log.open("rb") as stream:
                            stream.seek(max(0, log.stat().st_size - 262144))
                            lines = stream.read().decode("utf-8", "replace").splitlines()
                        clean = [self.scrub(line) for line in lines if not any(
                            tag in line for tag in ("RemoteCommandInput:", "Command Line Arguments:",
                                                    "Overriding mod ", "@@DST1|"))]
                        log.unlink()
                        log.write_text("\n".join(clean), encoding="utf-8")
                else:
                    try:
                        shutil.rmtree(self.run)
                    except OSError:
                        self.data["artifacts"] = str(self.run)
                        raise
                self.stage = previous
        self.stage = "done"


def report_json(data):
    """Reduce details before emitting; counts and failure are independent of the byte budget."""
    while True:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode()) <= 16384:
            return text
        if data["log_tail"]:
            data["log_tail"].pop(0)
            data["omitted"]["log_lines"] += 1
        elif len(data["assertions"]) > 1:
            data["assertions"].pop(0)
            data["omitted"]["assertions"] += 1
        elif data["mods"]:
            data["mods"].pop()
            data["omitted"]["mods"] = data["omitted"].get("mods", 0) + 1
        else:
            return text
        data["truncated"] = True


def main(argv=None):
    run = Run()
    try:
        run.execute(argv)
        run.data.update(passed=True, code="ok")
        status = 0
    except (Exception, KeyboardInterrupt) as exc:
        if isinstance(exc, Failure):
            code, status = exc.code, exc.status
        else:
            code = "interrupted" if isinstance(exc, KeyboardInterrupt) else type(exc).__name__
            status = 2
        run.data.update(code=code, detail=run.scrub(str(exc)))
    run.data.update(stage=run.stage, duration_s=round(time.monotonic() - run.start, 3))
    print(report_json(run.data))
    return status


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
