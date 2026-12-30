"""The version the app reports must be the version the package ships.

Observed live: the README advertised 1.0.0, ``/api/version`` said 1.1.0 and
``genesis_protocol.__version__`` said 1.2.0. Three hand-typed copies, none of
them connected to a merge, so four merged PRs moved no version at all.

The build date had the same problem: a literal "2026-06-20" was still being
served six months later.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import genesis_protocol


def test_version_comes_from_the_package():
    import web.app as appmod

    assert appmod.VERSION == genesis_protocol.__version__


def test_api_version_reports_that_same_number(tmp_path, monkeypatch):
    import web.app as appmod

    monkeypatch.setattr(appmod, "TELEGRAM_TASK_QUEUE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_REPLY_QUEUE", str(tmp_path / "replies.json"))
    monkeypatch.setattr(appmod, "TELEGRAM_COMMAND_QUEUE", str(tmp_path / "commands.json"))
    appmod.app.config["TESTING"] = True

    body = appmod.app.test_client().get("/api/version").get_json()

    assert body["version"] == genesis_protocol.__version__


def test_build_date_falls_back_to_the_environment(monkeypatch):
    import web.app as appmod

    monkeypatch.setenv("GENESIS_BUILD_DATE", "2026-12-29")

    assert appmod._build_date() == "2026-12-29"


def test_the_hardcoded_date_is_gone():
    """A literal date is wrong within a week; the image stamps its own."""
    source = (Path(__file__).resolve().parent.parent / "web" / "app.py").read_text(
        encoding="utf-8"
    )

    assert 'BUILD_DATE = "2026-06-20"' not in source
