"""State that survives a Space restart, without paying for storage.

The Space disk is ephemeral, so these tests pin the rules that make the mirror
safe: consistent SQLite snapshots, no clobbering of newer local state, size
caps, and a sync that reports failure instead of raising into a request.
"""

import json
import os
import sqlite3

import pytest

from genesis_protocol.persistence import hf_data_sync
from genesis_protocol.persistence.hf_data_sync import DataSync, from_env
from web.app import app


class FakeTransport:
    """Stands in for huggingface.co and records what would be sent."""

    def __init__(self, remote=None, fail_commit=False, fail_list=False):
        self.remote = dict(remote or {})
        self.commits = []
        self.deleted = []
        self.fail_commit = fail_commit
        self.fail_list = fail_list

    def delete(self, paths, summary):
        self.deleted.append(list(paths))
        for path in paths:
            self.remote.pop(path, None)
        return {"commitOid": "fake-delete"}

    def commit(self, files, summary):
        if self.fail_commit:
            raise RuntimeError("network down")
        self.commits.append({"files": dict(files), "summary": summary})
        self.remote.update(files)
        return {"commitOid": "fake"}

    def list_files(self):
        if self.fail_list:
            raise RuntimeError("tree unreadable")
        return list(self.remote)

    def download(self, path):
        return self.remote[path]


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(tmp_path / "genesis.db")
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO users (name) VALUES ('aakash')")
    conn.commit()
    conn.close()
    (tmp_path / "data" / "gluten_tasks.json").write_text(json.dumps({"t1": "done"}))
    (tmp_path / "data" / "gluten_audit.jsonl").write_text('{"event": "boot"}\n')
    return tmp_path


def test_disabled_without_token_or_repo():
    sync = DataSync(None, repo="")
    assert sync.enabled() is False
    assert sync.push()["ok"] is False
    assert sync.pull()["ok"] is False
    assert sync.start() is False


