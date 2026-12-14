import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import start


class LauncherTest(unittest.TestCase):
    @patch("sys.stdout", new_callable=io.StringIO)
    def test_sync_and_running_instance(self, output):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "workbench"
            for directory in ("src", "backend", "dist", "node_modules/typescript/bin", "node_modules/vite/bin"):
                (root / directory).mkdir(parents=True)
            for name in ("package.json", "package-lock.json", "tsconfig.json", "index.html",
                         "dist/index.html", "src/app.tsx", "start.py", "server.ts", "../main.py",
                         "backend/service.py", "node_modules/typescript/bin/tsc", "node_modules/vite/bin/vite.js"):
                (root / name).touch()
            with patch.object(start, "ROOT", root), patch.object(start.shutil, "which", return_value="node"), \
                    patch.object(start.subprocess, "run") as run:
                run.return_value.returncode = 0
                start.prepare(root)
                start.prepare(root)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(output.getvalue().count("正在同步工作台页面"), 1)
                (root / "dist/index.html").write_text("changed")
                start.prepare(root)
                self.assertEqual(run.call_count, 4)
                status = {"release": start.release_version()}
                with start.instance_lock(root / "launch.lock"), patch.object(start, "active_status", return_value=status):
                    start.prepare(root)
                    (root / "backend/service.py").write_text("updated")
                    with self.assertRaises(RuntimeError):
                        start.prepare(root)
                    status["release"] = start.release_version()
                    (root / "src/app.tsx").write_text("updated")
                    with self.assertRaises(RuntimeError):
                        start.prepare(root)
                self.assertEqual(run.call_count, 4)
                old = json.loads((root / "frontend.json").read_text())
                run.return_value.returncode = 1
                with self.assertRaises(RuntimeError):
                    start.prepare(root)
                self.assertEqual(json.loads((root / "frontend.json").read_text()), old)
