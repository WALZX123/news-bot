"""Record bounded, credential-free outcomes for a local pipeline run."""
from contextlib import contextmanager
from time import monotonic

from mysql.connector import Error as MySQLError

from . import analyzer


def failure_code(error):
    if isinstance(error, analyzer.ModelBudgetError):
        return error.code if error.code.startswith("budget_") else "model_budget"
    if isinstance(error, analyzer.ModelRequestError):
        return "model_" + error.code
    if isinstance(error, analyzer.ModelResponseError):
        return error.code
    if isinstance(error, MySQLError):
        return "database_error"
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, OSError):
        return "system_error"
    return "internal_error"


def record_collection(step, batch, total):
    from .fetcher import COOLDOWNS

    details = getattr(batch, "failed_sources", [])
    waiting = sum(row["code"] in COOLDOWNS for row in details)
    errors = max(0, getattr(batch, "failures", 0) - waiting)
    if details:
        step["failed_sources"] = details
    if waiting:
        step["cooldown"] = waiting
    if errors:
        step.update(status="failed" if errors + waiting == total else "partial", code="rss_failed")
    elif waiting == total and waiting:
        step.update(status="skipped", code="rss_cooldown")
    return errors


def describe_issues(result):
    labels = {"collection": "采集", "ingestion": "入库", "selection": "选稿",
              "analysis": "分析", "delivery": "投递", "reports": "报告", "summaries": "摘要"}
    problems = [labels[s["stage"]] for s in result["stages"]
                if s["stage"] in labels and s["status"] in ("partial", "failed")]
    if len(problems) > 1:
        result["message"] += " 异常环节：" + "、".join(problems) + "。"


class RunTrace:
    def __init__(self):
        self.steps = []

    @contextmanager
    def stage(self, name):
        started = monotonic()
        step = {"stage": name, "status": "succeeded"}
        self.steps.append(step)
        try:
            yield step
        except Exception as error:
            step.update(status="failed", code=failure_code(error))
            raise
        finally:
            step["duration_ms"] = round((monotonic() - started) * 1000)
