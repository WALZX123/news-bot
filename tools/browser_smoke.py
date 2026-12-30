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
    conf.write_text(json.dumps({"mysql": asdict(cfg), "rss_sources":[{"name":"wire","url":"https://example.org/feed","local_body":True}]}), encoding="utf-8")
    from tools.backfill_content import import_feed
    from src.config import load_config
    from src.storage import Storage
    settings = load_config(str(conf))
    store = Storage(cfg)
    archive = root / "fixture.xml"
    archive.write_text('<rss version="2.0"><channel><item><title>Fixture</title>'
                       '<link>https://example.org/fixture</link><description>'
                       + "<![CDATA[<p>" + "Historical paragraph " * 60 + "</p><p>Second evidence</p>]]>" + '</description></item></channel></rss>',
                       encoding="utf-8")
    assert import_feed(settings, store, "wire", archive) == 1
    assert import_feed(settings, store, "wire", archive) == 0
    runtime = root / "runtime"
    runtime.mkdir(exist_ok=True)
    stage = dict(stage="summaries", status="partial", duration_ms=3,
                 failures=[dict(id=42, code="budget_daily"), dict(id=43, code="summary_quote")])
    run = dict(mode="full", status="partial", started_at="2026-01-01T00:00:00Z", stages=[stage])
    (runtime / "automation.json").write_text(json.dumps({"state":"running","mode":"full",
        "pending_started_at":"2026-01-02T00:00:00Z","recent_runs":[dict(run, started_at="bad"), dict(run, stages=[None]), run]}), encoding="utf-8")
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
        import sqlite3
        from contextlib import closing
        with urllib.request.urlopen(addr + "/api/workspace", timeout=2) as response:
            workspace = json.load(response)["id"]
        with closing(sqlite3.connect(root / "workbench" / "drafts.sqlite3")) as db, db:
            for i in range(21):
                data = dict(title=f"Archive-{i}", stage="调查中", notes="", keyword="", items=[])
                db.execute("INSERT INTO research(workspace,revision,updated,payload) VALUES(?,1,?,?)",
                           (workspace, "2020-01-01T00:00:00+00:00", json.dumps(data) if i else "broken"))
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
        import csv
        from xml.etree import ElementTree
        from zipfile import ZipFile
        with ZipFile(next(root.glob("research-*.docx"))) as doc:
            assert doc.testzip() is None
            text = "".join(ElementTree.fromstring(doc.read("word/document.xml")).itertext())
            assert "Fixture" in text and "报道时间线" in text
        with next(root.glob("research-*.csv")).open(encoding="utf-8-sig", newline="") as data:
            record, = csv.DictReader(data)
            assert record["标题"] == "Fixture" and record["版本"] == "1"
        print("Research JSON, Markdown, DOCX and CSV downloads verified")
