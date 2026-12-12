"""Private installation, offline cluster and vanilla snapshot for run_dst_server."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
import tempfile
import time

APP = "dontstarve_dedicated_server_nullrenderer"
ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
SNAP = re.compile(r"session/[A-Za-z0-9_-]+/[0-9]+")


class Failure(Exception):
    def __init__(self, code, detail="", status=2):
        super().__init__(str(detail))
        self.code = code
        self.status = status


def unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate key: " + name)
        result[name] = value
    return result


def read_object(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("expected JSON object")
    return value


def lua(value):
    if isinstance(value, str):
        escaped = re.sub(r'["\\\x00-\x1f\x7f]', lambda m: "\\%03d" % ord(m[0]), value)
        return '"' + escaped + '"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (float, int)) and abs(value) <= 2**53 and math.isfinite(value):
        return str(value)
    raise ValueError("expected string, boolean or finite Lua number")


def table(values):
    return "{" + ",".join("[" + lua(k) + "]=" + v for k, v in values.items()) + "}"


def overrides(mods, settings):
    if settings.keys() - mods.keys():
        raise ValueError("configuration for undeclared mod")
    entries = {}
    for name in mods:
        opts = settings.get(name, {})
        if not isinstance(opts, dict):
            raise ValueError("expected object for " + name)
        values = table({k: lua(v) for k, v in opts.items()})
        entries[name] = "{enabled=true,configuration_options=" + values + "}"
    return table(entries)


def paths(args):
    path = Path.home() / ".dst-wiki/config.json"
    config = None

    def locate(key, default=None):
        nonlocal config
        value = getattr(args, key)
        if value is None:
            value = os.environ.get("DST_SERVER_ROOT" if key == "server_root" else "DST_SERVER_WORK_ROOT")
        if value is None:
            if config is None:
                config = read_object(path) if path.exists() else {}
            value = config.get("server_root" if key == "server_root" else "server_work_root", default)
        if value is None:
            raise Failure("server_not_configured", "set --server-root or DST_SERVER_ROOT")
        if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
            raise ValueError(key + " must be absolute")
        return Path(value).resolve()

    if sys.platform == "darwin":
        cache = Path.home() / "Library/Caches"
    elif os.name == "nt":
        cache = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    server = locate("server_root")
    work = locate("work_root", cache / "dst-server-test")
    mods = {}
    names = set()
    for arg in args.mod:
        mod = Path(arg).resolve(strict=True)
        name = mod.name
        if (not ID.fullmatch(name) or name.endswith(".") or name.casefold() in names
                or name.casefold() == "client_mods_disabled" or not (mod / "modinfo.lua").is_file()):
            raise ValueError("invalid or duplicate mod directory: " + name)
        names.add(name.casefold())
        mods[name] = mod
    roots = [work, server, *mods.values()]
    for i, root in enumerate(roots):
        if any(root.is_relative_to(x) or x.is_relative_to(root) for x in roots[:i]):
            raise ValueError("work, installation and mod directories must be disjoint")
    return server, work, mods


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def installation(server):
    manifest = server / "steamapps/appmanifest_343050.acf"
    if not manifest.is_file() and server.parent.name == "common":
        manifest = server.parent.parent / "appmanifest_343050.acf"
    if not manifest.is_file():
        raise Failure("invalid_installation", "missing appmanifest_343050.acf")
    fields = dict(re.findall(r'^\s*"(\w+)"\s+"([^"]*)"', manifest.read_text(encoding="utf-8-sig"), re.M))
    build = fields.get("buildid", "")
    if (fields.get("appid") != "343050" or not build.isdigit() or fields.get("StateFlags") != "4"
            or (manifest.parent == server.parent.parent and fields.get("installdir") != server.name)):
        raise Failure("invalid_manifest")
    if sys.platform == "darwin":
        base = server / (APP + ".app") / "Contents"
        candidates = [Path("MacOS") / APP]
    else:
        base = server
        ext = ".exe" if os.name == "nt" else ""
        candidates = [Path("bin64") / (APP + "_x64" + ext), Path("bin") / (APP + ext)]
    exe = next((p for p in candidates if (base / p).is_file()), None)
    bundle = base / "data/databundles/scripts.zip"
    if not exe or not bundle.is_file() or not base.resolve().is_relative_to(server):
        raise Failure("invalid_layout")
    key = hashlib.sha256("|".join((str(base), sys.platform, build, digest(base / exe),
                                  digest(bundle), "master-v2")).encode()).hexdigest()[:20]
    return base, exe, build, key


def no_link(p):
    if p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & 1024:
        raise ValueError("link/reparse point not allowed: " + p.name)


@contextmanager
def exclusive(work, deadline):
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = work / "runner-v1"
    try:
        root.mkdir(mode=0o700)
        (root / "owner").write_bytes(b"dst-toolbox-1")
    except FileExistsError:
        no_link(root)
        if (root / "owner").read_bytes() != b"dst-toolbox-1":
            raise Failure("work_root_conflict")
    lock = root / "lock"
    if lock.exists() or lock.is_symlink():
        no_link(lock)
    with lock.open("a+b") as fd:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    fd.seek(0)
                    msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Failure("slot_busy")
                time.sleep(.1)
        yield root


def copy_tree(src, dst, deadline, exclude=()):
    no_link(src)

    def ignore(folder, names):
        if time.monotonic() > deadline:
            raise Failure("timeout")
        for name in names:
            if name not in exclude:
                no_link(Path(folder) / name)
        return set(exclude)

    def copy(a, b):
        if time.monotonic() > deadline:
            raise Failure("timeout")
        before = os.stat(a)
        shutil.copy2(a, b)
        after = os.stat(a)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise Failure("input_changed", Path(a).name)
    shutil.copytree(src, dst, copy_function=copy, ignore=ignore)


def prepare(root, base, exe, key, deadline):
    # A plain Contents hierarchy avoids per-run modification of an installed .app.
    slot = root / key
    if not slot.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp) / "stage"
            if sys.platform == "darwin":
                copy_tree(base, stage / "Contents", deadline, {"mods"})
            else:
                stage.mkdir()
                for name in ("data", exe.parent.name):
                    copy_tree(base / name, stage / name, deadline)
            if not (stage / ("Contents" if sys.platform == "darwin" else ".") / exe).is_file():
                raise Failure("incomplete_copy")
            stage.rename(slot)
    no_link(slot)
    if sys.platform == "darwin":
        slot = slot / "Contents"
        no_link(slot)
    for item in (slot / exe.parent, slot / exe, slot / "data"):
        no_link(item)
    if (slot / "busy").exists():
        raise Failure("unclean_slot", "verify no server remains and select a new --work-root")
    if (slot / "mods").exists():
        raise Failure("dirty_mods")
    return slot


def mount(slot, mods, deadline):
    target = slot / "mods"
    target.mkdir()
    for f in ("modsettings.lua", "dedicated_server_mods_setup.lua"):
        (target / f).write_text("-- offline test only\n", encoding="utf-8")
    for name, path in mods.items():
        copy_tree(path, target / name, deadline, {".git", ".env", ".hg", ".svn", ".venv",
                                                   "auth.json", "cluster_token.txt"})


def ports():
    with ExitStack() as stack:
        def bind(n):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind(("0.0.0.0", n))
            return sock.getsockname()[1]
        for n in secrets.SystemRandom().sample(range(10998, 11019), 21):
            try:
                game = bind(n)
                break
            except OSError:
                continue
        else:
            raise Failure("ports_unavailable")
        return game, bind(0), bind(0)


def cluster(storage, options, numbers):
    master = storage / "AI/Test/Master"
    master.mkdir(parents=True)
    (master.parent / "cluster.ini").write_text(
        "[GAMEPLAY]\ngame_mode = survival\npause_when_empty = false\n"
        "[NETWORK]\noffline_cluster = true\nautosaver_enabled = false\ncluster_password = "
        + secrets.token_hex(16) + "\n[MISC]\nconsole_enabled = true\n[SHARD]\nshard_enabled = false\n")
    (master / "server.ini").write_text(
        "[NETWORK]\nserver_port = %d\n[STEAM]\nmaster_server_port = %d\nauthentication_port = %d\n"
        "[SHARD]\nis_master = true\n" % numbers)
    (master / "modoverrides.lua").write_text("return " + options + "\n", encoding="utf-8")
    return master


def contents(folder):
    files = {}
    for f in folder.rglob("*"):
        no_link(f)
        if f.is_file():
            files[f.relative_to(folder).as_posix()] = digest(f)
    return files


def template(folder):
    no_link(folder)
    meta = read_object(folder / "manifest.json")
    snap = meta.get("snapshot", "")
    no_link(folder / "save")
    if (not SNAP.fullmatch(snap) or snap not in meta["files"]
            or contents(folder / "save") != meta["files"]):
        raise Failure("invalid_template")
    return snap


def publish(folder, master, snapshot):
    if not SNAP.fullmatch(snapshot):
        raise Failure("invalid_snapshot")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "template"
        save = stage / "save"
        save.mkdir(parents=True)
        for name in ("shardindex", "shardindex_time", snapshot, snapshot + ".meta"):
            src = master / "save" / name
            if not src.stat().st_size:
                raise Failure("empty_snapshot")
            (save / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, save / name)
        (stage / "manifest.json").write_text(json.dumps({"snapshot": snapshot, "files": contents(save)}))
        stage.rename(folder)


def latest_snapshot(master, current):
    """Only consider numbered world saves in the READY session, never player saves."""
    folder = master / "save" / Path(current).parent
    for path in (master / "save", folder.parent, folder):
        no_link(path)
    files = [p for p in folder.iterdir() if re.fullmatch(r"[0-9]+", p.name)]
    return max(files, key=lambda p: int(p.name), default=folder / Path(current).name)


def saved_snapshot(master, current, floor):
    newest = latest_snapshot(master, current)
    if int(newest.name) <= floor:
        raise Failure("missing_new_snapshot")
    for path in (newest, newest.with_suffix(".meta")):
        if not path.is_file() or not path.stat().st_size:
            raise Failure("incomplete_snapshot", path.name)
        no_link(path)
    return newest.relative_to(master / "save").as_posix()
