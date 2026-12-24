"""Compare the JSON envelope with the original tools using temporary snapshots."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

from test_texture import BACKEND, ConversionCase
from test_workflows import PARSER

TOOLS = Path(__file__).resolve().parents[2] / "scripts/tools"


class Queries(ConversionCase):
    def old(self, script, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", "-X", "utf8", TOOLS / script, *args], cwd=self.cwd))

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "requires PyYAML")
    def test_wiki(self):
        wiki = self.cwd / "wiki"
        wiki.mkdir()
        page = wiki / "index.md"
        page.write_text("---\ntype: index\n---\n# Nav\n## One\nbody\n", encoding="utf-8")
        root = ["--knowledge-root", self.cwd]
        data = self.call("wiki", "read", "index#one", *root)["data"]
        old = self.old("wiki/query_wiki.py", "--wiki-root", wiki, "read", "index#one")
        self.assertEqual(data["native_report"], old)
        self.assertEqual(data["native_exit"], 0)
        self.assertFalse((self.cwd / "output").exists())
        self.call("wiki", "read", "../page#one", *root, status=2)
        self.call("wiki", "read", "index#absent", *root, status=2)
        result = self.call("wiki", "search", "idle", *root, status=2)
        self.assertEqual(result["code"], "index_missing")
        payload = {"index_version": 1, "pages": [], "coverage": {},
                   "inventory": {"index.md": hashlib.sha256(page.read_bytes()).hexdigest()}}
        raw = json.dumps(payload, separators=(",", ":")) + "\n"
        payload["payload_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
        path = self.cwd / "index.json"
        path.write_text(json.dumps(payload))
        search = ["search", "idle", "--index", path]
        old = self.old("wiki/query_wiki.py", "--wiki-root", wiki, *search)
        self.assertEqual(self.call("wiki", *search, *root)["data"]["native_report"], old)
        page.write_text("changed")
        stale = self.call("wiki", *search, *root, status=2)
        self.assertEqual((stale["code"], stale["data"]["native_exit"]), ("index_stale", 1))
        self.assertEqual(stale["data"]["native_report"]["index_state"], "stale")

    @unittest.skipUnless(BACKEND and (Path(BACKEND) / PARSER).is_file(), "requires fullmoon-dst")
    def test_source(self):
        source = self.cwd / "source"
        source.mkdir()
        lua = source / "a.lua"
        lua.write_text('local function sample() end\nsample()')
        snap = self.cwd / "snap"
        subprocess.check_output([sys.executable, "-B", TOOLS / "source/parse_scripts.py", "--source-root", source, "--version-scheme", "fixture",
                 "--version", "case", "--snapshot-id", "case", "--output", snap,
                 "--binary", Path(BACKEND) / PARSER, "a.lua"], cwd=self.cwd)
        common = ["--snapshot-root", snap, "--source-root", source]
        self.old("source/source_index.py", "build", *common)
        args = ["query", "definition", "sample", *common]
        old = self.old("source/source_index.py", *args)
        self.assertEqual(self.call("source", *args)["data"]["native_report"], old)
        self.assertEqual(old["returned"], 1)
        lua.write_text("return 0")
        report = self.call("source", *args, status=2)
        self.assertEqual(report["code"], "index_stale")
        self.assertEqual(report["data"]["native_report"]["stale_paths"], ["a.lua"])
