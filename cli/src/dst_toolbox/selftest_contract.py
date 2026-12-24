"""Shared evidence format for the frozen selftest and the stdlib-only Git driver."""

TRACKS = (("demo", 2), ("rig", 24))
FILES = (*(track + ".zip" for track, _ in TRACKS), "equipped.zip", "icons.xml", "icons.tex", "icon.png", "frame.png")
FIELDS = {"schema", "kind", "platform", "machine", "cli_version", "matched", "checks", "files"}
LOCAL = {"texture", "dxt5", "lua", "local_atlas", "replace", "render",
         *(f"local-{track}-roundtrip" for track, _ in TRACKS)}
PEER = LOCAL | {"peer_atlas", "compare-equipped", "peer_pixels",
                *(f"compare-{track}" for track, _ in TRACKS),
                *(f"peer-{track}-roundtrip" for track, _ in TRACKS)}
