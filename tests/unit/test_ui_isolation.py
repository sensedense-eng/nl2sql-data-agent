"""Stage 4 U5: the Streamlit front end only talks to the API (static import check)."""
import ast
from pathlib import Path

import data_agent.ui as ui_pkg

FORBIDDEN = ("psycopg", "psycopg_pool", "data_agent.db", "data_agent.agent", "data_agent.sql",
             "data_agent.service", "data_agent.trace", "data_agent.llm")


def test_ui_imports_no_database_or_pipeline_code():
    for f in Path(ui_pkg.__file__).parent.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for n in names:
                assert not any(n == m or n.startswith(m + ".") for m in FORBIDDEN), f"{f.name} imports {n}"