def test_from_env_needs_both_values(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGINGFACE_TOKEN", raising=False)
    monkeypatch.setenv("GENESIS_BACKUP_REPO", "owner/data")
    assert from_env().enabled() is False

    monkeypatch.setenv("HF_TOKEN", "hf_fake")
    monkeypatch.delenv("GENESIS_BACKUP_REPO", raising=False)
    assert from_env().enabled() is False

    monkeypatch.setenv("GENESIS_BACKUP_REPO", "owner/data")
    assert from_env().enabled() is True


def test_push_sends_a_readable_sqlite_snapshot(workspace):
    transport = FakeTransport()
    sync = DataSync(transport, repo="owner/data", root=str(workspace))

    result = sync.push()

    assert result["ok"] is True
    sent = transport.commits[0]["files"]
    assert set(sent) == {"genesis.db", "data/gluten_tasks.json", "data/gluten_audit.jsonl"}

    restored = workspace / "restored.db"
    restored.write_bytes(sent["genesis.db"])
    conn = sqlite3.connect(restored)
    assert conn.execute("SELECT name FROM users").fetchall() == [("aakash",)]
    conn.close()


def test_push_skips_files_over_the_cap(workspace):
    """An oversized state file is skipped and named. The audit log is the one
    exception: it is trimmed to its tail, because losing all history is worse
    than losing the old end of it (see test_a_huge_audit_log_is_mirrored_as_its_tail)."""
    big = workspace / "data" / "gluten_agents.json"
    big.write_bytes(b"x" * 2048)
    sync = DataSync(FakeTransport(), repo="owner/data", root=str(workspace), max_file_bytes=1024)

    sync.push()

    assert any("too large" in item for item in sync.status()["skipped"])
    assert "data/gluten_agents.json" not in sync.snapshot()


def test_push_reports_a_failure_instead_of_raising(workspace):
    sync = DataSync(FakeTransport(fail_commit=True), repo="owner/data", root=str(workspace))

    result = sync.push()

    assert result["ok"] is False
    assert "push failed" in sync.status()["last_error"]
    assert sync.status()["last_push"] is None


def test_pull_restores_missing_files(workspace):
    transport = FakeTransport()
    sender = DataSync(transport, repo="owner/data", root=str(workspace))
    sender.push()

    (workspace / "genesis.db").unlink()
    (workspace / "data" / "gluten_tasks.json").unlink()

    receiver = DataSync(transport, repo="owner/data", root=str(workspace))
    result = receiver.pull()

    assert sorted(result["restored"]) == ["data/gluten_tasks.json", "genesis.db"]
    assert json.loads((workspace / "data" / "gluten_tasks.json").read_text()) == {"t1": "done"}


def test_pull_never_clobbers_newer_local_state(workspace):
    transport = FakeTransport()
    sender = DataSync(transport, repo="owner/data", root=str(workspace))
    sender.push()

    newer = workspace / "data" / "gluten_tasks.json"
    newer.write_text(json.dumps({"t1": "newer"}))

    result = DataSync(transport, repo="owner/data", root=str(workspace)).pull()

    assert "data/gluten_tasks.json" not in result["restored"]
    assert json.loads(newer.read_text()) == {"t1": "newer"}


def test_pull_ignores_remote_files_outside_the_allowlist(workspace):
    transport = FakeTransport({"probe/hello.txt": b"x"})
    sync = DataSync(transport, repo="owner/data", root=str(workspace))

    sync.pull()

    assert not (workspace / "probe").exists()


def test_pull_reports_a_failure_instead_of_raising(workspace):
    sync = DataSync(FakeTransport(fail_list=True), repo="owner/data", root=str(workspace))

    result = sync.pull()

    assert result["ok"] is False
    assert "pull failed" in sync.status()["last_error"]


def test_status_never_leaks_the_token(workspace, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_supersecret")
    monkeypatch.setenv("GENESIS_BACKUP_REPO", "owner/data")
    sync = from_env(root=str(workspace))

    assert "hf_supersecret" not in json.dumps(sync.status())
    assert sync.status()["repo"] == "owner/data"


def test_backup_routes_are_owner_only():
    app.config["TESTING"] = True
    with app.test_client() as client:
        status = client.get("/api/backup/status")
        sync = client.post("/api/backup/sync")

    assert status.status_code == 403
    assert status.is_json and status.get_json()["error"] == "owner access required"
    assert sync.status_code == 403


def test_backup_status_is_readable_and_honest():
    from web import app as web_app

    web_app._data_sync = DataSync(None, repo="")
    body = web_app._get_data_sync().status()

    assert body["enabled"] is False
    assert body["last_push"] is None
    assert body["last_error"] is None


def test_start_is_idempotent_and_stops(workspace, monkeypatch):
    sync = DataSync(FakeTransport(), repo="owner/data", root=str(workspace))
    monkeypatch.setattr(hf_data_sync, "logger", hf_data_sync.logger)

    assert sync.start(interval_seconds=30, restore_first=False) is True
    assert sync.start(interval_seconds=30, restore_first=False) is False
    sync.stop()
    assert sync.status()["background"] is False


def test_snapshot_survives_a_locked_database(workspace):
    """A writer holding the database must not hang or break the sync."""
    conn = sqlite3.connect(workspace / "genesis.db")
    conn.execute("BEGIN EXCLUSIVE")
    conn.execute("INSERT INTO users (name) VALUES ('locked')")
    try:
        payload = DataSync(None, repo="", root=str(workspace)).snapshot()
    finally:
        conn.rollback()
        conn.close()

    if "genesis.db" in payload:
        assert payload["genesis.db"].startswith(b"SQLite format 3")


def test_failure_reason_is_classified_not_raw(workspace):
    """Status is owner-readable, so it must not echo an exception message."""

    class Leaky(FakeTransport):
        def commit(self, files, summary):
            raise RuntimeError("https://user:hf_secret@huggingface.co/api failed")

    sync = DataSync(Leaky(), repo="owner/data", root=str(workspace))

    sync.push()

    status = sync.status()
    assert status["last_error"] == "push failed: unexpected error"
    assert "hf_secret" not in json.dumps(status)


def test_http_status_maps_to_a_named_reason(workspace):
    class Unauthorized(Exception):
        code = 401

    Unauthorized.__name__ = "HTTPError"

    class Rejected(FakeTransport):
        def commit(self, files, summary):
            raise Unauthorized("401 for https://x")

    sync = DataSync(Rejected(), repo="owner/data", root=str(workspace))
    sync.push()

    assert sync.status()["last_error"] == "push failed: token rejected"


def test_restore_runs_before_the_database_is_created():
    """A fresh container must restore state before init_db() writes an empty file."""
    from pathlib import Path

    source = Path("web/app.py").read_text()
    restore_at = source.index("_restore_state_on_boot()")
    init_at = source.index("\ninit_db()")

    assert restore_at < init_at


def test_boot_restore_is_skipped_when_disabled(monkeypatch):
    from web import app as web_app

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGINGFACE_TOKEN", raising=False)
    monkeypatch.delenv("GENESIS_BACKUP_REPO", raising=False)
    monkeypatch.setattr(web_app, "_boot_sync", None)

    assert web_app._restore_state_on_boot() is None


def test_boot_restore_pulls_once_when_enabled(monkeypatch, workspace):
    from web import app as web_app

    calls = []
    transport = FakeTransport()
    sender = DataSync(transport, repo="owner/data", root=str(workspace))
    sender.push()
    (workspace / "genesis.db").unlink()

    def fake_from_env(root="."):
        return DataSync(transport, repo="owner/data", root=str(workspace))

    monkeypatch.setattr("genesis_protocol.persistence.from_env", fake_from_env)
    monkeypatch.setattr(web_app, "_boot_sync", None)
    monkeypatch.setattr(web_app, "_data_sync", None)

    sync = web_app._restore_state_on_boot()

    assert sync is not None and sync.enabled()
    assert (workspace / "genesis.db").exists()
    assert web_app._get_data_sync() is sync


# -- encrypted backup containers travel with the state ------------------------


def test_a_real_vault_container_is_mirrored(workspace, monkeypatch):
    """The pattern must match what the vault actually writes, not what we assume."""
    from genesis_protocol.recovery.vault import BackupVault

    monkeypatch.setenv("GENESIS_BACKUP_KEY", "a-stable-test-passphrase-0123456789")
    vault = BackupVault(root=str(workspace / "data" / "backups"))
    record = vault.create({"note.txt": b"hello"}, note="mirror test")

    transport = FakeTransport()
    sync = DataSync(transport, repo="owner/data", root=str(workspace))
    assert sync.push()["ok"] is True

    sent = transport.commits[0]["files"]
    assert f"data/backups/{record['backup_id']}.gbk" in sent
    # The index is metadata only, and a restored container is invisible to
    # list_backups() without it, so it travels too.
    assert "data/backups/index.jsonl" in sent


def test_no_unrelated_file_under_backups_is_mirrored(workspace):
    backups = workspace / "data" / "backups"
    backups.mkdir()
    (backups / "notes.txt").write_text("not a container")
    transport = FakeTransport()

    DataSync(transport, repo="owner/data", root=str(workspace)).push()

    assert "data/backups/notes.txt" not in transport.commits[0]["files"]


def test_a_restored_container_lands_where_the_vault_expects_it(tmp_path):
    remote = {"data/backups/bk-7.gbk": b"sealed", "data/backups/index.jsonl": b"{}\n"}
    (tmp_path / "data").mkdir()
    sync = DataSync(FakeTransport(remote=remote), repo="owner/data", root=str(tmp_path))

    result = sync.pull()

    assert result["ok"] is True
    assert (tmp_path / "data" / "backups" / "bk-7.gbk").read_bytes() == b"sealed"
    assert (tmp_path / "data" / "backups" / "index.jsonl").exists()


def test_a_path_outside_the_patterns_is_never_pulled(tmp_path):
    remote = {"data/backups/bk-7.gbk": b"sealed", "secrets.txt": b"nope"}
    (tmp_path / "data").mkdir()
    sync = DataSync(FakeTransport(remote=remote), repo="owner/data", root=str(tmp_path))

    sync.pull()

    assert (tmp_path / "data" / "backups" / "bk-7.gbk").exists()
    assert not (tmp_path / "secrets.txt").exists()


# -- pruning the mirror ------------------------------------------------------


def _vault_workspace(tmp_path):
    (tmp_path / "data" / "backups").mkdir(parents=True)
    (tmp_path / "data" / "backups" / "bk-1.gbk").write_bytes(b"current")
    (tmp_path / "data" / "backups" / "index.jsonl").write_text('{"backup_id": "bk-1"}\n')
    return tmp_path


def test_push_prunes_a_container_the_vault_no_longer_holds(tmp_path):
    workspace = _vault_workspace(tmp_path)
    transport = FakeTransport(remote={"data/backups/bk-1.gbk": b"current"})
    sync = DataSync(transport, repo="owner/data", root=str(workspace))
    sync.pull()
    # A container an earlier run left in the mirror, which the vault has since
    # pruned or quarantined locally.
    transport.remote["data/backups/bk-0.gbk"] = b"left behind"

    result = sync.push()

    assert result["ok"] is True
    assert transport.deleted == [["data/backups/bk-0.gbk"]]
    assert "data/backups/bk-0.gbk" not in transport.remote
    assert result["pruned"] == ["data/backups/bk-0.gbk"]


def test_push_never_prunes_without_a_restore_first(tmp_path):
    """An unread state must not be a reason to delete remote backups."""
    workspace = _vault_workspace(tmp_path)
    transport = FakeTransport(remote={"data/backups/bk-0.gbk": b"remote only"})
    sync = DataSync(transport, repo="owner/data", root=str(workspace))

    sync.push()

    assert transport.deleted == []
    assert "data/backups/bk-0.gbk" in transport.remote


def test_push_never_prunes_when_the_local_vault_is_empty(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "gluten_tasks.json").write_text("{}")
    transport = FakeTransport(remote={})
    sync = DataSync(transport, repo="owner/data", root=str(tmp_path))
    sync.pull()
    transport.remote["data/backups/bk-0.gbk"] = b"remote only"

    sync.push()

    assert transport.deleted == []
    assert "data/backups/bk-0.gbk" in transport.remote


def test_pruning_never_touches_state_files(tmp_path):
    workspace = _vault_workspace(tmp_path)
    transport = FakeTransport(remote={"genesis.db": b"db", "data/gluten_tasks.json": b"{}"})
    sync = DataSync(transport, repo="owner/data", root=str(workspace))
    sync.pull()

    sync.push()

    assert transport.deleted == []


def test_the_caps_sit_under_what_the_api_accepts():
    """8 MB commits succeed on the live dataset, 12 MB returns 413."""
    from genesis_protocol.persistence.hf_data_sync import (
        DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_TOTAL_BYTES, DataSync,
    )

    assert DEFAULT_MAX_FILE_BYTES <= 8 * 1024 * 1024
    assert DEFAULT_MAX_TOTAL_BYTES <= 8 * 1024 * 1024
    sync = DataSync(None, repo="x/y", root=".")
    assert sync._max_total <= 8 * 1024 * 1024, "the old 96 MB cap is what broke every push"


def test_the_important_files_win_the_budget(workspace):
    """The audit log grows without bound; the databases must be read first."""
    from genesis_protocol.persistence.hf_data_sync import DataSync

    import sqlite3

    for name, size in (("genesis.db", 400), ("data/genesis_graph.db", 400)):
        conn = sqlite3.connect(workspace / name)
        conn.execute("CREATE TABLE t (v BLOB)")
        conn.execute("INSERT INTO t VALUES (?)", (b"x" * size,))
        conn.commit()
        conn.close()
    (workspace / "data" / "gluten_audit.jsonl").write_bytes(b"x" * 60_000)
    # a real SQLite file is ~12 KB per database, so the budget must fit two of them
    sync = DataSync(FakeTransport(), repo="owner/data", root=str(workspace),
                    max_total_bytes=40_000)

    payload = sync.snapshot()

    assert "genesis.db" in payload
    assert "data/genesis_graph.db" in payload, "a database must not lose to the log"
    skipped = sync.status()["skipped"]
    assert any("gluten_audit" in item for item in skipped), "the skipped log is named"


def test_a_huge_audit_log_is_mirrored_as_its_tail(workspace):
    from genesis_protocol.persistence.hf_data_sync import DataSync, TAIL_LINES

    (workspace / "data" / "gluten_audit.jsonl").write_bytes(b'{"e": 1}\n' * (TAIL_LINES * 2))
    sync = DataSync(FakeTransport(), repo="owner/data", root=str(workspace),
                    max_file_bytes=1000)
    payload = sync.snapshot()
    assert "data/gluten_audit.jsonl" in payload, "history is trimmed, not dropped"
    assert payload["data/gluten_audit.jsonl"].count(b"\n") == TAIL_LINES


def test_the_http_error_carries_the_body(monkeypatch):
    """'http 400' alone is undiagnosable, which is how a 413 hid for days."""
    import urllib.error

    from genesis_protocol.persistence.hf_data_sync import HFTransport

    transport = HFTransport("t", "x/y")
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(
                            urllib.error.HTTPError("u", 413, "too large", {}, None)))
    try:
        transport.commit({"a": b"b"}, "why")
    except RuntimeError as exc:
        assert "413" in str(exc)
    else:
        raise AssertionError("a refused commit must raise")


def test_a_refused_commit_is_classified_not_generic(monkeypatch):
    """'unexpected error' is what hid the 413 for days."""
    import urllib.error

    from genesis_protocol.persistence.hf_data_sync import DataSync, HFTransport

    transport = HFTransport("t", "x/y")
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(
                            urllib.error.HTTPError("u", 413, "too large", {}, None)))
    sync = DataSync(transport, repo="x/y", root=".")
    sync._status.enabled = True
    sync.snapshot = lambda: {"genesis.db": b"a" * 10}
    result = sync.push()
    assert result["ok"] is False
    assert result["reason"] == "push failed: http 413", result["reason"]


