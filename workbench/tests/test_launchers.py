import re
import subprocess
import sys
import unittest
from pathlib import Path


class LauncherTests(unittest.TestCase):
    def test_service_import_from_workbench(self):
        # A fresh interpreter must not inherit the repository root from the test runner.
        result = subprocess.run(
            [sys.executable, "-E", "-B", "-c", "import backend.service"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_navigation_entries(self):
        root = Path(__file__).resolve().parents[2]
        frontend = (root / "workbench/src/main.tsx").read_text(encoding="utf8")
        pages = dict(re.findall(r"id: '([a-z]+)', label: '([^']+)', icon:", frontend))
        launcher = (root / "workbench/start.ps1").read_text(encoding="utf8")
        allowed = next(line for line in launcher.splitlines() if "$Page =" in line)
        self.assertEqual(set(pages), set(re.findall(r"'([a-z]+)'", allowed)))
        guide = (root / "README.md").read_text(encoding="utf8")
        entries = {
            "停止工作台.cmd": r'"%~dp0workbench\start.ps1" -Action Stop',
            "启动自动化.cmd": r'"%~dp0automation.ps1" -Action Start -Mode Full',
            "停止自动化.cmd": r'"%~dp0automation.ps1" -Action Stop',
            "workbench/启动工作台.cmd": r'"%~dp0start.ps1" -Action Open',
            "workbench/停止工作台.cmd": r'"%~dp0start.ps1" -Action Stop',
        }
        self.assertIn("home", pages)
        for page, label in pages.items():
            with self.subTest(page=page):
                name = "启动工作台.cmd" if page == "home" else f"打开{label}.cmd"
                suffix = "" if page == "home" else f" -Page {page}"
                entries[name] = r'"%~dp0workbench\start.ps1" -Action Open' + suffix
        actual = {p.relative_to(root).as_posix() for directory in (root, root / "workbench")
                  for p in directory.glob("*.cmd")}
        self.assertEqual(set(entries), actual)
        for name, target in entries.items():
            with self.subTest(entry=name):
                lines = (root / name).read_text(encoding="ascii").splitlines()
                self.assertEqual(lines[1], "powershell.exe -NoProfile -ExecutionPolicy Bypass -File " + target)
                self.assertEqual(lines[2:], ["if errorlevel 1 (", "    pause", "    exit /b %errorlevel%", ")", "exit /b 0"])
                self.assertIn(f"]({name})", guide)
