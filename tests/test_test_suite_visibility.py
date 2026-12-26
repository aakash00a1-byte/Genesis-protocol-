"""Guard the two test suites stay runnable together.

For a long time CI (and the self-improve verification gate) ran only
``pytest tests/``. The V6 kernel suite in ``genesis_v5/tests/`` was never
executed, so code that was in fact tested could be reported — and believed —
as "untested". These assertions fail loudly if the configuration that makes
both suites run is ever undone.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _pytest_config() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["tool"]["pytest"]["ini_options"]


def test_testpaths_cover_both_suites() -> None:
    testpaths = _pytest_config().get("testpaths", [])
    assert "tests" in testpaths
    assert "genesis_v5/tests" in testpaths


def test_import_mode_is_importlib() -> None:
    # tests/ and genesis_v5/tests/ share basenames; default prepend mode would
    # shadow one with the other.
    assert "--import-mode=importlib" in _pytest_config().get("addopts", "")


def test_v6_conftest_puts_genesis_on_path() -> None:
    conftest = ROOT / "genesis_v5" / "tests" / "conftest.py"
    assert conftest.exists()
    assert "sys.path.insert" in conftest.read_text(encoding="utf-8")


def test_workflows_use_the_shared_both_suite_runner() -> None:
    """A pinned ``pytest tests/`` is exactly the bug; forbid it in CI + gate.

    Both workflows must delegate to scripts/verify_all.sh, which sets up the
    container layout the V6 suite needs and then runs the whole suite.
    """
    for name in ("ci.yml", "self-improve.yml"):
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "pytest tests/ -q" not in text, (
            f"{name} pins only tests/; the V6 suite would stop running"
        )
        assert "verify_all.sh" in text, (
            f"{name} no longer uses the shared runner; the two suites can drift"
        )


def test_shared_runner_runs_the_full_suite() -> None:
    """The runner's primary path must be a bare ``pytest -q`` (both suites).

    It may fall back to ``tests/`` only when the /workspace layout is
    unavailable, so the fallback is the exception, not the whole behaviour.
    """
    script = (ROOT / "scripts" / "verify_all.sh").read_text(encoding="utf-8")
    assert script.count("pytest -q") >= 1
    # The primary branch must not be tests/-only.
    primary = script.split("unavailable; running tests/ only")[0]
    assert "pytest -q" in primary
    assert "pytest tests/ -q" not in primary


def test_shared_runner_does_not_drop_the_kernel_suite_from_a_nested_checkout(tmp_path) -> None:
    """A checkout under /workspace must run both suites, wherever it sits.

    The decision is about the layout, so measure it instead of reading the
    script: a checkout at /workspace/project/<name> (how the dev container lays
    out the repo) used to fall through to the tests/-only fallback and silently
    skip the V6 kernel suite while the static text still looked correct.
    """
    workspace = Path("/workspace")
    if not os.access(workspace, os.W_OK):
        pytest.skip("needs a writable /workspace for the layout probe")

    workdir = workspace / f"verify-all-probe-{os.getpid()}"
    workdir.mkdir()
    try:
        log = workdir / "argv.log"
        bindir = workdir / "bin"
        bindir.mkdir()
        shim = bindir / "python3"
        shim.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n', encoding="utf-8")
        shim.chmod(0o755)

        env = dict(os.environ, PATH=f"{bindir}:{os.environ.get('PATH', '')}")
        proc = subprocess.run(
            ["bash", str(ROOT / "scripts" / "verify_all.sh")],
            cwd=workdir, env=env, capture_output=True, text=True, timeout=120,
        )

        assert proc.returncode == 0, proc.stderr
        assert "running tests/ only" not in proc.stdout, (
            "the runner fell back to tests/ although the checkout is under "
            "/workspace; the V6 kernel suite would not run"
        )
        assert log.read_text(encoding="utf-8").strip() == "-m pytest -q", (
            "the runner must invoke a bare pytest (both suites), not a pinned path"
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
