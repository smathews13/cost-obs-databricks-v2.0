"""Genie setup: serialized-space curation and the viewer CAN_RUN grant."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import shared_setup_lib as setup  # noqa: E402
from genie_curation import (  # noqa: E402
    BENCHMARK_QUESTIONS,
    EXAMPLE_QUERIES,
    INSTRUCTIONS,
    TRUSTED_ASSETS,
)


class _Api:
    def __init__(self, acl_after_patch=None, fail_on=None):
        self.calls = []
        self.acl_after_patch = acl_after_patch or []
        self.fail_on = fail_on

    def do(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.fail_on and self.fail_on == (method, path.split("/")[3]):
            raise RuntimeError("404 Not Found")
        if method == "GET" and "/permissions/" in path:
            return {"access_control_list": self.acl_after_patch}
        if method == "GET":
            return {"title": "cost-obs", "warehouse_id": "wh1", "etag": "e1"}
        return {}


def _workspace(api):
    return SimpleNamespace(api_client=api)


def test_serialized_space_carries_the_whole_curation():
    api = _Api()
    assert setup._seed_genie_serialized(
        _workspace(api), "s1", TRUSTED_ASSETS, INSTRUCTIONS, EXAMPLE_QUERIES, BENCHMARK_QUESTIONS
    )
    method, path, body = api.calls[-1]
    assert (method, path) == ("PATCH", "/api/2.0/genie/spaces/s1")
    assert body["etag"] == "e1" and body["warehouse_id"] == "wh1"
    space = json.loads(body["serialized_space"])
    assert space["version"] == 2
    assert [t["identifier"] for t in space["data_sources"]["tables"]] == sorted(TRUSTED_ASSETS)
    assert space["instructions"]["text_instructions"][0]["content"] == [INSTRUCTIONS]
    examples = space["instructions"]["example_question_sqls"]
    assert len(examples) == len(EXAMPLE_QUERIES)
    assert len(space["config"]["sample_questions"]) == len(BENCHMARK_QUESTIONS)
    ids = [q["id"] for q in space["config"]["sample_questions"]] + [e["id"] for e in examples]
    assert all(len(i) == 32 and int(i, 16) >= 0 for i in ids)
    assert ids[: len(BENCHMARK_QUESTIONS)] == sorted(ids[: len(BENCHMARK_QUESTIONS)])


def test_serialized_space_failure_lets_the_legacy_path_run():
    api = _Api(fail_on=("PATCH", "genie"))
    assert not setup._seed_genie_serialized(
        _workspace(api), "s1", TRUSTED_ASSETS, INSTRUCTIONS, EXAMPLE_QUERIES, BENCHMARK_QUESTIONS
    )


def _granted(group):
    return [{"group_name": group, "all_permissions": [{"permission_level": "CAN_RUN"}]}]


def test_viewer_grant_defaults_to_workspace_users(monkeypatch):
    monkeypatch.delenv("GENIE_VIEWER_GROUP", raising=False)
    api = _Api(acl_after_patch=_granted("users"))
    setup._grant_genie_viewers(_workspace(api), "s1")
    assert api.calls[0] == (
        "PATCH",
        "/api/2.0/permissions/genie/s1",
        {"access_control_list": [{"group_name": "users", "permission_level": "CAN_RUN"}]},
    )


def test_viewer_grant_uses_the_configured_group(monkeypatch):
    monkeypatch.setenv("GENIE_VIEWER_GROUP", "finops")
    api = _Api(acl_after_patch=_granted("finops"))
    setup._grant_genie_viewers(_workspace(api), "s1")
    assert api.calls[0][2]["access_control_list"][0]["group_name"] == "finops"


def test_viewer_grant_fails_setup_when_it_does_not_apply(monkeypatch):
    monkeypatch.setenv("GENIE_VIEWER_GROUP", "users")
    api = _Api(acl_after_patch=[{"group_name": "admins", "all_permissions": [{"permission_level": "CAN_MANAGE"}]}])
    with pytest.raises(RuntimeError, match="did not apply"):
        setup._grant_genie_viewers(_workspace(api), "s1")


def test_viewer_grant_none_skips(monkeypatch):
    monkeypatch.setenv("GENIE_VIEWER_GROUP", "none")
    api = _Api()
    setup._grant_genie_viewers(_workspace(api), "s1")
    assert api.calls == []
