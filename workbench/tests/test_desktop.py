"""Exercise the built Windows entry with inert local scripts, never the real scheduler."""
from pathlib import Path
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == "nt", "Windows launcher")
class DesktopTests(unittest.TestCase):
    def test_exe_routes_only_known_pages_and_stop(self):
        with TemporaryDirectory(prefix="新闻 测试 ") as directory:
            root = Path(directory)
            exe = root / "新闻机器人.exe"
            subprocess.run([sys.executable, "-B", ROOT / "tools/build_desktop.py", exe],
                           check=True, timeout=45)
            (root / "workbench").mkdir()
            target = root / "workbench/start.ps1"
            target.write_text(
                'param($Action,$Page,[switch]$AppWindow)\n'
                '"$Action|$Page|$AppWindow" | Set-Content -Encoding ascii result.txt\n',
                encoding="ascii")
            pages = re.findall(r"id: '([a-z]+)', label: '[^']+', icon:",
                               (ROOT / "workbench/src/main.tsx").read_text(encoding="utf8"))
            self.assertIn("home", pages)
            result = root / "result.txt"
            for page in pages:
                args = [] if page == "home" else [page]
                subprocess.run([exe, *args], cwd=root.parent, timeout=20, check=True)
                self.assertEqual(result.read_text().strip(), f"Open|{page}|True")
                result.unlink()
            subprocess.run([exe, "--stop"], timeout=20, check=True)
            self.assertEqual(result.read_text().strip(), "Stop||False")
            result.unlink()
            self.assertEqual(subprocess.run([exe, "news -Action Stop"], timeout=10).returncode, 2)
            self.assertFalse(result.exists())
