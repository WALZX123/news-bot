"""SQLite reservations shared by the scheduler, CLI and manual workbench tasks."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

ZONE = timezone(timedelta(hours=8))


def today():
    return datetime.now(ZONE).date().isoformat()


@contextmanager
def ledger(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS usage (
            id INTEGER PRIMARY KEY, day TEXT NOT NULL, operation TEXT NOT NULL, model TEXT NOT NULL,
            reserved INTEGER NOT NULL, actual INTEGER, outcome TEXT NOT NULL DEFAULT 'pending')""")
        db.execute("CREATE INDEX IF NOT EXISTS usage_day ON usage(day)")
        yield db


class CalendarLimit(ValueError):
    pass


def reserve(config, operation, amount):
    if not config._usage_path:
        if config.daily_token_budget or config.monthly_token_budget:
            raise ValueError("Budget requires a persistent configuration")
        return None
    with ledger(config._usage_path) as db:
        db.execute("BEGIN IMMEDIATE")
        day = today()
        for period, limit, code in ((day, config.daily_token_budget, "budget_daily"),
                                    (day[:7] + "-01", config.monthly_token_budget, "budget_monthly")):
            if limit:
                used, = db.execute("SELECT COALESCE(SUM(COALESCE(actual,reserved)),0) FROM usage WHERE day BETWEEN ? AND ?",
                                   (period, day)).fetchone()
                if used + amount > limit:
                    raise CalendarLimit(code)
        return db.execute("INSERT INTO usage(day,operation,model,reserved) VALUES(?,?,?,?)",
                          (day, operation, config.model, amount)).lastrowid


def finish(config, ticket, record):
    if ticket is None:
        return
    actual = None
    if "input_tokens" in record and "output_tokens" in record:
        actual = record["input_tokens"] + record["output_tokens"]
    with ledger(config._usage_path) as db:
        db.execute("UPDATE usage SET actual=?, outcome=? WHERE id=?",
                   (actual, record.get("error_code", "received"), ticket))


def totals(config):
    day = today()
    with ledger(config._usage_path) as db:
        rows = db.execute("""SELECT day,operation,COUNT(*), SUM(COALESCE(actual,0)),
            SUM(CASE WHEN actual IS NULL THEN reserved ELSE 0 END)
            FROM usage WHERE day BETWEEN ? AND ? GROUP BY day,operation ORDER BY day DESC,operation""",
                          (day[:7] + "-01", day)).fetchall()
    return {"today": day, "daily": config.daily_token_budget, "monthly": config.monthly_token_budget,
            "rows": [dict(zip(("day","operation","calls","actual","reserved"), row)) for row in rows]}
