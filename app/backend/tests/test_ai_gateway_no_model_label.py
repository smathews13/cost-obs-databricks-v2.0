"""Gateway calls with no model (stored as "__na__" or NULL) are labelled plainly, not counted as a model, and listed
after the real models instead of topping the Models table."""
from backend.routers import ai_gateway as gw


def _row(model, n):
    return {"usage_date": "2026-11-11", "route_name": "system.ai.web_search", "model_name": model, "client_user": "u",
            "request_count": n, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "avg_latency_ms": 10.0,
            "error_count": 0, "success_count": n}


def test_no_model_calls_are_labelled_and_ranked_last():
    agg = gw._aggregate_gateway_rows([_row("__na__", 100), _row(None, 5), _row("gpt-oss-120b", 10)])
    assert [m["model_name"] for m in agg["by_model"]] == ["gpt-oss-120b", gw.NO_MODEL_LABEL]
    assert agg["by_model"][1]["request_count"] == 105
    assert agg["summary"]["model_count"] == 1
