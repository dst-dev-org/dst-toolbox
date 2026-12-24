"""Host-independent controls for Windows distribution checks."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import bundle


class WindowsPackage(unittest.TestCase):
    def test_system_imports_are_bare_dll_names(self):
        for name in ("KERNEL32.dll", "api-ms-win-crt-math-l1-1-0.dll", "EXT-MS-WIN-test-l1-1-0.DLL"):
            self.assertTrue(bundle._is_system_dll(name))
        for name in ("api-ms-win-", "api-ms-win-test.dll.bak", "ext-ms-win-../evil.dll", "libgcc.dll"):
            self.assertFalse(bundle._is_system_dll(name))

    def test_closure_for_extension_and_backend(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            files = ["dst-toolbox.exe", "_internal/python313.dll", "_internal/PIL/_imaging.pyd",
                     "_internal/PIL/helper.dll", "backend/ktech.exe"]
            for name in files:
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
            with patch.object(bundle, "check_pe") as check:
                bundle.check_windows_runtime(root)
            checked = {p.relative_to(root).as_posix(): available for (p, available), _ in check.call_args_list}
            self.assertEqual(set(checked), set(files))
            self.assertEqual(checked["backend/ktech.exe"], set())
            self.assertEqual(checked["_internal/PIL/_imaging.pyd"], {"python313.dll", "helper.dll"})
            self.assertNotIn("helper.dll", checked["_internal/python313.dll"])

    def test_delayed_import_must_be_resolvable(self):
        pe = SimpleNamespace(FILE_HEADER=SimpleNamespace(Machine=0x8664),
                             OPTIONAL_HEADER=SimpleNamespace(Magic=0x20B),
                             DIRECTORY_ENTRY_DELAY_IMPORT=[SimpleNamespace(dll=b"PYTHON313.DLL")],
                             close=lambda: None, parse_data_directories=lambda **_: None)
        module = SimpleNamespace(PE=lambda *args, **kwargs: pe,
                                 DIRECTORY_ENTRY={"IMAGE_DIRECTORY_ENTRY_IMPORT": 1,
                                                  "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT": 13})
        with patch.dict(sys.modules, pefile=module):
            with self.assertRaisesRegex(ValueError, "unexpected import"):
                bundle.check_pe(Path("test.pyd"))
            bundle.check_pe(Path("test.pyd"), {"python313.dll"})
