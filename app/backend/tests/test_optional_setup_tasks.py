import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import shared_setup_lib as setup_lib  # noqa: E402


class _Connection:
    pass


@contextmanager
def _connection():
    yield _Connection()


def test_disabled_optional_tasks_write_verified_markers(monkeypatch):
    marked = []
    monkeypatch.setattr(setup_lib, "pg_conn", _connection)
    monkeypatch.setattr(
        setup_lib,
        "_mark_step_done",
        lambda _conn, step, metadata=None: marked.append((step, metadata)),
    )
    monkeypatch.setenv("ENABLE_GENIE", "false")
    monkeypatch.setenv("ENABLE_USAGE_POLICY", "false")

    setup_lib.seed_genie()
    setup_lib.setup_usage_policy()

    assert marked == [
        (
            "seed_genie",
            {"enabled": False, "verified": True, "reason": "disabled_by_bundle"},
        ),
        (
            "usage_policy",
            {"enabled": False, "verified": True, "reason": "disabled_by_bundle"},
        ),
    ]


def test_genie_verification_requires_every_trusted_asset():
    client = SimpleNamespace(
        api_client=SimpleNamespace(
            do=lambda *_args, **_kwargs: {
                "serialized_space": "system.billing.usage"
            }
        )
    )
    with pytest.raises(RuntimeError, match="missing trusted assets"):
        setup_lib._verify_genie_curation(
            client,
            "space",
            ["system.billing.usage", "system.billing.list_prices"],
        )


def test_genie_api_seed_requires_all_sections():
    calls = []

    def do(*_args, **kwargs):
        calls.append(kwargs.get("path"))
        if len(calls) == 2:
            raise RuntimeError("unsupported")
        return {}

    client = SimpleNamespace(api_client=SimpleNamespace(do=do))
    ok = setup_lib._try_api_seed_genie(
        client,
        "space",
        ["system.billing.usage"],
        "instructions",
        [],
        ["sample"],
    )
    assert ok is False
    assert len(calls) == 4
