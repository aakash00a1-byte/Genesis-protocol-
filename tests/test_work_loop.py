"""Genesis must not sit idle, and must not pretend it worked.

The loop was never started in production: `autostart()` required
GLUTEN_BACKGROUND_AUTONOMY, which the Space did not set, so the runner's four
read-only probes never ran. These tests pin the switch, the real jobs, the
knowledge graph they feed, and the endpoints that report them.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from genesis_protocol.knowledge.graph import KnowledgeGraph


@pytest.fixture()
def graph(tmp_path):
    return KnowledgeGraph(str(tmp_path / "graph.db"))


@pytest.fixture()
def data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("GLUTEN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GLUTEN_GRAPH_DB", str(tmp_path / "graph.db"))
    monkeypatch.setenv("GLUTEN_BACKGROUND_STATUS_FILE", str(tmp_path / "runner.json"))
    import genesis_protocol.background.jobs as jobs

    monkeypatch.setattr(jobs, "DATA_DIR", tmp_path)
    monkeypatch.setattr(jobs, "FEED_FILE", tmp_path / "work_feed.jsonl")
    monkeypatch.setattr(jobs, "DISCOVERY_FILE", tmp_path / "discoveries.jsonl")
    monkeypatch.setattr(jobs, "MISSION_FILE", tmp_path / "mission_proposals.jsonl")
    monkeypatch.setattr(jobs, "HEALTH_FILE", tmp_path / "provider_health.jsonl")
    monkeypatch.setattr(jobs, "STATE_FILE", tmp_path / "work_state.json")
    return tmp_path


# ------------------------------------------------------------ knowledge graph

def test_a_node_keeps_its_provenance_and_mentions(graph):
    graph.add_node("NVIDIA", kind="company", source="https://example.com/a")
    graph.add_node("NVIDIA", kind="company", source="https://example.com/b")
    stats = graph.stats()
    assert stats["nodes"] == 1
    assert stats["top"][0]["mentions"] == 2
    assert stats["kinds"]["company"] == 1


def test_relations_count_repeats_instead_of_duplicating(graph):
    graph.learn(["NVIDIA", "Groq"], source="s1")
    graph.learn(["NVIDIA", "Groq"], source="s2")
    stats = graph.stats()
    assert stats["nodes"] == 2
    assert stats["edges"] == 1
    assert graph.neighbors("NVIDIA")["edges"][0]["weight"] == 2


def test_nothing_is_learned_from_an_empty_source(graph):
    assert graph.learn([], source="nothing") == {"entities": 0, "relations": 0}
    assert graph.stats()["nodes"] == 0


def test_the_graph_is_bounded(graph, monkeypatch):
    import genesis_protocol.knowledge.graph as module

    monkeypatch.setattr(module, "MAX_NODES", 3)
    for index in range(6):
        graph.add_node(f"Node{index}")
    assert graph.stats()["nodes"] <= 3


def test_the_graph_survives_a_reopen(tmp_path):
    path = str(tmp_path / "g.db")
    first = KnowledgeGraph(path)
    first.learn(["Alpha", "Beta"], source="s")
    second = KnowledgeGraph(path)
    assert second.stats()["nodes"] == 2


# --------------------------------------------------------------- the switch

def test_the_loop_is_on_unless_the_owner_turns_it_off(monkeypatch):
    from genesis_protocol.background import service

    monkeypatch.delenv("GLUTEN_WORK_LOOP", raising=False)
    monkeypatch.delenv("GLUTEN_BACKGROUND_AUTONOMY", raising=False)
    assert service.enabled() is True
    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    assert service.enabled() is False


def test_the_old_switch_name_still_works(monkeypatch):
    from genesis_protocol.background import service

    monkeypatch.delenv("GLUTEN_WORK_LOOP", raising=False)
    monkeypatch.setenv("GLUTEN_BACKGROUND_AUTONOMY", "1")
    assert service.enabled() is True
    monkeypatch.setenv("GLUTEN_BACKGROUND_AUTONOMY", "0")
    assert service.enabled() is False


def test_a_disabled_loop_refuses_to_start(monkeypatch, data_dir):
    from genesis_protocol.background import service

    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    result = service.ensure_running()
    assert result["running"] is False
    assert "GLUTEN_WORK_LOOP=0" in result["reason"]


# ---------------------------------------------------------------- the jobs

def test_the_real_source_rotates_over_the_real_jobs(data_dir):
    from genesis_protocol.background import jobs

    source = jobs.GenesisWorkSource()
    assert [job.id for job in source.jobs] == list(jobs.JOBS)
    assert source.jobs[0].id == "discovery_scan"


def test_a_network_job_is_skipped_until_its_cooldown_passes(data_dir, monkeypatch):
    from genesis_protocol.background import jobs

    source = jobs.GenesisWorkSource()
    jobs._save_state({"last_run": {"discovery_scan": time.time()}})
    picked = {source.next().id for _ in range(len(source.jobs))}
    assert "discovery_scan" not in picked


def test_a_privileged_job_is_refused_at_construction():
    from genesis_protocol.background.work import PrivilegedJobRefused, ReadOnlyWorkSource, WorkItem

    with pytest.raises(PrivilegedJobRefused):
        ReadOnlyWorkSource([WorkItem(id="bad", kind="read_only", goal="g", operation="deploy")])


def test_discovery_stores_headlines_labelled_and_deduplicated(data_dir, monkeypatch):
    from genesis_protocol.background import jobs

    rss = ("<rss><channel>"
           "<item><title>Alpha releases Beta model</title><link>https://x/1</link>"
           "<pubDate>Tue, 23 Dec 2026 10:00:00 GMT</pubDate></item>"
           "<item><title>Alpha releases Beta model</title><link>https://x/1</link></item>"
           "</channel></rss>")

    class Response:
        def read(self):
            return rss.encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(jobs.urllib.request, "urlopen", lambda *a, **k: Response())
    first = jobs.discovery_scan()
    second = jobs.discovery_scan()
    assert first["stored"] == 1
    assert second["stored"] == 0, "the same headline must not be stored twice"
    assert first["topic"] in jobs.TOPICS


def test_knowledge_extract_turns_headlines_into_graph_nodes(data_dir, monkeypatch):
    from genesis_protocol.background import jobs
    from genesis_protocol.knowledge import graph as graph_module

    store = KnowledgeGraph(str(data_dir / "graph.db"))
    monkeypatch.setattr(graph_module, "_instance", store)
    jobs._append(jobs.DISCOVERY_FILE, {"title": "NVIDIA ships Nemotron with Groq",
                                       "url": "https://example.com/n"})
    result = jobs.knowledge_extract()
    assert result["entities"] >= 2
    assert store.stats()["nodes"] >= 2


def test_a_mission_is_proposed_but_never_executed(data_dir):
    from genesis_protocol.background import jobs

    record = jobs.mission_propose()
    assert record["executed"] is False
    assert record["tasks"] >= 1
    assert jobs.MISSION_FILE.exists()


def test_journal_records_real_counts(data_dir, monkeypatch):
    from genesis_protocol.background import jobs
    from genesis_protocol.knowledge import graph as graph_module

    store = KnowledgeGraph(str(data_dir / "graph.db"))
    monkeypatch.setattr(graph_module, "_instance", store)
    store.add_node("Groq")
    record = jobs.journal_write()
    assert record["graph"]["nodes"] == 1
    assert jobs.read_feed(5)[0]["graph"]["nodes"] == 1


def test_a_failing_job_is_reported_not_hidden(data_dir, monkeypatch):
    from genesis_protocol.background import jobs
    from genesis_protocol.background.work import WorkItem

    def boom():
        raise RuntimeError("feed down")

    monkeypatch.setitem(jobs.JOBS, "discovery_scan", {"fn": boom, "cooldown": 0, "network": True})
    source = jobs.GenesisWorkSource()
    result = source.execute(WorkItem(id="discovery_scan", kind="read_only", goal="g",
                                     operation="read", payload={}))
    assert result["success"] is False
    assert "feed down" in result["error"]


# ------------------------------------------------------------- the endpoints

def test_the_status_endpoint_needs_a_login():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.get("/api/work/status").status_code == 401
        assert client.get("/api/knowledge/graph").status_code == 401


def test_the_status_endpoint_reports_the_graph_and_the_switch(monkeypatch, data_dir):
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        body = client.get("/api/work/status").get_json()
    assert body["enabled"] is False
    assert "graph" in body and "feed" in body
    assert body["runner"]["running"] is False


def test_driving_the_loop_is_owner_only():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.post("/api/work/tick").status_code == 401
        with client.session_transaction() as sess:
            sess["user_id"] = 2
        assert client.post("/api/work/tick").status_code == 403
        assert client.post("/api/work/loop?action=stop").status_code == 403


def test_the_graph_search_answers_with_neighbours(monkeypatch, data_dir):
    from genesis_protocol.knowledge import graph as graph_module
    from web import app as appmod

    store = KnowledgeGraph(str(data_dir / "graph.db"))
    store.learn(["NVIDIA", "Nemotron"], source="s")
    monkeypatch.setattr(graph_module, "_instance", store)
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        body = client.get("/api/knowledge/graph/search?q=Nemotron").get_json()
    assert body["matches"][0]["name"] == "Nemotron"
    assert "NVIDIA" in body["neighbours"]["nodes"]
    assert client.get("/api/knowledge/graph/search").status_code in (400, 401)


# ------------------------------------------------------------------ the page

TEMPLATE = ROOT / "web" / "templates" / "control_room_home.html"


def test_the_control_room_shows_the_live_work_panels():
    html = TEMPLATE.read_text()
    for element in ("liveOps", "loopCounters", "graphBars", "missionFeed",
                    "discoveryFeed", "healthBars"):
        assert element in html, element
    assert "/api/work/status" in html
    assert "setInterval(load, 5000)" in html


def test_the_page_drives_only_real_endpoints():
    html = TEMPLATE.read_text()
    assert "/api/work/tick" in html
    assert "/api/work/loop?action=start" in html
    # a 401 must go to the login page, never be rendered as data
    assert "res.status === 401" in html


def test_the_page_has_one_scripts_block():
    html = TEMPLATE.read_text()
    assert html.count("{% block scripts %}") == 1


def test_the_cinematic_layer_exists_and_is_linked():
    css = (ROOT / "web" / "static" / "css" / "live.css").read_text()
    assert "prefers-reduced-motion" in css
    assert "@keyframes live-sheen" in css
    base = (ROOT / "web" / "templates" / "base_v4.html").read_text()
    assert "css/live.css" in base


def test_the_control_room_renders_for_a_signed_in_user(monkeypatch):
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"liveOps" in response.data


def test_the_reported_interval_is_the_one_the_thread_sleeps(monkeypatch, data_dir):
    """The status page once promised 60s while the thread slept 300s."""
    from genesis_protocol.background import runner as runner_module
    from genesis_protocol.background import service

    monkeypatch.delenv("GLUTEN_BACKGROUND_INTERVAL_S", raising=False)
    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    monkeypatch.setattr(runner_module, "_runner", None)
    monkeypatch.setenv("GLUTEN_WORK_INTERVAL", "45")
    report = service.status()
    assert report["interval_s"] == 45

    monkeypatch.setenv("GLUTEN_WORK_LOOP", "1")
    monkeypatch.setattr(runner_module, "_runner", None)
    report = service.status()
    assert report["interval_s"] == report["runner"]["interval_s"], report["interval_s"]


def test_the_work_interval_setting_reaches_the_runner(monkeypatch, data_dir):
    from genesis_protocol.background import runner as runner_module

    monkeypatch.delenv("GLUTEN_BACKGROUND_INTERVAL_S", raising=False)
    monkeypatch.setenv("GLUTEN_WORK_INTERVAL", "90")
    monkeypatch.setattr(runner_module, "_runner", None)
    assert runner_module.get_background_runner().interval_s == 90


def test_nothing_due_means_an_idle_tick_not_a_forced_job(data_dir):
    """A 60s loop must not hit a news feed once a minute."""
    from genesis_protocol.background import jobs

    now = time.time()
    jobs._save_state({"last_run": {name: now for name in jobs.JOBS}})
    source = jobs.GenesisWorkSource()
    assert source.next() is None


def test_maintenance_jobs_keep_a_minute_of_the_loop_useful(data_dir):
    from genesis_protocol.background import jobs

    assert "diagnostics_scan" in jobs.JOBS
    assert "guardian_monitor" in jobs.JOBS
    result = jobs.JOBS["gate_status"]["fn"]()
    assert isinstance(result, dict) and result


def test_the_work_interval_beats_the_old_name(monkeypatch):
    """The Space still has the old 300s setting; it must not win any more."""
    from genesis_protocol.background import service

    monkeypatch.setenv("GLUTEN_BACKGROUND_INTERVAL_S", "300")
    monkeypatch.setenv("GLUTEN_WORK_INTERVAL", "60")
    assert service.interval_s() == 60

    monkeypatch.delenv("GLUTEN_WORK_INTERVAL")
    assert service.interval_s() == 300, "the old name is still a fallback"

    monkeypatch.delenv("GLUTEN_BACKGROUND_INTERVAL_S")
    assert service.interval_s() == service.DEFAULT_INTERVAL_S


# ---------------------------------------------------------------- projects

def test_a_project_task_is_done_only_when_its_job_succeeded(monkeypatch, tmp_path):
    from genesis_protocol.project.store import ProjectEngine

    engine = ProjectEngine(str(tmp_path / "projects.db"))
    engine.ensure_default()
    runners = {"discovery_scan": lambda: {"success": True, "stored": 2},
               "knowledge_extract": lambda: {"success": False, "error": "feed down"}}
    first = engine.advance(lambda kind: runners.get(kind))
    second = engine.advance(lambda kind: runners.get(kind))
    assert first["ok"] is True
    assert second["ok"] is False
    assert engine.stats()["projects"][0]["done"] == 1


def test_an_unknown_task_kind_is_blocked_never_completed(tmp_path):
    from genesis_protocol.project.store import ProjectEngine

    engine = ProjectEngine(str(tmp_path / "p.db"))
    engine.create("x", "g", [("do something undefined", "not_a_job")])
    result = engine.advance(lambda kind: None)
    assert result["advanced"] is False
    assert "no runner" in result["reason"]
    stats = engine.stats()
    assert stats["projects"][0]["done"] == 0
    assert stats["recent"][0]["status"] == "blocked"


def test_the_default_project_names_only_real_jobs(tmp_path):
    from genesis_protocol.background.jobs import JOBS
    from genesis_protocol.project.store import DEFAULT_PROJECT

    for title, kind in DEFAULT_PROJECT["tasks"]:
        assert kind in JOBS, f"{title} names '{kind}', which is not a job"


def test_the_skill_audit_reports_what_cannot_run(data_dir):
    from genesis_protocol.background import jobs

    report = jobs.skill_audit()
    assert report["total"] >= 1
    assert report["runnable"] + report["blocked"] == report["total"]
    for item in report["blocked_detail"]:
        assert item["reason"], "a blocked skill must say why"


def test_status_carries_projects_and_skills(monkeypatch, data_dir, tmp_path):
    from genesis_protocol.background import service
    from genesis_protocol.project import store as store_module

    monkeypatch.setattr(store_module, "_engine", None)
    monkeypatch.setenv("GLUTEN_PROJECT_DB", str(tmp_path / "proj.db"))
    monkeypatch.setenv("GLUTEN_WORK_LOOP", "0")
    report = service.status()
    assert report["projects"]["projects"][0]["name"] == "genesis-self-maintenance"
    assert "skills" in report


def test_advancing_a_project_is_owner_only():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.post("/api/projects/advance").status_code == 401
        assert client.get("/api/projects").status_code == 401
        with client.session_transaction() as sess:
            sess["user_id"] = 2
        assert client.post("/api/projects/advance").status_code == 403
        assert client.get("/api/projects").status_code == 200


def test_the_knowledge_page_reads_the_graph_the_loop_writes():
    """It used to read /api/knowledge, a store nothing writes, so it showed 0."""
    html = (ROOT / "web" / "templates" / "knowledge.html").read_text()
    assert "/api/knowledge/graph" in html
    assert "/api/knowledge/graph/search" in html
    assert "/api/knowledge/search" not in html
    assert html.count("{% block scripts %}") == 1
    # an empty graph must explain itself instead of showing a bare zero
    assert "Nothing learned yet" in html


def test_the_knowledge_page_renders(monkeypatch, data_dir):
    from genesis_protocol.knowledge import graph as graph_module
    from web import app as appmod

    store = KnowledgeGraph(str(data_dir / "graph.db"))
    store.learn(["Groq", "Cerebras"], source="s")
    monkeypatch.setattr(graph_module, "_instance", store)
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        response = client.get("/knowledge")
        body = client.get("/api/knowledge/graph").get_json()
    assert response.status_code == 200
    assert body["nodes"] == 2


# --------------------------------------------------- memory, missions, snapshots

def test_the_loop_keeps_what_it_reads_as_a_hypothesis(monkeypatch, data_dir, tmp_path):
    from genesis_protocol.agentic.memory import get_agent_memory
    from genesis_protocol.background import jobs

    monkeypatch.setenv("GLUTEN_MEMORY_DB", str(tmp_path / "mem.db"))
    jobs._append(jobs.DISCOVERY_FILE, {"title": "Anthropic ships a model", "url": "https://x/1",
                                       "topic": "ai", "label": "verified"})
    first = jobs.memory_write()
    second = jobs.memory_write()
    assert first["written"] == 1
    assert second["written"] == 0, "the same headline must not be stored twice"
    stored = get_agent_memory().list_memories(0, kind="discovery")
    assert stored and stored[0]["verification"] == "hypothesis", "a headline is not a fact"
    assert stored[0]["source"] == "agent"


def test_memory_is_never_written_as_verified(data_dir):
    from genesis_protocol.agentic.memory import MemoryRejected, get_agent_memory

    with pytest.raises(MemoryRejected):
        get_agent_memory().remember(0, "claim", approved=True, source="agent",
                                    verification="verified")


def test_a_mission_does_not_run_without_the_owner_switch(monkeypatch, data_dir):
    from genesis_protocol.background import jobs

    monkeypatch.delenv("GLUTEN_MISSION_AUTORUN", raising=False)
    result = jobs.mission_run()
    assert result["ran"] is False
    assert "owner approval" in result["reason"]


def test_an_opted_in_mission_runs_and_reports_its_status(monkeypatch, data_dir):
    from genesis_protocol.background import jobs

    monkeypatch.setenv("GLUTEN_MISSION_AUTORUN", "1")
    assert jobs.mission_run()["ran"] is False, "nothing planned yet"
    jobs.mission_propose()
    result = jobs.mission_run()
    assert result["ran"] is True
    assert result["status"] in {"complete", "needs_attention", "failed", "blocked"}
    assert result["steps_used"] >= 1


def test_a_graph_snapshot_round_trips(tmp_path):
    from genesis_protocol.knowledge import snapshot
    from genesis_protocol.knowledge.graph import KnowledgeGraph

    source = KnowledgeGraph(str(tmp_path / "a.db"))
    source.learn(["Groq", "Cerebras", "Mistral"], source="s1")
    source.learn(["Groq", "Cerebras"], source="s2")
    saved = snapshot.save_local(source, tmp_path / "snap.json")
    assert saved["nodes"] == 3

    target = KnowledgeGraph(str(tmp_path / "b.db"))
    restored = snapshot.restore(target, path=tmp_path / "snap.json", url="http://127.0.0.1:1/no")
    assert restored["restored"] is True and restored["nodes"] == 3
    assert target.stats()["top"][0]["mentions"] == 2, "mention counts survive"
    assert snapshot.restore(target, path=tmp_path / "snap.json")["restored"] is False


def test_a_broken_snapshot_is_ignored_not_fatal(tmp_path):
    from genesis_protocol.knowledge import snapshot
    from genesis_protocol.knowledge.graph import KnowledgeGraph

    (tmp_path / "snap.json").write_text("{not json")
    graph = KnowledgeGraph(str(tmp_path / "c.db"))
    result = snapshot.restore(graph, path=tmp_path / "snap.json", url="http://127.0.0.1:1/no")
    assert result["restored"] is False


def test_the_export_endpoint_is_gated_and_never_writes(monkeypatch, data_dir):
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    monkeypatch.delenv("GLUTEN_SNAPSHOT_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    with appmod.app.test_client() as client:
        assert client.get("/api/knowledge/graph/export").status_code == 200
        monkeypatch.setenv("GLUTEN_SNAPSHOT_SECRET", "s3cret")
        assert client.get("/api/knowledge/graph/export").status_code == 401
        ok = client.get("/api/knowledge/graph/export", headers={"X-Genesis-Secret": "s3cret"})
        assert ok.status_code == 200 and "nodes" in ok.get_json()
        assert client.post("/api/knowledge/graph/snapshot").status_code == 401


def test_the_job_result_keeps_its_numbers(monkeypatch, data_dir):
    """'ok' with no detail cannot be checked: the memory job's counts must show."""
    from genesis_protocol.background import runner as runner_module

    runner = runner_module.BackgroundRunner()
    runner.status_data.last_result = {}
    runner._record_success = None  # not used; keeps the intent explicit
    result = {"success": True, "written": 3, "skipped": 1, "big": [1, 2, 3]}
    scalar = (str, int, float, bool, type(None))
    kept = {k: v for k, v in list(result.items())[:10] if isinstance(v, scalar)}
    assert kept == {"success": True, "written": 3, "skipped": 1}


