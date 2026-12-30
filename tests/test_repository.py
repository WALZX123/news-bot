"""Exercise the actual staged-file check without touching the developer's index."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class RepositoryTests(unittest.TestCase):
    def test_generated_files_and_staged_secrets_are_rejected(self):
        project = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            (root / "web/templates").mkdir(parents=True)
            (root / "web/__init__.py").touch()
            for name in (".gitignore", "tools/check_project.py"):
                shutil.copyfile(project / name, root / name)

            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, env=env)

            def check():
                return subprocess.run([sys.executable, "-B", "tools/check_project.py", "--staged"],
                                      cwd=root, env=env, capture_output=True, timeout=30)

            git("init", "-q")
            for name in ("requirements.lock", "config.example.yaml", "Desktop.cs"):
                (root / name).touch()
            git("add", "--", "requirements.lock", "config.example.yaml", "Desktop.cs")
            self.assertEqual(check().returncode, 0)
            artifacts = ["app.exe", "shortcut.lnk", "build.tmp", "desktop.ini", "Thumbs.db"]
            for name in artifacts:
                (root / name).touch()
            self.assertEqual(set(git("ls-files", "-oi", "--exclude-per-directory=.gitignore").decode().splitlines()),
                             set(artifacts))
            token = "sk-" + "x" * 30
            (root / "Desktop.cs").write_text(token)
            git("add", "-f", "--", "Desktop.cs", *artifacts)
            (root / "Desktop.cs").write_text("")
            result = check()
            self.assertEqual(result.returncode, 1)
            for name in [*artifacts, "Desktop.cs"]:
                self.assertIn(name.encode(), result.stderr)
            self.assertNotIn(token.encode(), result.stderr)
