"""Compile SCML and publish a verified archive."""

import hashlib
import json
from argparse import Namespace
from pathlib import Path

from ...errors import Problem
from .. import archive
from ..files import is_link, publish, read_bytes, staging
from ..symbols.convert import write_checked, zip_target
from ..symbols.project import frames
from .compiler import sample
from .decompile import SUFFIXES, decoded_frames, extract, load
from .fidelity import Comparison


def pack(options, binary):
    target = zip_target(options.out)
    with staging(target) as stage:
        build, entries, raw, anim, notes = sample(
            Path(options.file), stage, binary, options.timeout, allow_resize=options.allow_resize,
            build_name=options.build_name
        )
        output, result, warnings, _data = write_checked(stage, binary, options, build, entries, raw)
        result.update(
            kind="combined",
            animation_count=anim["animation_count"],
            playback_frame_count=anim["frame_count"],
            animations=[
                {k: a[k] for k in ("bank", "name", "facing", "fps", "frame_count")}
                for a in anim["animations"]
            ],
        )
        result["checks"].append("sampled_timeline")
        return result, publish(output, target), notes + warnings


def verify_project(project, stage, options, binary, data, images, comparison):
    work = stage / "verify"
    work.mkdir()
    build, entries, raw, _, notes = sample(project, work, binary, options.timeout)
    # Avoid a second BC3 compression when measuring recovered image fidelity.
    settings = Namespace(compression="rgba", no_mipmaps=True, timeout=options.timeout)
    output, _, _, rebuilt = write_checked(work, binary, settings, build, entries, raw)
    comparison.compare_anim(data["anim"], rebuilt["anim"])
    decoded = None
    if images is not None:
        pages = {n: b for n, b in archive.members(read_bytes(output)) if n.endswith(".tex")}
        decoded = decoded_frames(rebuilt, pages, work, binary, options.timeout)
    comparison.compare_build(data["build"], rebuilt["build"], images, decoded)
    return notes


def project_snapshot(folder):
    if is_link(folder) or not folder.is_dir():
        raise Problem("unsafe_path", "SCML 发布目录异常")
    files = {}
    for child in folder.iterdir():
        if is_link(child) or not child.is_file() or child.stat().st_nlink != 1:
            raise Problem("unsafe_path", "工程目录中出现意外链接或文件")
        files[child.name] = hashlib.sha256(read_bytes(child)).digest()
    return files


def unpack(options, binary):
    target = Path(options.out)
    with staging(target) as stage:
        data, payloads, warnings = load(options)
        comparison = Comparison(data["build"]["name"] + ".scml")
        if "unresolved_names" in warnings:
            comparison.unknown.append("unresolved_names")
        for i, a in enumerate(data["anim"]["animations"]):
            # krane drops unrecognized masks and Spriter interprets suffixes
            # on unsuffixed (all-direction) names as directional tracks.
            if a["facing"] != 255 and a["facing"] not in SUFFIXES:
                comparison.loss("unsupported_facing", animation=i, facing=a["facing"])
            if a["facing"] == 255 and a["name"].endswith(tuple(SUFFIXES.values())):
                comparison.loss("ambiguous_facing_suffix", animation=i)
            if a["fps"] != 40:
                comparison.loss("timing", animation=i)
            for j, f in enumerate(a["frames"]):
                if f["events"]:
                    comparison.loss("events", animation=i, frame=j)
        try:
            images = decoded_frames(data, payloads, stage, binary, options.timeout, warnings)
        except Problem as exc:
            if exc.code != "unsupported_mesh":
                raise
            images = None
            comparison.unknown.append("nonstandard_mesh_pixels")
        if "canvas_expanded" in warnings:
            # An enlarged canvas is a known difference even when later resampling fails.
            for key, frame in frames(data["build"]["symbols"]):
                n = frame["framenum"]
                size = images[key, n].size
                if size != (frame["w"], frame["h"]):
                    comparison.loss(
                        "pivot_or_size",
                        symbol_id=key,
                        build_frame=n,
                        declared=[frame["w"], frame["h"]],
                        recovered=list(size),
                    )
        edit = stage / "project"
        path = extract(stage, edit, data, payloads, images, binary, options.timeout)
        snapshot = project_snapshot(edit)
        try:
            notes = verify_project(path, stage, options, binary, data, images, comparison)
            warnings.extend(notes)
        except Problem as exc:
            if exc.code not in {
                "unsupported_mesh",
                "limit_exceeded",
                "unsupported_name",
                "empty_mainline",
                "overlapping_facing",
                "short_animation",
                "invalid_key_time",
                "unreferenced_key",
                "name_collision",
                "overlapping_frames",
                "geometry_mismatch",
            }:
                raise
            comparison.unknown.append(exc.code)
        report = comparison.report()
        if comparison.losses or comparison.unknown:
            code = "conversion_loss" if comparison.losses else "conversion_unverified"
            if options.strict:
                raise Problem(
                    code,
                    "严格模式未通过往返核验",
                    status=1 if comparison.losses else 2,
                    conversion=report,
                )
            warnings.append(code)
        report["warnings"] = list(dict.fromkeys(warnings))
        if snapshot != project_snapshot(edit):
            raise Problem("stage_conflict", "验证期间工程内容发生变化")
        with (edit / "conversion.json").open("x", encoding="utf8") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return report, publish(edit, target), report["warnings"]
