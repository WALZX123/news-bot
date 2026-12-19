import re
import unittest
from pathlib import Path


class LauncherTests(unittest.TestCase):
    def test_navigation_entries(self):
        root = Path(__file__).resolve().parents[2]
        frontend = (root / "workbench/src/main.tsx").read_text(encoding="utf8")
        pages = dict(re.findall(r"id: '([a-z]+)', label: '([^']+)', icon:", frontend))
        launcher = (root / "workbench/start.ps1").read_text(encoding="utf8")
        allowed = next(line for line in launcher.splitlines() if "$Page =" in line)
        self.assertEqual(set(pages), set(re.findall(r"'([a-z]+)'", allowed)))
        guide = (root / "README.md").read_text(encoding="utf8")
        for page, label in pages.items():
            with self.subTest(page=page):
                name = "启动工作台.cmd" if page == "home" else f"打开{label}.cmd"
                command = (root / name).read_text(encoding="ascii").splitlines()[1]
                suffix = "" if page == "home" else f" -Page {page}"
                self.assertTrue(command.endswith(r'"%~dp0workbench\start.ps1" -Action Open' + suffix))
                self.assertIn(f"[{name}]({name})", guide)
