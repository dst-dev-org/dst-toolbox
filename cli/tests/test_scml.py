"""Black-box tests with the M5 native trio. Never use installed game assets."""

import copy
import json
import shutil
import struct
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from samples import archive
from test_texture import BACKEND, ConversionCase
from windows_support import copy_tool, install_stub, stub_env, tool_name, WINDOWS

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NATIVE = (
    BACKEND
    and (Path(BACKEND) / tool_name("krane")).is_file()
    and (Path(BACKEND) / tool_name("klei-scml-stage")).is_file()
)


@unittest.skipUnless(NATIVE, "requires M5 native backends")
class Scml(ConversionCase):
    def setUp(self):
        super().setUp()
        shutil.copytree(EXAMPLES / "scml", self.cwd / "中文 工程")
        self.path = self.cwd / "中文 工程/demo.scml"
        self.tree = ET.parse(self.path)
        self.clip = self.tree.find("entity/animation")

    def pack(self, target="a.zip", status=0):
        self.tree.write(self.path)
        result = self.call(
            "assets", "anim", "pack", self.path, "--compression", "rgba", "--out", target, status=status
        )
        if status:
            self.assertFalse((self.cwd / target).exists())
        return result

    def unpack(self, source="a.zip", folder="edit", status=0, strict=True, extra=()):
        result = self.call(
            "assets",
            "anim",
            "unpack",
            source,
            *extra,
            "--out",
            folder,
            *(["--strict"] if strict else []),
            status=status,
        )
        dest = self.cwd / folder
        if status:
            self.assertFalse(dest.exists())
        else:
            report = json.loads((dest / "conversion.json").read_bytes())
            self.assertEqual(report, result["data"])
            self.assertTrue((dest / report["project"]).is_file())
        return result

    def details(self, source="a.zip"):
        self.call("assets", "validate", source)
        return self.call("assets", "inspect", source, "--details")["data"]

    def members(self):
        with ZipFile(self.cwd / "a.zip") as z:
            return {n: z.read(n) for n in z.namelist()}

    def test_explicit_build_name_and_empty_meta(self):
        ET.SubElement(self.clip, "meta")
        source = self.path.with_name("中文动作.scml")
        self.tree.write(source)
        args = ("assets", "anim", "pack", source, "--build-name", "test_alias")
        self.call(*args, "--out", "a.zip")
        self.assertEqual(self.details()["build"]["name"], "test_alias")
        ET.SubElement(self.clip.find("meta"), "tagline")
        self.tree.write(source)
        self.assertEqual(self.call(*args, "--out", "bad.zip", status=2)["code"], "unsupported_track")
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_multilayer_roundtrip(self):
        self.pack()
        before = self.details()
        action = before["anim"]["animations"][0]
        self.assertEqual(
            (action["bank"], action["name"], action["fps"], action["facing"]),
            ("demo_bank", "idle", 40, 8),
        )
        self.assertEqual([f["bounds"] for f in action["frames"]], [[3.5, 9, 50, 53], [7, 4, 58, 53]])
        self.assertEqual([f["elements"][1]["matrix"][-2:] for f in action["frames"]], [[2, -3], [9, -8]])
        check = self.unpack()["data"]
        self.assertEqual(
            (check["status"], check["checked_images"], check["checked_frames"]), ("verified", 2, 2)
        )
        self.call(
            "assets", "anim", "pack", "edit/demo.scml", "--out", "again.zip", "--compression", "rgba"
        )
        self.assertEqual(before["anim"], self.details("again.zip")["anim"])
        with ZipFile(self.cwd / "again.zip") as z:
            self.assertEqual(z.read("anim.bin"), self.members()["anim.bin"])

    def test_file_change_uses_current_pivot(self):
        body, spark = self.tree.findall("folder")
        second = spark.find("file")
        second.set("id", "1")
        body.append(second)
        self.tree.getroot().remove(spark)
        self.clip.remove(self.clip.findall("timeline")[1])
        for key in self.clip.findall("mainline/key"):
            key.remove(key.findall("object_ref")[1])
        self.clip.findall("timeline/key/object")[1].set("file", "1")
        self.pack()
        frame = self.details()["anim"]["animations"][0]["frames"][1]
        self.assertEqual(frame["elements"][0]["matrix"][-2:], [9, -8])
        self.assertEqual(frame["bounds"], [4, -11, 22, 14])
        self.assertEqual(self.unpack()["data"]["checked_images"], 2)

    def test_same_layer_digits_and_directions(self):
        for track in self.clip.findall("timeline"):
            track.set("name", "gear_01")
        extra = copy.deepcopy(self.clip)
        extra.set("name", "idle_side")
        extra.set("id", "1")
        self.tree.find("entity").append(extra)
        self.pack()
        anim = self.details()["anim"]
        self.assertEqual([a["facing"] for a in anim["animations"]], [8, 5])
        items = anim["animations"][0]["frames"][0]["elements"]
        self.assertEqual([anim["names"][str(item["layer_id"])] for item in items], ["gear_01"] * 2)
        self.assertEqual([anim["names"][str(item["symbol_id"])] for item in items], ["spark", "body"])
        self.unpack()

    def test_parent_rotation_and_cycle(self):
        track = ET.SubElement(self.clip, "timeline", id="2", name="joint", object_type="bone")
        for i, key in enumerate(self.clip.findall("mainline/key")):
            ET.SubElement(key, "bone_ref", id="0", timeline="2", key=str(i))
            key.find("object_ref").set("parent", "0")
            node = ET.SubElement(track, "key", id=str(i), time=str(i * 25))
            ET.SubElement(node, "bone", x="10", y="12", angle="90")
        self.pack()
        first = self.details()["anim"]["animations"][0]["frames"][0]
        self.assertEqual(first["elements"][1]["matrix"], [0, -1, 1, 0, 7, -14])
        self.unpack()
        self.clip.find("mainline/key/bone_ref").set("parent", "0")
        self.assertEqual(self.pack("bad.zip", 1)["code"], "invalid_bone_parent")

    def test_tick_boundaries(self):
        self.clip.set("length", "24")
        self.assertEqual(self.pack(status=1)["code"], "short_animation")
        for ms in (25, 26, 49, 50, 51):
            self.clip.set("length", str(ms))
            result = self.pack(f"ms{ms}.zip")
            self.assertEqual(result["data"]["playback_frame_count"], ms // 25)
            self.assertEqual("partial_tick" in result["warnings"], ms % 25 != 0)
        self.unpack("ms25.zip")

    def test_split_and_bad_partner(self):
        self.pack()
        content = self.members()
        (self.cwd / "only.bin").write_bytes(content.pop("anim.bin"))
        (self.cwd / "build.zip").write_bytes(archive(content))
        self.unpack("only.bin", folder="paired", extra=("--build", "build.zip"))
        self.unpack("only.bin", status=2)
        self.unpack("build.zip", status=2)
        content["build.bin"] = content["build.bin"].replace(b"body", b"bady")
        (self.cwd / "wrong.zip").write_bytes(archive(content))
        self.unpack("only.bin", extra=("--build", "wrong.zip"), status=1)

    def test_events_and_shear(self):
        self.pack()
        contents = self.members()
        data = bytearray(contents["anim.bin"])
        # 24-byte header, 21-byte action header, 16-byte bounds and 4-byte event count.
        struct.pack_into("<I", data, 16, 1)
        struct.pack_into("<I", data, 61, 1)
        struct.pack_into("<f", data, 69 + 12 + 8, 0.6)
        data[65:65] = struct.pack("<I", 111721250)
        contents["anim.bin"] = bytes(data)
        (self.cwd / "changed.zip").write_bytes(archive(contents))
        result = self.unpack("changed.zip", status=1)
        self.assertEqual(result["code"], "conversion_loss")
        edit = self.unpack("changed.zip", strict=False)["data"]
        self.assertTrue({"events", "matrix"} <= {d["code"] for d in edit["losses"]})

    def test_30fps_report(self):
        self.call("assets", "anim", "pack", EXAMPLES / "animation/crystal.json", "--out", "a.zip")
        self.assertEqual(self.unpack(status=1)["code"], "conversion_loss")
        report = self.unpack(strict=False)["data"]
        self.assertEqual(report["status"], "lossy")
        self.assertIn("timing", [d["code"] for d in report["losses"]])
        self.assertTrue((self.cwd / "edit/swap_crystal-0.png").is_file())

    def test_scaled_uv_unverified(self):
        self.pack()
        contents = self.members()
        data = bytearray(contents["build.bin"])
        # Locate the vertex section after two one-frame symbols.
        pos = 16 + 4 + 4 + 4 + 4 + len(b"atlas-0.tex") + 2 * 40 + 4
        for offset in range(pos + 12, pos + 6 * 24, 24):
            struct.pack_into("<f", data, offset, struct.unpack_from("<f", data, offset)[0] * 0.7)
        contents["build.bin"] = bytes(data)
        (self.cwd / "scaled.zip").write_bytes(archive(contents))
        result = self.unpack("scaled.zip", status=2)
        self.assertEqual(result["code"], "conversion_unverified")
        self.assertIn(
            "nonstandard_mesh_pixels", self.unpack("scaled.zip", strict=False)["data"]["not_checked"]
        )

    def test_zip_preflight(self):
        self.pack()
        normal = self.members()
        for field, old, new in [
            ("build.bin", b"demo", b"../x"),
            ("build.bin", b"body", b"../a"),
            ("build.bin", b"atlas-0.tex", b"../evil.tex"),
        ]:
            contents = dict(normal)
            contents[field] = contents[field].replace(old, new)
            (self.cwd / "bad.zip").write_bytes(archive(contents))
            self.unpack("bad.zip", status=1)
        self.assertFalse((self.cwd / "x.scml").exists())
        normal.pop("atlas-0.tex")
        (self.cwd / "missing.zip").write_bytes(archive(normal))
        self.assertEqual(self.unpack("missing.zip", status=2)["code"], "missing_texture")

    def test_path_with_valid_symbol_hash(self):
        self.pack()
        content = self.members()
        # Both hashes are correct. Structural validation alone cannot protect krane's output paths.
        for key in ("build.bin", "anim.bin"):
            raw = content[key].replace(b"body", b"../a")
            content[key] = raw.replace(struct.pack("<I", 111721250), struct.pack("<I", 1930385266))
        (self.cwd / "escape.zip").write_bytes(archive(content))
        self.call("assets", "validate", "escape.zip")
        self.assertEqual(self.unpack("escape.zip", status=1)["code"], "unsupported_name")

    def test_folder_and_file_conflicts_before_sampling(self):
        folders = self.tree.findall("folder")
        folders[1].set("name", "BODY")
        self.assertEqual(self.pack(status=1)["code"], "duplicate_symbol")
        folders[1].set("name", "spark")
        for first, other in ((0, 1), (1, 0)):
            folders[first].find("file").set("name", "art/body.png")
            folders[other].find("file").set("name", "art/body.png/spark.png")
            self.assertEqual(self.pack(status=1)["code"], "image_path_conflict")

    def test_unrepresentable_facing_reports_loss(self):
        self.pack()
        parts = self.members()
        raw = bytearray(parts["anim.bin"])
        offset = 28 + struct.unpack_from("<I", raw, 24)[0]
        for mask in (3, 12):
            raw[offset] = mask
            parts["anim.bin"] = bytes(raw)
            (self.cwd / "mask.zip").write_bytes(archive(parts))
            report = self.unpack("mask.zip", status=1)
            self.assertIn("unsupported_facing", {item["code"] for item in report["data"]["conversion"]["losses"]})

    def test_xml_preflight(self):
        a, b = self.tree.findall("folder/file")
        b.set("name", "art/body.png")
        self.assertEqual(self.pack(status=1)["code"], "duplicate_image_key")
        b.set("name", "../spark.png")
        self.pack(status=1)
        b.set("name", "art/spark.png")
        a.set("width", "33")
        self.assertEqual(self.pack(status=1)["code"], "size_mismatch")
        a.set("width", "32")
        self.clip.find("mainline/key/object_ref").set("key", "90")
        self.pack(status=1)
        self.path.write_text("<!DOCTYPE x><spriter_data/>")
        self.call("assets", "anim", "pack", self.path, "--out", "bad.zip", status=1)
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_backend_dependencies(self):
        folder = self.cwd / "only-tex"
        folder.mkdir()
        copy_tool(folder, "ktech")
        self.call("doctor", "--for", "assets.anim.unpack", backend=folder, status=2)
        self.call("assets", "anim", "pack", self.path, "--out", "bad.zip", backend=folder, status=2)
        self.call(
            "assets",
            "anim",
            "pack",
            EXAMPLES / "animation/crystal.json",
            "--out",
            "good.zip",
            backend=folder,
        )

    def test_interpolation_and_build_duration(self):
        self.clip.set("length", "75")
        self.clip.set("name", "BUILD")
        for k in self.clip.findall(".//key"):
            if k.get("time") == "25":
                k.set("time", "50")
        result = self.pack()
        self.assertIn("build_duration_rule", result["warnings"])
        data = self.details()
        self.assertEqual(data["build"]["symbols"][0]["frames"][0]["duration"], 10)
        frames = data["anim"]["animations"][0]["frames"]
        self.assertEqual(frames[1]["elements"][1]["matrix"][-2:], [5.5, -5.5])
        self.unpack()
        self.clip.set("name", "BUILD_PLAYER")
        self.pack("player.zip")
        self.assertEqual(self.details("player.zip")["build"]["symbols"][0]["frames"][0]["duration"], 1)

    def test_visibility_and_held_nonlooping_sprite(self):
        self.clip.set("length", "150")
        self.clip.set("looping", "false")
        # Keep only the first body key. At 25 ms the spark disappears.
        body, spark = self.clip.findall("timeline")
        body.remove(body.findall("key")[1])
        spark.remove(spark.findall("key")[1])
        key = self.clip.findall("mainline/key")[1]
        key.remove(key.findall("object_ref")[1])
        key.find("object_ref").set("key", "0")
        self.pack()
        frames = self.details()["anim"]["animations"][0]["frames"]
        self.assertEqual([len(f["elements"]) for f in frames], [2, 1, 1, 1, 1, 1])
        self.unpack()

    def test_native_false_success(self):
        self.pack()
        self.call("doctor", "--for", "assets.anim.pack", "--input-format", "scml")
        folder = self.cwd / "backend"
        folder.mkdir()
        for tool in ("ktech", "klei-scml-stage"):
            copy_tool(folder, tool)
        if WINDOWS:
            install_stub(folder, "krane", self)
            env = stub_env("krane_zero")
        else:
            krane = folder / tool_name("krane")
            krane.write_text("#!/bin/sh\nexit 0\n")
            krane.chmod(0o755)
            env = None
        result = self.call(
            "assets", "anim", "unpack", "a.zip", "--out", "bad", backend=folder, status=2, env=env
        )
        self.assertEqual(result["code"], "backend_output_missing")
        self.assertFalse((self.cwd / "bad").exists())

    def test_key_time_and_native_element_coverage(self):
        keys = self.clip.findall("mainline/key")
        for index, key in enumerate(keys):
            key.find("object_ref").set("key", str(1 - index))
        self.assertEqual(self.pack("stale.zip", 1)["code"], "stale_mainline_ref")

    def test_empty_native_frames_are_not_success(self):
        folder = self.cwd / "stub"
        folder.mkdir()
        copy_tool(folder, "ktech")
        if WINDOWS:
            install_stub(folder, "klei-scml-stage", self)
            env = stub_env(
                "stage_drop_elements",
                DST_REAL_STAGE=Path(BACKEND) / tool_name("klei-scml-stage"),
            )
        else:
            stub = folder / tool_name("klei-scml-stage")
            real = Path(BACKEND) / stub.name
            stub.write_text(
                f'#!/bin/sh\n"{real}" "$@" || exit 1\n/usr/bin/sed -i "" "/<element /d" sampled/animation.xml\n'
            )
            stub.chmod(0o755)
            env = None
        result = self.call(
            "assets", "anim", "pack", self.path, "--out", "bad.zip", backend=folder, status=1, env=env
        )
        self.assertEqual(result["code"], "sample_elements")
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_krane_unexpected_sibling(self):
        self.pack()
        folder = self.cwd / "stub"
        folder.mkdir()
        for tool in ("ktech", "klei-scml-stage"):
            copy_tool(folder, tool)
        if WINDOWS:
            install_stub(folder, "krane", self)
            env = stub_env("krane_unexpected", DST_REAL_KRANE=Path(BACKEND) / tool_name("krane"))
        else:
            krane = folder / tool_name("krane")
            real = Path(BACKEND) / krane.name
            krane.write_text(
                f'#!/bin/sh\n"{real}" "$@" || exit 1\nmkdir -p project\ntouch project/unexpected.png\n'
            )
            krane.chmod(0o755)
            env = None
        self.call(
            "assets", "anim", "unpack", "a.zip", "--out", "bad", backend=folder, status=1, env=env
        )
        self.assertFalse((self.cwd / "bad").exists())

    def test_two_level_rig(self):
        self.path = self.cwd / "中文 工程/rig.scml"
        self.tree = ET.parse(self.path)
        self.pack()
        frames = self.details()["anim"]["animations"][0]["frames"]
        self.assertEqual(len(frames), 24)
        # Exact float32 samples from the Windows x64 exchange. A local round trip
        # alone misses fused multiply-add drift on arm64, even with identical pixels.
        for index, x, y in (
            (4, 11.419443130493164, -8.208118438720703),
            (7, 9.00929069519043, -10.428071022033691),
            (9, 6.53826904296875, -11.281238555908203),
            (15, 6.53826904296875, -11.281238555908203),
            (17, 9.00929069519043, -10.428071975708008),
        ):
            with self.subTest(frame=index):
                self.assertEqual(frames[index]["elements"][1]["matrix"][-2:], [x, y])
        self.assertEqual(frames[4]["bounds"][0], 19.73574447631836)
        self.assertEqual(frames[7]["bounds"][0], 22.010766983032227)
        self.assertEqual(frames[17]["bounds"][:2], [22.010766983032227, -9.46976375579834])
        # Root 90 degrees, child 30 degrees. Combined angle is 120 degrees.
        for x, y in zip(
            frames[12]["elements"][0]["matrix"], [-0.5, -0.8660254, 0.8660254, -0.5, 6.803848, 0.464102]
        ):
            self.assertAlmostEqual(x, y, places=5)
        self.assertEqual(self.unpack()["data"]["checked_frames"], 24)

    def test_legacy_scml_size_is_opt_in_and_preserves_pixel_pivot(self):
        file = self.tree.find("folder/file")
        file.set("width", "24")
        file.set("height", "40")
        self.assertEqual(self.pack(status=1)["code"], "size_mismatch")
        original = self.path.read_bytes()
        result = self.call("assets", "anim", "pack", self.path, "--allow-resize", "--out", "a.zip")
        self.assertIn("canvas_resized", result["warnings"])
        f = self.details()["build"]["symbols"][0]["frames"][0]
        self.assertEqual((f["w"], f["h"], f["x"], f["y"]), (32, 48, 10, 14))
        self.assertEqual(self.path.read_bytes(), original)
        self.call(
            "assets",
            "anim",
            "pack",
            EXAMPLES / "animation/crystal.json",
            "--allow-resize",
            "--out",
            "bad.zip",
            status=2,
        )

    def test_mesh_beyond_declared_canvas(self):
        self.pack()
        contents = self.members()
        data = bytearray(contents["build.bin"])
        # Original 32x48 body anchored at (8,12). Old authoring data claims 24x40.
        pos = 16 + 4 + 4 + 4 + 4 + len(b"atlas-0.tex") + 8 + 8
        self.assertEqual(struct.unpack_from("<4f", data, pos), (8, 12, 32, 48))
        struct.pack_into("<4f", data, pos, 4, 8, 24, 40)
        contents["build.bin"] = bytes(data)
        (self.cwd / "old.zip").write_bytes(archive(contents))
        report = self.unpack("old.zip", strict=False)["data"]
        self.assertEqual(report["checked_images"], 2)
        self.assertIn("canvas_expanded", report["warnings"])
        self.assertIn("pivot_or_size", {item["code"] for item in report["losses"]})
        node = ET.parse(self.cwd / "edit/demo.scml").find("folder/file")
        self.assertEqual((node.get("width"), node.get("height")), ("32", "48"))
        self.assertAlmostEqual(float(node.get("pivot_x")), 0.25)
        self.assertAlmostEqual(float(node.get("pivot_y")), 0.75)
        self.assertEqual(self.unpack("old.zip", "strict", status=1)["code"], "conversion_loss")
        self.call("assets", "build", "unpack", "old.zip", "--out", "unsafe", status=2)

        # A failed verification on a second feature must not erase a known canvas change.
        stub = self.cwd / "legacy-stub"
        stub.mkdir()
        for tool in ("ktech", "klei-scml-stage"):
            copy_tool(stub, tool)
        if WINDOWS:
            install_stub(stub, "krane", self)
            env = stub_env("krane_short_length", DST_REAL_KRANE=Path(BACKEND) / tool_name("krane"))
        else:
            krane = stub / tool_name("krane")
            real = Path(BACKEND) / tool_name("krane")
            krane.write_text(
                f'#!/bin/sh\n"{real}" "$@" || exit 1\n'
                '/usr/bin/sed -i "" \'s/length="[0-9]*"/length="20"/g\' native/demo.scml\n'
            )
            krane.chmod(0o755)
            env = None
        failure = self.call(
            "assets", "anim", "unpack", "old.zip", "--strict", "--out", "blocked", backend=stub,
            status=1, env=env,
        )
        self.assertEqual(failure["code"], "conversion_loss")
        self.assertIn("short_animation", failure["data"]["conversion"]["not_checked"])
        self.assertFalse((self.cwd / "blocked").exists())
