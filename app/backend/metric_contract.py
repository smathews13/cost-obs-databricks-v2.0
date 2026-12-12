"""Four money and usage concepts, labeled the same way everywhere (P0-02).

1. DBUs: billed usage quantity from system.billing.usage. Not VM hours.
2. Databricks list spend: DBUs times the USD list price in effect when the
   usage happened (system.billing.list_prices).
3. Account spend: DBUs times the negotiated account price in effect when the
   usage happened (system.billing.account_prices), when available.
4. Cloud infrastructure cost: VM, storage and network cost from a connected
   cloud billing export only. Never derived from DBUs; null with a reason
   when no export is connected.
"""
from __future__ import annotations

from typing import Any

NO_CLOUD_BILLING_REASON = (
    "No cloud billing export is connected. DBUs are not VM hours, so cloud "
    "infrastructure cost is not estimated from them."
)


def spend_metrics(as_of: str | None) -> dict[str, Any]:
    """Metadata for the figures in a Databricks spend payload."""
    return {
        "dbus": {
            "label": "DBUs",
            "unit": "DBU",
            "source": "system.billing.usage",
            "basis": "billed usage quantity",
            "as_of": as_of,
        },
        "databricks_list_spend": {
            "label": "Databricks list spend",
            "currency_code": "USD",
            "source": "system.billing.usage x system.billing.list_prices",
            "price_basis": "list price in effect at usage time",
            "as_of": as_of,
        },
        "cloud_infrastructure_cost": {
            "label": "Cloud infrastructure cost",
            "value": None,
            "currency_code": None,
            "available": False,
            "reason": NO_CLOUD_BILLING_REASON,
            "source": "connected cloud billing export only",
        },
    }


def with_spend_metrics(payload: dict[str, Any], as_of: str | None) -> dict[str, Any]:
    payload["metrics"] = spend_metrics(as_of)
    payload["cloud_infrastructure_cost"] = None
    payload["cloud_infrastructure_cost_reason"] = NO_CLOUD_BILLING_REASON
    return payload