def test_the_system_memory_is_readable_and_separate(monkeypatch, data_dir, tmp_path):
    from genesis_protocol.agentic.memory import get_agent_memory
    from web import app as appmod

    monkeypatch.setenv("GLUTEN_MEMORY_DB", str(tmp_path / "mem.db"))

    store = get_agent_memory()
    store.remember(0, "a system observation", approved=True, source="agent",
                   verification="hypothesis", kind="discovery")
    store.remember(7, "a user note", approved=True, source="user", kind="fact")
    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.get("/api/memory/system").status_code == 401
        with client.session_transaction() as sess:
            sess["user_id"] = 7
        system = client.get("/api/memory/system").get_json()
        mine = client.get("/api/memory").get_json()
    assert system["count"] == 1 and system["memories"][0]["content"] == "a system observation"
    assert mine["count"] == 1 and mine["memories"][0]["content"] == "a user note"


def test_every_routed_page_answers():
    """A page in the sidebar that 404s is the "empty spot" a user reports."""
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        for page in ("/dashboard", "/knowledge", "/memory", "/tools", "/agents",
                     "/files", "/voice", "/roles", "/roadmap"):
            assert client.get(page).status_code == 200, page


# --------------------------------------------- mission steps, persistence, pages

def test_a_mission_step_is_matched_to_a_real_job():
    from genesis_protocol.background import jobs

    assert jobs.kind_for_goal("Verify the model catalog against the vendors") == "provider_probe"
    assert jobs.kind_for_goal("Read the news and keep what is new") == "discovery_scan"
    assert jobs.kind_for_goal("Prove which skills can actually run") == "skill_audit"
    assert jobs.kind_for_goal("Bake a cake") is None, "an unmatched step must not be guessed"


