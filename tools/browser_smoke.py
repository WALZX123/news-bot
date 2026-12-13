"""Headless browser check for the disposable MySQL fixture only."""
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def check(cfg, root, chrome):
    conf = root / "fixture.yaml"
    conf.write_text(json.dumps({"mysql": asdict(cfg)}), encoding="utf-8")
    ready = root / "ready.json"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, NEWS_BOT_CONFIG=str(conf), NEWS_WORKBENCH_KEY=secrets.token_hex(),
               NEWS_WORKBENCH_RUNTIME=str(root / "workbench"), NEWS_WORKBENCH_PORT="0",
               NEWS_WORKBENCH_READY_FILE=str(ready), NEWS_WORKBENCH_INSTANCE=secrets.token_hex(),
               NEWS_WORKBENCH_DATA_PORT=str(port), NEWS_BOT_HOME=str(ROOT), NO_PROXY="127.0.0.1,localhost")
    profile = root / "chrome"
    with ExitStack() as stack:
        def start(*cmd):
            process = stack.enter_context(subprocess.Popen(cmd, env=env, cwd=ROOT, stdin=subprocess.PIPE,
                                                         stderr=subprocess.DEVNULL))
            stack.callback(lambda: process.terminate() if process.poll() is None else None)
        start(sys.executable, "-B", "-m", "uvicorn", "workbench.backend.service:app", "--port", str(port),
              "--host", "127.0.0.1", "--no-access-log")
        start("node", "workbench/server.ts")
        for _ in range(120):
            if ready.exists():
                addr = "http://127.0.0.1:" + str(json.loads(ready.read_text())["port"])
                try:
                    with urllib.request.urlopen(addr + "/api/health", timeout=2) as response:
                        if json.load(response)["ok"]:
                            break
                except OSError:
                    pass
            time.sleep(.15)
        else:
            raise RuntimeError("Fixture gateway not ready")
        start(str(chrome), "--headless=new", "--no-first-run", "--disable-background-networking",
              "--remote-debugging-port=0", f"--user-data-dir={profile}", addr + "/#research")
        for _ in range(120):
            if (profile / "DevToolsActivePort").exists():
                break
            time.sleep(.1)
        debug = (profile / "DevToolsActivePort").read_text().splitlines()[0]
        subprocess.run(["node", "tools/research_smoke.mjs", debug, addr, str(root)], cwd=ROOT, check=True, timeout=40)
        time.sleep(1)
        package = json.loads(next(root.glob("news-research-*.json")).read_text(encoding="utf-8"))
        assert package["format"] == "news-research-v1"
        assert package["items"][0]["article"]["title"] == "Fixture"
        markdown = next(root.glob("news-research-*.md")).read_text(encoding="utf-8")
        assert "Fixture" in markdown and "https://example.org/fixture" in markdown
        print("Research JSON and Markdown downloads verified")
