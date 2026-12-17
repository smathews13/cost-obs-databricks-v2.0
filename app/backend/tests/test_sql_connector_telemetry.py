"""Every SQL connector connection turns off the connector's own usage reporting.

Its /telemetry-ext reports are rate-limited (429) under the app's refresh bursts
and only add error logs, so each connect call passes enable_telemetry=False.
"""
import ast
from pathlib import Path

BACKEND = Path(__file__).parents[1]


def _connect_calls():
    for path in BACKEND.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "connect"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"sql", "dbsql"}
            ):
                yield path.relative_to(BACKEND), node


def test_every_connect_call_disables_connector_telemetry():
    calls = list(_connect_calls())
    assert calls, "expected SQL connector calls in the backend"
    missing = [
        f"{path}:{node.lineno}"
        for path, node in calls
        if not any(
            kw.arg == "enable_telemetry" and isinstance(kw.value, ast.Constant) and kw.value.value is False
            for kw in node.keywords
        )
    ]
    assert not missing, f"sql.connect without enable_telemetry=False: {missing}"
