from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from backend.routers import conversational


def _request():
    return SimpleNamespace(headers={
        "x-forwarded-access-token": "user-token",
        "x-forwarded-email": "user@example.com",
    })


def test_start_conversation_uses_genie_sdk(monkeypatch):
    monkeypatch.setenv("GENIE_SPACE_ID", "space-1")
    msg = SimpleNamespace(
        conversation_id="c1",
        message_id="m1",
        id="m1",
        content="hello",
        status="COMPLETED",
        attachments=[],
        error=None,
    )
    w = MagicMock()
    w.genie.start_conversation_and_wait.return_value = msg
    w.genie.get_message_query_result.side_effect = Exception("no rows")
    with (
        patch("backend.routers.conversational._delegated_client", return_value=w),
        patch("backend.routers.conversational.get_configured_workspace_ids", return_value=[]),
    ):
        result = conversational.start_conversation(
            conversational.MessageRequest(message="what is spend"),
            _request(),
        )
    w.genie.start_conversation_and_wait.assert_called_once()
    assert result["conversation_id"] == "c1"
    assert result["response"]["text"] == "hello"


def test_status_uses_get_space(monkeypatch):
    monkeypatch.setenv("GENIE_SPACE_ID", "space-1")
    space = SimpleNamespace(title="Cost Obs")
    w = MagicMock()
    w.genie.get_space.return_value = space
    with (
        patch("backend.routers.conversational._delegated_client", return_value=w),
        patch("backend.routers.conversational.get_configured_workspace_ids", return_value=[]),
    ):
        result = conversational.get_status(_request())
    w.genie.get_space.assert_called_once_with("space-1")
    assert result == {
        "configured": True,
        "space_id": "space-1",
        "title": "Cost Obs",
        "delegated": True,
        "scope": {
            "kind": "ask_genie",
            "principal": "signed_in_user",
            "identity": "user@example.com",
            "coverage": "signed_in_user_permissions",
            "summary": "Answers run as user@example.com and only use data that account can access.",
        },
    }


def test_missing_delegation_disables_ask_genie(monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://dbc.example.com")
    request = SimpleNamespace(headers={"x-forwarded-email": "user@example.com"})
    with pytest.raises(HTTPException) as exc:
        conversational._delegated_client(request)
    assert exc.value.status_code == 503
    assert "delegation could not be proven" in str(exc.value.detail)


def test_delegated_identity_must_match_forwarded_user(monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://dbc.example.com")
    client = MagicMock()
    client.current_user.me.return_value = SimpleNamespace(user_name="other@example.com")
    with patch("backend.routers.conversational.WorkspaceClient", return_value=client):
        with pytest.raises(HTTPException) as exc:
            conversational._delegated_client(_request())
    assert exc.value.status_code == 401


def test_scoped_chat_is_blocked_before_genie_can_run_sql(monkeypatch):
    monkeypatch.setenv("GENIE_SPACE_ID", "space-1")
    client = MagicMock()
    with (
        patch.object(conversational, "get_configured_workspace_ids", return_value=["111", "222"]),
        patch.object(conversational, "_delegated_client", return_value=client) as delegated,
    ):
        status = conversational.get_status(_request())
        assert status["configured"] is False
        assert "workspace scope" in status["reason"]
        with pytest.raises(HTTPException) as start:
            conversational.start_conversation(conversational.MessageRequest(message="Show spend"), _request())
        with pytest.raises(HTTPException) as reply:
            conversational.reply_to_conversation(
                conversational.ReplyRequest(conversation_id="c1", message="Show spend"), _request()
            )
        assert start.value.status_code == reply.value.status_code == 403
        delegated.assert_not_called()
        assert not client.genie.mock_calls
