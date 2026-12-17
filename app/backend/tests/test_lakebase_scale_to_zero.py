"""Lakebase reads survive an endpoint that suspended and closed its sessions."""
from contextlib import contextmanager

import psycopg
import pytest

import backend.db as db


class _Cursor:
    def __init__(self, rows):
        self.description = [("n",)]
        self._rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        pass

    def fetchall(self):
        return self._rows


class _DeadCursor(_Cursor):
    def execute(self, sql, params=None):
        raise psycopg.OperationalError("terminating connection due to administrator command")


class _Conn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def _pool_of(*cursors):
    queue = list(cursors)

    @contextmanager
    def _get():
        yield _Conn(queue.pop(0))

    return _get, queue


def test_read_retries_once_after_a_dead_connection(monkeypatch):
    get, queue = _pool_of(_DeadCursor([]), _Cursor([(1,)]))
    monkeypatch.setattr(db, "get_pg_conn", get)
    assert db.lakebase_query("SELECT 1 AS n") == [{"n": 1}]
    assert queue == []


def test_read_raises_when_the_retry_also_fails(monkeypatch):
    get, _ = _pool_of(_DeadCursor([]), _DeadCursor([]))
    monkeypatch.setattr(db, "get_pg_conn", get)
    with pytest.raises(psycopg.OperationalError):
        db.lakebase_query("SELECT 1 AS n")


def test_other_errors_are_not_retried(monkeypatch):
    calls = []

    @contextmanager
    def _get():
        calls.append(1)
        raise RuntimeError("Lakebase not available")
        yield  # pragma: no cover

    monkeypatch.setattr(db, "get_pg_conn", _get)
    with pytest.raises(RuntimeError):
        db.lakebase_query("SELECT 1")
    assert calls == [1]


def test_pool_checks_connections_and_closes_idle_ones(monkeypatch):
    captured = {}

    class _Pool:
        @staticmethod
        def check_connection(conn):
            pass

        def __init__(self, **kwargs):
            captured.update(kwargs)

        def open(self, wait=False):
            pass

    monkeypatch.setattr(db.psycopg_pool, "ConnectionPool", _Pool)
    monkeypatch.setattr(db, "_lakebase_pool", None)
    monkeypatch.setenv("PGHOST", "example.database.cloud.databricks.com")
    monkeypatch.setenv("PGDATABASE", "databricks_postgres")
    monkeypatch.setenv("PGUSER", "sp")
    monkeypatch.setenv("ENDPOINT_NAME", "projects/p/branches/b/endpoints/primary")
    assert db._get_lakebase_pool() is not None
    assert captured["check"] is _Pool.check_connection
    assert captured["max_idle"] == 240
