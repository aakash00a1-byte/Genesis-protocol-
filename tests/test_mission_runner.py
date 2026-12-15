"""The mission runner: a planned mission can now actually execute.

The gap these tests close was not a missing guard rail but a missing caller:
``MissionManager.run_mission`` requires a runner, and no production code
supplied one, so every mission stopped at "planned". These tests hold the
runner's contract - one allow-listed, policy-checked tool call per task, and a
refusal (never a guess) for anything else.
"""
import pytest

from genesis_protocol.mission import (
    MissionManager,
    OPERATIONS,
    ToolMissionRunner,
    parse_goal,
)


class TestParseGoal:
    def test_each_allow_listed_operation_parses(self):
        for op in OPERATIONS:
            assert parse_goal(f"{op}: argument") == (op, "argument")

    def test_operation_is_case_insensitive(self):
        assert parse_goal("SEARCH: ai news") == ("search", "ai news")

    def test_unknown_operation_is_refused(self):
        assert parse_goal("deploy: production") == (None, "")
        assert parse_goal("merge: the pull request") == (None, "")

    def test_bare_goal_is_refused_rather_than_guessed(self):
        assert parse_goal("improve the docs") == (None, "")
        assert parse_goal("") == (None, "")

    def test_operation_without_argument_is_refused(self):
        assert parse_goal("search:") == (None, "")


class TestToolMissionRunner:
    def test_runs_a_safe_tool_and_returns_a_summary(self):
        result = ToolMissionRunner().__call__(_task("calc: 17*23"))
        assert result["success"] is True
        assert result["tool"] == "calculator"
        assert "391" in result["summary"]

    def test_refuses_a_goal_it_does_not_understand(self):
        result = ToolMissionRunner().__call__(_task("make everything better"))
        assert result["success"] is False
        assert "allow-listed" in result["error"]
        assert "tool" not in result

    def test_refuses_a_privileged_operation_outright(self):
        result = ToolMissionRunner().__call__(_task("deploy: production"))
        assert result["success"] is False
        assert "allow-listed" in result["error"]

    def test_restricted_tool_is_denied_for_a_non_owner(self, tmp_path):
        target = tmp_path / "secret.txt"
        target.write_text("hello")
        result = ToolMissionRunner(user_id=None, owner_approved=False).__call__(
            _task(f"read: {target}")
        )
        assert result["success"] is False
        assert result.get("denied") is True

    def test_tool_failure_is_reported_as_failure(self):
        result = ToolMissionRunner().__call__(_task("calc: 1/0"))
        assert result["success"] is False


class TestMissionExecutes:
    def test_two_chained_tasks_both_run(self):
        manager = MissionManager()
        mission = manager.create_mission("calc: 2+2; calc: 3*3", owner_id=1)
        report = manager.run_mission(
            mission, runner=ToolMissionRunner(owner_approved=True),
            owner_approved=True,
        )
        assert report["steps_used"] == 2
        assert report["status"] == "complete"
        assert [r["status"] for r in report["ran"]] == ["done", "done"]

    def test_a_refused_task_fails_the_mission_instead_of_passing_it(self):
        manager = MissionManager()
        mission = manager.create_mission("make everything better", owner_id=1)
        report = manager.run_mission(
            mission, runner=ToolMissionRunner(owner_approved=True),
            owner_approved=True, max_replans=0,
        )
        assert report["status"] == "needs_attention"
        assert report["ran"][0]["status"] == "failed"

    def test_execution_still_requires_owner_approval(self):
        manager = MissionManager()
        mission = manager.create_mission("calc: 2+2", owner_id=1)
        with pytest.raises(Exception):
            manager.run_mission(mission, runner=ToolMissionRunner(), owner_approved=False)

    def test_a_mission_with_no_runnable_task_reports_zero_steps(self):
        manager = MissionManager()
        mission = manager.create_mission("calc: 2+2", owner_id=1)
        mission.tasks = []
        report = manager.run_mission(
            mission, runner=ToolMissionRunner(owner_approved=True), owner_approved=True,
        )
        assert report["steps_used"] == 0
        assert report["status"] == "empty"


class TestMissionRoutes:
    @pytest.fixture()
    def client(self):
        import web.app as appmod

        appmod.app.config["TESTING"] = True
        return appmod.app.test_client()

    @pytest.fixture()
    def owner(self, monkeypatch):
        """Configure the owner and drop the cached policy that read the old env."""
        import genesis_protocol.agentic.policy as policy

        monkeypatch.setenv("GLUTEN_OWNER_IDS", "1")
        monkeypatch.setattr(policy, "_default", None, raising=False)

    def test_run_requires_owner(self, client, owner):
        with client.session_transaction() as sess:
            sess["user_id"] = 2
            sess["username"] = "notowner"
        resp = client.post("/api/mission/run", json={"goal": "calc: 2+2"})
        assert resp.status_code == 403

    def test_run_requires_authentication(self, client):
        resp = client.post("/api/mission/run", json={"goal": "calc: 2+2"})
        assert resp.status_code == 401
        assert resp.is_json

    def test_owner_can_run_a_mission(self, client, owner):
        with client.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "owner"
        resp = client.post("/api/mission/run", json={"goal": "calc: 6*7"})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["executed"] is True
        assert body["report"]["status"] == "complete"
        assert "42" in body["mission"]["tasks"][0]["result"]["summary"]

    def test_run_rejects_an_empty_goal(self, client, owner):
        with client.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "owner"
        assert client.post("/api/mission/run", json={"goal": " "}).status_code == 400

    def test_operations_lists_the_allow_list(self, client, owner):
        with client.session_transaction() as sess:
            sess["user_id"] = 1
            sess["username"] = "owner"
        body = client.get("/api/mission/operations").get_json()
        assert body["operations"] == sorted(OPERATIONS)
        assert "deploy" not in body["operations"]


class _Task:
    def __init__(self, goal):
        self.task_id = "t1"
        self.goal = goal
        self.acceptance = ""
        self.depends_on = []
        self.result = None


def _task(goal):
    return _Task(goal)
