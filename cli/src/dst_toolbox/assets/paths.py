"""One portable naming policy for ZIP members and BILD atlas references."""

import unicodedata

from ..errors import Problem, limit

DEVICES = {"con", "prn", "aux", "nul", "conin$", "conout$"}
DEVICES.update(f"{base}{n}" for base in ("com", "lpt") for n in "123456789¹²³")


def member_key(name):
    limit(len(name), 1024, "member_name")
    key = unicodedata.normalize("NFC", name).casefold()
    for part in key.split("/"):
        device = part.split(".")[0].rstrip(" ")
        if (not part or part.endswith((" ", ".")) or device in DEVICES
                or any(c in '\\:*?"<>|' or ord(c) < 32 for c in part)):
            raise Problem("unsafe_path", "资源成员路径不安全或不兼容")
    return key
