"""Create a new BILD or BILD + ANIM package and publish only after readback."""

from pathlib import Path

from ..files import publish, staging
from ..symbols.convert import write_checked, zip_target
from . import manifest, writer


def pack(options, binary):
    target = zip_target(options.out)
    with staging(target) as stage:
        build, entries, bank, actions, notes = manifest.load(Path(options.file))
        raw = writer.encode(build, bank, actions)
        output, result, warnings, data = write_checked(stage, binary, options, build, entries, raw)
        summaries = writer.verify(data.get("anim"), data["build"], bank, actions)
        result.update(
            kind=data["kind"],
            bank=bank,
            animations=summaries,
            animation_count=len(actions),
            playback_frame_count=sum(len(a.frames) for a in actions),
        )
        if actions:
            result["checks"].append("animation_timeline")
        return result, publish(output, target), notes + warnings
