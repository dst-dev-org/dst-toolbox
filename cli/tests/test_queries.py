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
        for target, code in (("../page#one", "invalid_arguments"), ("index", "invalid_arguments"),
                             ("absent#one", "page_missing"), ("index#absent", "chapter_missing")):
            result = self.call("wiki", "read", target, *root, status=2)
            self.assertEqual(result["code"], code)
        self.assertEqual(self.call("wiki", "search", "idle", *root, "--limit", "51",
                                   status=2)["code"], "invalid_arguments")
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

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "requires PyYAML")
    def test_localized_query_diagnostics(self):
        home_root = self.cwd / "profile"
        home_root.mkdir()
        home = {"HOME": str(home_root), "USERPROFILE": str(home_root)}
        missing = self.call("wiki", "read", "index#one", status=2, env=home)
        self.assertEqual(missing["code"], "config_missing")
        config = home_root / ".dst-wiki/config.json"
        config.parent.mkdir()
        config.write_text("[]")
        self.assertEqual(self.call("wiki", "read", "index#one", status=2, env=home)["code"],
                         "invalid_knowledge_root")
        wiki = self.cwd / "wiki"
        wiki.mkdir()
        page = wiki / "index.md"
        page.write_text("---\ntype: index\n---\n# Nav\n## One\nfirst\n## One\nlast\n", encoding="utf-8")
        root = ["--knowledge-root", self.cwd]
        duplicate = self.call("wiki", "read", "index#one", *root, status=2)
        self.assertEqual(duplicate["code"], "chapter_ambiguous")
        page.write_text("---\ntype: [x\n---\n# Nav\n## One\nbody\n", encoding="utf-8")
        self.assertEqual(self.call("wiki", "read", "index#one", *root, status=2)["code"], "invalid_metadata")
        index = self.cwd / "bad.json"
        index.write_text("{")
        self.assertEqual(self.call("wiki", "search", "x", *root, "--index", index, status=2)["code"],
                         "invalid_index")

    def test_doctor_without_pyyaml(self):
        entry = TOOLS.parents[1] / "cli/bin/dst-toolbox"
        result = subprocess.run([sys.executable, "-I", "-S", "-B", entry, "--json", "doctor", "--for",
                                 "wiki.search"], cwd=self.cwd, capture_output=True, timeout=15)
        self.assertEqual((result.returncode, result.stderr), (2, b""))
        payload = json.loads(result.stdout)
        self.assertEqual(payload["code"], "missing_query_tools")
        self.assertIs(payload["data"]["available"], False)

    def test_bad_source_index(self):
        args = ("source", "query", "definition", "x", "--source-root", self.cwd, "--snapshot-root", self.cwd)
        self.assertEqual(self.call(*args, "--limit", "21", status=2)["code"], "invalid_arguments")
        path = self.cwd / "source-index/index.json"
        path.parent.mkdir()
        path.write_text("[]")
        self.assertEqual(self.call(*args, status=2)["code"], "query_schema_error")
        path.write_text('{"index_version":1,"version":{"scheme":"fixture"}}')
        self.assertEqual(self.call(*args, status=2)["code"], "index_incomplete")