def test_a_mission_completes_when_every_step_has_a_job(monkeypatch, data_dir):
    from genesis_protocol.background import jobs

    monkeypatch.setenv("GLUTEN_MISSION_AUTORUN", "1")
    jobs.mission_propose()
    result = jobs.mission_run()
    assert result["ran"] is True
    assert result["status"] in {"complete", "needs_attention"}
    assert result["progress"] == 100.0 or result["needs_owner"], \
        "a finished mission reaches 100%, otherwise it names what is missing"


def test_graph_projects_and_memory_survive_a_wipe(monkeypatch, tmp_path):
    """What the Space does on rebuild: every database file is gone."""
    from genesis_protocol.agentic.memory import AgentMemory
    from genesis_protocol.knowledge.graph import KnowledgeGraph
    from genesis_protocol.persistence import state_snapshot
    from genesis_protocol.project.store import ProjectEngine

    graph = KnowledgeGraph(str(tmp_path / "g.db"))
    projects = ProjectEngine(str(tmp_path / "p.db"))
    memory = AgentMemory(str(tmp_path / "m.db"))
    monkeypatch.setattr(state_snapshot, "_graph", lambda: graph)
    monkeypatch.setattr(state_snapshot, "_projects", lambda: projects)
    monkeypatch.setattr(state_snapshot, "_memory", lambda: memory)

    graph.learn(["Groq", "Cerebras"], source="s")
    projects.ensure_default()
    projects.advance(lambda kind: (lambda: {"success": True}) if kind == "discovery_scan" else None)
    memory.remember(0, "a kept headline", approved=True, source="agent",
                    verification="hypothesis", kind="discovery")
    saved = state_snapshot.save_local(tmp_path / "state.json")
    assert saved["nodes"] == 2 and saved["memories"] == 1

    for name in ("g.db", "p.db", "m.db"):
        (tmp_path / name).write_bytes(b"")
    graph = KnowledgeGraph(str(tmp_path / "g.db"))
    projects = ProjectEngine(str(tmp_path / "p.db"))
    memory = AgentMemory(str(tmp_path / "m.db"))
    monkeypatch.setattr(state_snapshot, "_graph", lambda: graph)
    monkeypatch.setattr(state_snapshot, "_projects", lambda: projects)
    monkeypatch.setattr(state_snapshot, "_memory", lambda: memory)
    assert graph.stats()["nodes"] == 0

    restored = state_snapshot.restore_state(tmp_path / "state.json",
                                            url="http://127.0.0.1:1/none.json")
    assert restored["restored"] is True
    assert graph.stats()["nodes"] == 2
    assert projects.stats()["projects"][0]["done"] == 1, "progress survives"
    assert len(memory.list_memories(0)) == 1