def test_a_refused_push_never_claims_a_save(monkeypatch):
    from genesis_protocol.background import progress_mirror

    class Failing:
        pushes = 0

        def enabled(self):
            return True

        def push(self):
            self.pushes += 1
            return {"ok": False, "reason": "http 413"}

    monkeypatch.setattr(progress_mirror, "_fingerprint", lambda: (1, 1, 0, 6))
    mirror = progress_mirror.ProgressMirror(sync_getter=Failing, min_seconds=0)
    mirror.maybe_push()
    mirror._thread.join(timeout=5)
    assert mirror.last_push is None, "a failed push must not look like a save"
    assert mirror.status()["last_ok"] is False


def test_a_batch_refusal_falls_back_to_one_file_at_a_time():
    """An opaque batch 400 must not cost the whole backup."""
    from genesis_protocol.persistence.hf_data_sync import DataSync

    class PickyTransport:
        def __init__(self):
            self.calls = []

        def commit(self, files, summary):
            self.calls.append(sorted(files))
            if len(files) > 1:
                raise RuntimeError("http 400: Invalid payload")
            if "bad.json" in files:
                raise RuntimeError("http 400: Invalid payload")
            return {"success": True}

    transport = PickyTransport()
    sync = DataSync(transport, repo="x/y", root=".")
    sync._status.enabled = True
    sync.snapshot = lambda: {"genesis.db": b"a", "bad.json": b"b", "data/gluten_memory.db": b"c"}
    result = sync.push()
    assert result["ok"] is True, "the good files must still be backed up"
    assert "genesis.db" in transport.calls[-1] or ["genesis.db"] in transport.calls
    assert any("bad.json" in item for item in result["skipped"]), result["skipped"]
    assert result["last_push_files"] == 2


def test_every_file_refused_is_still_a_failure():
    from genesis_protocol.persistence.hf_data_sync import DataSync

    class DeadTransport:
        def commit(self, files, summary):
            raise RuntimeError("http 400: Invalid payload")

    sync = DataSync(DeadTransport(), repo="x/y", root=".")
    sync._status.enabled = True
    sync.snapshot = lambda: {"genesis.db": b"a"}
    result = sync.push()
    assert result["ok"] is False
    assert result["last_push"] is None
