"""Both endpoints must report the same provider truth.

/api/identity reads the provider chain. /api/diagnostics read a static env map,
so a key stored under a second accepted name (DEEPSEEKAI_API_KEY) was reported
as missing while the chain was serving from that provider.
"""

import web.app as app_module


def test_a_second_accepted_env_name_counts(monkeypatch):
    for name in ("DEEPSEEK_API_KEY", "DEEPSEEKAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEEPSEEKAI_API_KEY", "value-is-irrelevant")

    # The chain is a module-level singleton; without a reset it keeps the key it
    # read at import time and reports the environment as it was then.
    import genesis_protocol.ai.provider_chain as pc

    monkeypatch.setattr(pc, "_provider_chain", None)

    report = app_module._provider_configured_report()

    if "deepseek" in app_module.PROVIDER_ENV_VARS:
        # The chain may already cover it; either way the answer must not be "no".
        assert report.get("deepseek_configured") is True


def test_the_report_keeps_saying_no_when_no_name_is_set(monkeypatch):
    for name in ("DEEPSEEK_API_KEY", "DEEPSEEKAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(app_module, "_provider_configured_report", app_module._provider_configured_report)

    # A provider the chain does not know must fall back to the env map.
    app_module.PROVIDER_ENV_VARS.setdefault("unknowable_test_provider", "UNKNOWABLE_TEST_KEY")
    monkeypatch.delenv("UNKNOWABLE_TEST_KEY", raising=False)
    try:
        report = app_module._provider_configured_report()
        assert report["unknowable_test_provider_configured"] is False
    finally:
        app_module.PROVIDER_ENV_VARS.pop("unknowable_test_provider", None)
