"""``/target`` on Telegram: the owner creates standing targets from the phone.

The scheduler existed but nothing could create a target without an API client,
so the loop had nothing to do. This holds the command's contract: parsing that
survives how Telegram actually delivers text, an owner gate that fails closed,
and a refusal at creation time for an operation a timer may never run.
"""
import pytest

from genesis_protocol.integrations.telegram_commands import (
    HELP_LINES,
    _parse_target_add,
    handle_extra_command,
    is_extra_command,
    target_command,
)


@pytest.fixture(autouse=True)
def store_path(tmp_path, monkeypatch):
    path = tmp_path / "targets.json"
    monkeypatch.setenv("GLUTEN_MISSION_TARGETS", str(path))
    return path


def _owner(text):
    return handle_extra_command(text, user_id=1, is_owner=True)


class TestParsing:
    def test_quoted_goal_with_both_markers(self):
        assert _parse_target_add('daily "calc: 6*7" every 360 max 4') == (
            "daily", "calc: 6*7", {"every_minutes": 360, "max_runs_per_day": 4})

    def test_markers_in_either_order(self):
        assert _parse_target_add("daily calc: 6*7 max 2 every 30")[2] == {
            "every_minutes": 30, "max_runs_per_day": 2}

    def test_defaults_when_no_markers(self):
        assert _parse_target_add("daily calc: 6*7")[2] == {
            "every_minutes": 360, "max_runs_per_day": 4}

    def test_a_goal_may_contain_spaces(self):
        assert _parse_target_add("news search: latest ai news every 60")[1] == (
            "search: latest ai news")

    def test_missing_name_or_goal_is_refused(self):
        with pytest.raises(ValueError):
            _parse_target_add("")
        with pytest.raises(ValueError):
            _parse_target_add("onlyname")

    def test_zero_markers_are_clamped_to_one(self):
        assert _parse_target_add("d calc: 1+1 every 0 max 0")[2] == {
            "every_minutes": 1, "max_runs_per_day": 1}


class TestCommand:
    def test_add_reports_the_real_id_and_goal(self):
        answer = _owner('/target add daily "calc: 6*7" every 360 max 4')
        assert "daily" in answer and "tgt_" in answer and "calc: 6*7" in answer

    def test_add_refuses_a_restricted_operation(self):
        answer = _owner("/target add bad read: /etc/passwd")
        assert "nahi chal sakta" in answer
        assert "read" not in answer.split("Allowed:")[1].split("\n")[0]

    def test_add_refuses_an_unknown_operation(self):
        answer = _owner("/target add bad deploy: production")
        assert "nahi chal sakta" in answer

    def test_list_is_empty_before_anything_is_added(self):
        assert "Koi standing target nahi" in _owner("/target")

    def test_list_shows_state_after_add(self):
        _owner("/target add daily calc: 6*7")
        listed = _owner("/target list")
        assert "daily" in listed
        assert "every 360min" in listed
        assert "last: never" in listed

    def test_off_and_on_toggle_by_name(self):
        _owner("/target add daily calc: 6*7")
        assert "off kar diya" in _owner("/target off daily")
        assert "(off)" in _owner("/target list")
        assert "on kar diya" in _owner("/target on daily")
        assert "(on)" in _owner("/target list")

    def test_remove_by_name(self):
        _owner("/target add daily calc: 6*7")
        assert "hata diya" in _owner("/target rm daily")
        assert "Koi standing target nahi" in _owner("/target list")

    def test_unknown_target_is_reported_not_invented(self):
        assert "nahi mila" in _owner("/target off ghost")

    def test_tick_runs_a_due_target_then_reports_nothing_due(self):
        _owner("/target add daily calc: 6*7 every 60")
        first = _owner("/target tick")
        assert "complete" in first
        assert "due nahi" in _owner("/target tick")

    def test_an_unknown_subcommand_returns_help(self):
        answer = _owner("/target nonsense")
        assert "Targets (owner)" in answer

    def test_a_failing_goal_is_reported_as_needs_attention(self):
        _owner("/target add bad note: hi")
        _owner("/target tick")
        assert "needs_attention" in _owner("/target list")

    def test_a_manual_tick_shows_the_failure_reason(self):
        """The tick consumes the alert state, so the reason must be in the reply."""
        _owner("/target add bad note: hi")
        answer = _owner("/target tick")
        assert "needs_attention" in answer
        assert "did not report success" in answer


class TestOwnerGate:
    @pytest.mark.parametrize("text", [
        "/target",
        "/target list",
        '/target add daily "calc: 6*7"',
        "/target off daily",
        "/target rm daily",
        "/target tick",
    ])
    def test_a_non_owner_is_refused(self, text):
        answer = handle_extra_command(text, user_id=2, is_owner=False)
        assert answer == "Ye command sirf owner ke liye hai."

    def test_a_non_owner_creates_nothing(self):
        handle_extra_command('/target add daily "calc: 6*7"', user_id=2, is_owner=False)
        assert "Koi standing target nahi" in target_command("list")


class TestRegistration:
    def test_target_is_a_known_command(self):
        assert is_extra_command("/target") is True
        assert is_extra_command("/target add x calc: 1+1") is True

    def test_targets_plural_is_not_claimed(self):
        assert is_extra_command("/targets") is False

    def test_help_lists_the_command(self):
        assert "/target" in HELP_LINES

    def test_an_unrelated_message_is_not_claimed(self):
        assert handle_extra_command("hello there", user_id=1, is_owner=True) is None
