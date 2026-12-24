"""Small helpers for exercising link and process behavior on both platforms."""

import os
from pathlib import Path
import shutil
import sys

WINDOWS = sys.platform == "win32"


def tool_name(name):
    return name + ".exe" if WINDOWS else name


def make_directory_link(link, target):
    link = Path(link)
    if WINDOWS:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def copy_tool(folder, name):
    source = Path(os.environ["DST_TEST_BACKEND"]) / tool_name(name)
    shutil.copyfile(source, Path(folder) / tool_name(name))


def install_stub(folder, name, case):
    stub = os.environ.get("DST_TEST_STUB")
    if not stub or not Path(stub).is_file():
        raise RuntimeError("set DST_TEST_STUB to the compiled Windows test double")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(stub, folder / tool_name(name))


def stub_env(mode, **values):
    return {"DST_FAKE_MODE": mode, **{key: str(value) for key, value in values.items()}}
