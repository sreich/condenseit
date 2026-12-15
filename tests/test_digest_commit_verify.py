"""Local patch 0011: a saved digest must be committed and verifiable."""

import sqlite3

import pytest

from condenseit.store.database import ContentStore


@pytest.fixture
def store(tmp_path):
    return ContentStore(db_path=tmp_path / "t.db")


def _visible(store, digest_id):
    conn = sqlite3.connect(str(store.db_path))
    try:
        return conn.execute(
            "SELECT count(*) FROM digests WHERE id = ?", [digest_id]
        ).fetchone()[0]
    finally:
        conn.close()


def test_save_digest_is_visible_to_second_connection(store):
    digest_id = store.save_digest("md", "html", "{}")
    assert _visible(store, digest_id) == 1


def test_save_digest_commits_a_transaction_left_open(store):
    # A stray write opens an implicit transaction that nothing commits.
    store.db.execute("CREATE TABLE _stray (a)")
    store.db.conn.execute("INSERT INTO _stray VALUES (1)")
    assert store.db.conn.in_transaction
    digest_id = store.save_digest("md", "html", "{}")
    assert not store.db.conn.in_transaction
    assert _visible(store, digest_id) == 1


def test_update_digest_stats_is_committed(store):
    digest_id = store.save_digest("md", "html", "{}")
    store.update_digest_stats(digest_id, '{"a": 1}')
    conn = sqlite3.connect(str(store.db_path))
    try:
        got = conn.execute(
            "SELECT stats_json FROM digests WHERE id = ?", [digest_id]
        ).fetchone()[0]
    finally:
        conn.close()
    assert got == '{"a": 1}'


def test_verify_raises_and_logs_when_row_missing(store, caplog):
    with pytest.raises(RuntimeError, match="not committed"):
        store.verify_digest_saved(999)
    assert "NOT visible" in caplog.text
