"""Regression examples for static import boundaries."""
import ast
from pathlib import Path
import unittest

from tools.check_project import dependency_errors


class ArchitectureTests(unittest.TestCase):
    def test_reverse_imports_report_the_source_line(self):
        for path, statement in [
            ("src/job_store.py", "from .delivery_store import DeliveryStore"),
            ("src/delivery_store.py", "from .storage import Storage"),
            ("src/news_store.py", "from .storage import Storage"),
            ("src/report_store.py", "from src.news_store import NewsStore"),
            ("src/storage_values.py", "from . import report_store"),
            ("src/pipeline.py", "import workbench.backend as ui"),
            ("src/core.py", "from web import app"),
            ("workbench/backend/feature.py", "from . import service as api"),
            ("workbench/backend/feature.py", "from .service import app"),
            ("workbench/backend/feature.py", "from workbench.backend import service"),
            ("workbench/backend/feature.py", "import workbench.backend.service"),
            ("workbench/backend/research_store.py", "from fastapi import HTTPException"),
        ]:
            with self.subTest(statement=statement):
                errors = list(dependency_errors(Path(path), ast.parse("\n" + statement)))
                self.assertEqual(len(errors), 1)
                self.assertIn(path + ":2", errors[0])

    def test_composition_and_forward_imports(self):
        for path, statement in [
            ("workbench/backend/service.py", "from . import research"),
            ("workbench/backend/research.py", "from .research_store import TopicStore"),
            ("workbench/backend/research.py", "from src.related import event_groups"),
            ("tests/test_operations.py", "from workbench.backend import service"),
        ]:
            self.assertFalse(list(dependency_errors(Path(path), ast.parse(statement))))