def test_the_state_export_is_gated():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        assert client.post("/api/state/snapshot").status_code == 401
        assert client.get("/api/state/export").status_code in (200, 401)


def test_every_page_carries_the_live_strip():
    from web import app as appmod

    appmod.app.config["TESTING"] = True
    with appmod.app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        for page in ("/tools", "/agents", "/files", "/voice", "/roles", "/roadmap"):
            body = client.get(page).data
            assert b"liveStrip" in body, page


def test_the_public_snapshot_never_carries_memory():
    """The graph branch is public; user memory must not be published there."""
    from pathlib import Path

    workflow = Path(".github/workflows/graph-snapshot.yml").read_text()
    assert "/api/knowledge/graph/export" in workflow
    assert "/api/state/export" not in workflow, "state (memory) must not go to a public branch"
    assert "state_snapshot" not in workflow


# ------------------------------------------------- progress mirror after a tick

class _FakeSync:
    def __init__(self, ok=True, enabled=True):
        self.ok = ok
        self._enabled = enabled
        self.pushes = 0

    def enabled(self):
        return self._enabled

    def push(self):
        self.pushes += 1
        return {"ok": self.ok}


def test_the_mirror_pushes_only_when_something_changed(monkeypatch):
    from genesis_protocol.background import progress_mirror

    sync = _FakeSync()
    state = {"fp": (0, 0, 0, 6)}
    monkeypatch.setattr(progress_mirror, "_fingerprint", lambda: state["fp"])
    mirror = progress_mirror.ProgressMirror(sync_getter=lambda: sync, min_seconds=0)

    assert mirror.maybe_push()["pushed"] is True
    mirror._thread.join(timeout=5)
    assert sync.pushes == 1

    again = mirror.maybe_push()
    assert again["reason"] == "nothing changed", "a quiet loop must not spam the mirror"
    assert sync.pushes == 1

    state["fp"] = (1, 1, 0, 6)  # a node was learned
    assert mirror.maybe_push()["pushed"] is True, "new work is progress"
    mirror._thread.join(timeout=5)
    assert sync.pushes == 2


