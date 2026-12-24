"""Shared behavior required by the two packaged CLIs."""
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox import selftest
from dst_toolbox.assets import audit, backend, batch, catalog, files
from dst_toolbox.errors import Problem


class IntegratedBackends(unittest.TestCase):
    def test_directory_boundaries_use_same_link_rule(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "art.png").touch()
            # Simulate a Windows junction even on hosts lacking junction support.
            original = Path.lstat
            junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            with patch.object(Path, "lstat", lambda p: junction if p == root else original(p)):
                self.assertTrue(files.is_link(root))
                for function, args, code in (
                    (batch.plan, (root, "tex"), "input_unavailable"),
                    (catalog.files, (root,), "input_unavailable"),
                    (selftest.reference, (root, root), "reference_missing"),
                ):
                    with self.subTest(function=function):
                        with self.assertRaises(Problem) as error:
                            function(*args)
                        self.assertEqual(error.exception.code, code)

    def test_parser_uses_same_timeout_boundary(self):
        with TemporaryDirectory() as directory:
            timeout = Problem("backend_timeout", "timeout", status=2)
            with patch.object(backend, "invoke", side_effect=timeout) as invoke:
                with self.assertRaises(Problem) as error:
                    audit.parse_lua(Path("missing-parser"), b"return 1", Path(directory))
            self.assertEqual(error.exception.code, "backend_timeout")
            invoke.assert_called_once()

    def test_streamed_output_reaches_caller(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with output.open("wb") as stream:
                result = backend.invoke(Path(sys.executable), Path(directory),
                                        ["-c", "print(42)"], 15, stdout=stream)
            self.assertEqual(result, 0)
            self.assertEqual(output.read_bytes().strip(), b"42")

    def test_frozen_queries_directly_under_drive_root(self):
        # An extracted directory such as D:\dst-toolbox has no checkout ancestors.
        import subprocess
        tools = Path(__file__).resolve().parents[2] / "scripts/tools"
        program = """
import sys
from pathlib import Path
tools = Path(sys.argv[1])
sys.path[:0] = [str(tools / name) for name in ('.', 'wiki', 'source', 'verify')]
sys.frozen = True
before = sys.path[:]
root = Path(tools.anchor) / 'dst-toolbox/_internal'
for module in ('dst_paths', 'verify/validate_page', 'wiki/wiki_data', 'wiki/query_wiki', 'source/source_index'):
    source = tools / (module + '.py')
    file = str(root / source.name)
    exec(compile(source.read_bytes(), file, 'exec'), {'__file__': file, '__name__': source.stem})
assert sys.path == before
"""
        subprocess.run([sys.executable, "-B", "-c", program, tools], check=True)
