"""P0-02: DBUs, Databricks spend and cloud currency stay separate concepts."""
import re
from pathlib import Path

from backend import cloud_pricing, metric_contract
from backend.routers import ai_gateway

BACKEND = Path(__file__).parents[1]


def _sources():
    for source in BACKEND.rglob("*.py"):
        if "/tests/" in str(source):
            continue
        yield source, source.read_text()


def test_no_backend_code_prices_dbus_with_vm_rates_or_fixed_dollar_factors():
    patterns = [
        r"hourly_cost",
        r"DEFAULT_HOURLY_COST",
        r"INSTANCE_PRICING",
        r"_EXTERNAL_MODEL_PRICING",
        r"COALESCE\([^)]*,\s*0\.\d+\)\s+AS\s+\w*hourly",
    ]
    offenders = [
        f"{src.relative_to(BACKEND)}: {p}"
        for src, text in _sources()
        for p in patterns
        if re.search(p, text)
    ]
    assert offenders == []
    assert not any(name.isupper() and "PRICING" in name for name in vars(cloud_pricing))


def test_cloud_cost_is_null_with_a_reason_and_metrics_carry_basis():
    metrics = metric_contract.spend_metrics("2026-12-10")
    cloud = metrics["cloud_infrastructure_cost"]
    assert cloud["value"] is None and cloud["available"] is False and "DBUs are not VM hours" in cloud["reason"]
    spend = metrics["databricks_list_spend"]
    assert spend["currency_code"] == "USD" and spend["as_of"] == "2026-12-10"
    assert "in effect at usage time" in spend["price_basis"] and "list_prices" in spend["source"]
    assert metrics["dbus"]["unit"] == "DBU"
    payload = metric_contract.with_spend_metrics({}, "2026-12-10")
    assert payload["cloud_infrastructure_cost"] is None and payload["cloud_infrastructure_cost_reason"]


def test_every_infra_payload_and_the_summary_carry_the_metric_contract():
    billing = (BACKEND / "routers" / "billing.py").read_text()
    assert billing.count('"disclaimer":') == billing.count('"metrics": spend_metrics(params["end_date"])')
    assert billing.count('"cloud_infrastructure_cost": None') >= 4
    assert '"metrics": spend_metrics(str(row.get("last_date"))' in billing


def test_gateway_token_counts_are_never_priced():
    rows = ai_gateway._enrich_model_costs([{"model_name": "gpt-4o", "input_tokens": 10_000, "output_tokens": 5_000}])
    assert rows[0]["estimated_cost_usd"] is None
    assert rows[0]["cost_source"] == "unavailable" and rows[0]["cost_unavailable_reason"]
