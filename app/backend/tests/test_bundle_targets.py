"""Contracts for the customer-facing fresh and upgrade DAB targets."""

from pathlib import Path

import yaml

BUNDLE = Path(__file__).resolve().parents[3] / "bundle"
FRESH = yaml.safe_load((BUNDLE / "targets" / "fresh.yml").read_text())["targets"]["fresh"]
UPGRADE = yaml.safe_load((BUNDLE / "targets" / "upgrade.yml").read_text())["targets"]["upgrade"]


def test_fresh_pins_clean_install_and_requires_customer_gold_names():
    vars_ = FRESH["variables"]
    assert vars_["deployment_mode"] == "fresh"
    assert vars_["app_name"] == "cost-observability"
    assert vars_["catalog"] == ""
    assert vars_["schema"] == ""
    assert vars_["warehouse_id"] == ""
    assert vars_["lakebase_project_name"] == "cost-obs-db"
    workspace = FRESH.get("workspace") or {}
    assert "host" not in workspace
    assert "${workspace.current_user.userName}" in workspace.get("root_path", "")


def test_upgrade_reuses_v1_gold_and_creates_new_lakebase():
    vars_ = UPGRADE["variables"]
    assert vars_["deployment_mode"] == "migrate"
    assert vars_["app_name"] == "cost-observability-v2"
    assert vars_["catalog"] == ""
    assert vars_["schema"] == ""
    assert vars_["warehouse_id"] == ""
    assert vars_["lakebase_project_name"] == "cost-obs-db-v2"
    assert vars_["lakebase_project_name"] != FRESH["variables"]["lakebase_project_name"]
    workspace = UPGRADE.get("workspace") or {}
    assert "host" not in workspace
    assert "${workspace.current_user.userName}" in workspace.get("root_path", "")


def test_customer_targets_do_not_put_variables_in_workspace_host():
    raw_fresh = (BUNDLE / "targets" / "fresh.yml").read_text()
    raw_upgrade = (BUNDLE / "targets" / "upgrade.yml").read_text()
    assert "${var.workspace_host}" not in raw_fresh
    assert "${var.workspace_host}" not in raw_upgrade


def test_bundle_uploads_the_sql_required_by_first_boot():
    bundle = yaml.safe_load((BUNDLE / "databricks.yml").read_text())
    migration = BUNDLE.parent / "migrations" / "lakebase" / "001_initial_schema.sql"
    assert migration.is_file()
    assert any(
        migration.is_relative_to((BUNDLE / path).resolve())
        for path in bundle["sync"]["paths"]
    )


def test_customer_targets_wire_unity_gateway_and_explicit_optional_setup():
    bundle = yaml.safe_load((BUNDLE / "databricks.yml").read_text())
    # `bundle run` rejects env values with neither a non-empty value nor valueFrom.
    assert bundle["variables"]["ai_gateway_usage_table"]["default"] == "disabled"
    app_resources = yaml.safe_load((BUNDLE / "resources" / "app.yml").read_text())
    assert app_resources["resources"]["apps"]["cost_obs_app"]["user_api_scopes"] == [
        "genie"
    ]
    for target in (FRESH, UPGRADE):
        variables = target["variables"]
        assert variables["enable_genie"] is False
        assert variables["enable_usage_policy"] is False
        assert "ai_gateway_usage_table" not in variables
        app_env = target["resources"]["apps"]["cost_obs_app"]["config"]["env"]
        assert {
            "name": "AI_GATEWAY_USAGE_TABLE",
            "value": "${var.ai_gateway_usage_table}",
        } in app_env

    jobs = yaml.safe_load((BUNDLE / "resources" / "jobs.yml").read_text())
    tasks = jobs["resources"]["jobs"]["cost_obs_setup"]["tasks"]
    gold = next(task for task in tasks if task["task_key"] == "build_gold")
    assert (
        gold["notebook_task"]["base_parameters"]["AI_GATEWAY_USAGE_TABLE"]
        == "${var.ai_gateway_usage_table}"
    )
    seed = next(task for task in tasks if task["task_key"] == "seed_genie")
    usage = next(task for task in tasks if task["task_key"] == "setup_usage_policy")
    verify = next(task for task in tasks if task["task_key"] == "verify")
    assert seed["notebook_task"]["base_parameters"]["ENABLE_GENIE"] == "${var.enable_genie}"
    assert (
        usage["notebook_task"]["base_parameters"]["ENABLE_USAGE_POLICY"]
        == "${var.enable_usage_policy}"
    )
    assert verify["notebook_task"]["base_parameters"]["ENABLE_GENIE"] == "${var.enable_genie}"
    assert (
        verify["notebook_task"]["base_parameters"]["ENABLE_USAGE_POLICY"]
        == "${var.enable_usage_policy}"
    )



def test_every_customer_and_demo_target_marks_the_bundle_deployment_path():
    import re

    root = Path(__file__).resolve().parents[3] / "bundle"
    sources = [root / "resources" / "app.yml"] + [
        root / "targets" / name for name in ("fresh.yml", "upgrade.yml", "cmegdemos.yml")
    ]
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert re.search(r"name: COST_OBS_DEPLOYMENT_PATH\s+value: bundle", text), source
        assert "name: COST_OBS_BUNDLE_TARGET" in text, source
    jobs = (root / "resources" / "jobs.yml").read_text(encoding="utf-8")
    verify = jobs[jobs.index("task_key: verify"):]
    assert "BUNDLE_TARGET: ${bundle.target}" in verify
    assert "BUNDLE_COMMIT: ${bundle.git.commit}" in verify
