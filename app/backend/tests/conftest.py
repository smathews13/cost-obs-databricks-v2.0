"""Simulate the Apps proxy only inside the local test process."""
import os

import pytest


@pytest.fixture(autouse=True)
def simulate_apps_proxy(monkeypatch):
    from backend import route_policy

    original = route_policy.identity_is_trusted
    monkeypatch.setenv("COST_OBS_TEST_PROXY", "1")
    monkeypatch.setattr(
        route_policy,
        "identity_is_trusted",
        lambda: original() or os.getenv("COST_OBS_TEST_PROXY") == "1",
    )