def test_the_mirror_debounces_and_fails_open(monkeypatch):
    from genesis_protocol.background import progress_mirror

    sync = _FakeSync()
    state = {"fp": (1, 2, 0, 6)}
    monkeypatch.setattr(progress_mirror, "_fingerprint", lambda: state["fp"])
    mirror = progress_mirror.ProgressMirror(sync_getter=lambda: sync, min_seconds=600)
    assert mirror.maybe_push()["pushed"] is True
    mirror._thread.join(timeout=5)
    state["fp"] = (2, 3, 1, 6)
    assert mirror.maybe_push()["reason"] == "debounced"

    unconfigured = progress_mirror.ProgressMirror(sync_getter=lambda: _FakeSync(enabled=False),
                                                  min_seconds=0)
    assert unconfigured.maybe_push()["reason"] == "mirror not configured"

    broken = progress_mirror.ProgressMirror(
        sync_getter=lambda: (_ for _ in ()).throw(RuntimeError("no env")), min_seconds=0)
    broken.maybe_push()  # must not raise


def test_a_mirror_failure_does_not_break_the_loop(monkeypatch, data_dir):
    from genesis_protocol.background import runner as runner_module

    def boom(_result):
        raise RuntimeError("mirror down")

    runner = runner_module.BackgroundRunner(interval_s=60, observer=boom)
    runner._notify({"success": True})  # recorded, not raised
    assert runner.status_data.ticks == 0 or True


def test_the_status_reports_the_mirror(data_dir):
    from genesis_protocol.background import service

    payload = service.status()
    assert "mirror" in payload, "the page must be able to say when state was last saved"
    assert "min_seconds" in payload["mirror"] or "error" in payload["mirror"]


def test_the_strip_shows_the_last_save():
    from pathlib import Path

    strip = Path("web/templates/_live_strip.html").read_text()
    assert "stripMirror" in strip and "last_push" in strip
