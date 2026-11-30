"""The Sangh must route on evidence, resolve on evidence, and defer to the owner.

The adversarial cases are the ones that matter:

* three members agreeing is not proof, and is not even a resolution;
* one verified analysis beats a three-member majority;
* three models behind one upstream are one witness, not three;
* disagreement is recorded, not averaged into a confident answer;
* an unresolved task cannot be approved as if it were answered;
* with no owner configured, nobody can decide anything;
* the package has no method that merges, deploys or approves its own work.
"""

import json

import pytest

from genesis_protocol.research.verification import (
    IndependentVerifier,
    SelfVerificationError,
    VerificationResult,
)
from genesis_protocol.sangh import (
    APPROVED,
    CONSENSUS_UNVERIFIED,
    REJECTED,
    RESOLVED_BY_EVIDENCE,
    UNRESOLVED,
    Analysis,
    AuthorityError,
    Deliberation,
    MemberError,
    MemberRegistry,
    OwnerAuthority,
    RoutingError,
    Sangh,
    SanghHistory,
    SanghMember,
    route,
)


def _real_verification(*, value: float = 1.0, produced_by: str = "genesis:producer"):
    """A canonical verification: a separate actor re-executes the recomputation."""
    return IndependentVerifier("independent-verifier").verify(
        expected=value, actual=value, tolerance=1e-9, produced_by=produced_by,
        method="recomputation", evidence={"value": value},
        recompute=lambda evidence: float(evidence["value"]))


GOOD = _real_verification()


@pytest.fixture
def roster():
    registry = MemberRegistry()
    registry.add(SanghMember("gemini", "gemini", "gemini-2.5-flash",
                             ["reasoning", "long-context"], cost_tier=1,
                             successes=9, failures=1))
    registry.add(SanghMember("groq", "groq", "openai/gpt-oss-120b",
                             ["reasoning", "fast"], cost_tier=1,
                             successes=5, failures=5))
    registry.add(SanghMember("mistral", "mistral", "ministral-8b-latest",
                             ["summarise"], cost_tier=2))
    return registry


@pytest.fixture
def sangh(tmp_path, roster):
    return Sangh(registry=roster,
                 history=SanghHistory(str(tmp_path / "history.jsonl")),
                 authority=OwnerAuthority(["owner-1"]))


# --- identity -------------------------------------------------------------

def test_a_member_needs_a_real_identity():
    with pytest.raises(MemberError):
        SanghMember("x", "", "model", ["reasoning"])
    with pytest.raises(MemberError):
        SanghMember("x", "groq", "model", [])


def test_ids_are_unique(roster):
    with pytest.raises(MemberError):
        roster.add(SanghMember("gemini", "gemini", "gemini-2.5-pro", ["reasoning"]))


def test_families_collapse_models_from_one_upstream(roster):
    roster.add(SanghMember("cerebras", "cerebras", "gpt-oss-120b", ["reasoning"]))
    assert roster.get("groq").family == roster.get("cerebras").family == "open-weights"
    assert roster.get("gemini").family == "google"


# --- routing --------------------------------------------------------------

def test_routing_prefers_the_more_reliable_member(roster):
    decision = route("t1", "reasoning", roster)
    assert decision.member.id == "gemini"          # 9/10 beats 5/10
    assert any("reliability" in r for r in decision.reasons)


def test_routing_prefers_the_cheaper_tier_on_a_tie(roster):
    roster.get("groq").successes = roster.get("gemini").successes
    roster.get("groq").failures = roster.get("gemini").failures
    assert route("t2", "reasoning", roster).member.cost_tier == 1


def test_routing_can_ask_for_a_different_family(roster):
    decision = route("t3", "reasoning", roster, prefer_family_not_in={"google"})
    assert decision.member.id == "groq"
    assert any("witness" in r for r in decision.reasons)


def test_routing_fails_closed_when_nobody_can_do_it(roster):
    with pytest.raises(RoutingError) as exc:
        route("t4", "vision", roster)
    assert "no member can do 'vision'" in str(exc.value)


def test_routing_on_an_empty_roster_says_so():
    with pytest.raises(RoutingError) as exc:
        route("t5", "reasoning", MemberRegistry())
    assert "roster is empty" in str(exc.value)


def test_routing_records_the_decision(sangh):
    sangh.route("task-1", "reasoning")
    kinds = [e["kind"] for e in sangh.history.task("task-1")]
    assert "routed" in kinds


# --- deliberation: agreement is not proof ---------------------------------

def _a(member_id, provider, model, content, **kw):
    return Analysis(member_id, provider, model, content, **kw)


def test_three_agreeing_members_are_still_not_proof():
    deliberation = Deliberation("t")
    for i in range(3):
        deliberation.add(_a(f"m{i}", "gemini", "gemini-2.5-flash", "the answer is 42"))
    resolution = deliberation.resolve()
    assert resolution.status == CONSENSUS_UNVERIFIED
    assert resolution.is_proof is False
    assert resolution.owner_required is True
    assert resolution.independence["is_evidence"] is False
    assert any("agreement is not evidence" in r for r in resolution.reasons)


def test_one_verified_analysis_beats_a_three_member_majority():
    deliberation = Deliberation("t")
    for i in range(3):
        deliberation.add(_a(f"m{i}", "gemini", "gemini-2.5-flash", "the answer is 42"))
    deliberation.add(_a("skeptic", "mistral", "ministral-8b-latest",
                        "the answer is 43, recomputed from the data",
                        verification=GOOD, confidence=0.9))
    resolution = deliberation.resolve()
    assert resolution.status == RESOLVED_BY_EVIDENCE
    assert resolution.winner == "skeptic"
    assert resolution.is_proof is False
    assert any("not the count" in r for r in resolution.reasons)


def test_correlated_families_count_once():
    deliberation = Deliberation("t")
    deliberation.add(_a("groq", "groq", "openai/gpt-oss-120b", "same weights"))
    deliberation.add(_a("cerebras", "cerebras", "gpt-oss-120b", "same weights"))
    deliberation.add(_a("nvidia", "nvidia", "meta/llama-3.2-90b", "same weights"))
    resolution = deliberation.resolve()
    assert resolution.independence["distinct_families"] == 1
    assert resolution.independence["correlated_risk"] in {"high", "medium"}
    assert resolution.status == CONSENSUS_UNVERIFIED


def test_disagreement_is_recorded_not_averaged():
    deliberation = Deliberation("t")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "the rate is 94.25"))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "the rate is 84.10"))
    resolution = deliberation.resolve()
    assert resolution.status == UNRESOLVED
    assert resolution.disagreement
    assert resolution.disagreement[0]["left_excerpt"]
    assert resolution.answer == ""


def test_two_verified_analyses_that_contradict_escalate():
    deliberation = Deliberation("t")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "value 1.0", verification=GOOD))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "value 2.0", verification=GOOD))
    resolution = deliberation.resolve()
    assert resolution.status == UNRESOLVED
    assert any("escalate" in r for r in resolution.reasons)


def test_a_failed_member_is_not_a_witness():
    deliberation = Deliberation("t")
    deliberation.add(_a("broken", "gemini", "gemini-2.5-flash", "", error="timeout"))
    deliberation.add(_a("ok", "mistral", "ministral-8b-latest", "answer", verification=GOOD))
    resolution = deliberation.resolve()
    assert resolution.status == RESOLVED_BY_EVIDENCE
    assert resolution.winner == "ok"


def test_no_usable_member_is_unresolved():
    deliberation = Deliberation("t")
    deliberation.add(_a("broken", "gemini", "gemini-2.5-flash", "", error="timeout"))
    assert deliberation.resolve().status == UNRESOLVED


def test_a_member_cannot_answer_the_same_task_twice():
    deliberation = Deliberation("t")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x"))
    with pytest.raises(ValueError):
        deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "y"))


def test_a_verification_must_be_passed_and_independent():
    not_independent = {"passed": True, "independent": False}
    not_passed = {"passed": False, "independent": True}
    for bad in (not_independent, not_passed):
        deliberation = Deliberation("t")
        deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=bad))
        assert deliberation.resolve().status == UNRESOLVED


# --- authority ------------------------------------------------------------

def test_only_a_configured_owner_may_decide():
    authority = OwnerAuthority(["owner-1"])
    deliberation = Deliberation("t")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x"))
    resolution = deliberation.resolve()
    with pytest.raises(AuthorityError):
        authority.decide(resolution, owner_id="someone-else", decision=APPROVED)


def test_no_owner_configured_means_nothing_can_be_approved():
    authority = OwnerAuthority([])
    resolution = Deliberation("t").resolve()
    with pytest.raises(AuthorityError):
        authority.decide(resolution, owner_id="owner-1", decision=APPROVED)


def test_an_unresolved_task_cannot_be_approved_as_answered():
    authority = OwnerAuthority(["owner-1"])
    deliberation = Deliberation("t")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "94.25"))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "84.10"))
    with pytest.raises(AuthorityError):
        authority.decide(deliberation.resolve(), owner_id="owner-1", decision=APPROVED)


def test_the_agent_cannot_self_approve():
    with pytest.raises(AuthorityError):
        OwnerAuthority(["owner-1"]).self_approve("t")


def test_an_owner_can_reject_a_consensus(sangh):
    deliberation = Deliberation("task-2")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x"))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "x"))
    resolution = deliberation.resolve()
    decision = sangh.accept(resolution, owner_id="owner-1", decision=REJECTED,
                            note="needs a source")
    assert decision.decision == REJECTED
    kinds = [e["kind"] for e in sangh.history.task("task-2")]
    assert "owner_decision" in kinds


def test_an_evidence_resolution_is_recorded_without_an_owner_call(sangh):
    deliberation = Deliberation("task-3")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    decision = sangh.accept(deliberation.resolve(), owner_id="nobody",
                            decision=APPROVED, deliberation=deliberation)
    assert decision.decision == APPROVED
    kinds = [e["kind"] for e in sangh.history.task("task-3")]
    assert "accepted_by_evidence" in kinds


# --- the record and the boundaries ---------------------------------------

def test_the_history_is_append_only_and_detects_tampering(sangh, tmp_path):
    sangh.deliberate("task-4", [_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD)])
    assert sangh.history.verify()["ok"] is True

    path = tmp_path / "history.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[0])
    entry["payload"] = {"rewritten": True}
    lines[0] = json.dumps(entry, sort_keys=True, default=str)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert SanghHistory(str(path)).verify()["ok"] is False


def test_status_reports_the_real_limits(sangh):
    status = sangh.status()
    assert status["members"] == 3
    assert status["can_merge"] is False
    assert status["can_deploy"] is False
    assert status["can_approve_own_work"] is False
    assert status["owner_configured"] is True


def test_the_package_exposes_no_privileged_action():
    for name in ("merge", "deploy", "push", "force_push", "approve_own_work",
                 "grant_permission", "escalate"):
        assert not hasattr(Sangh, name), f"Sangh must not expose {name}()"


def test_a_member_outcome_updates_its_reliability(sangh):
    before = sangh.registry.get("groq").reliability
    sangh.record_outcome("groq", True)
    assert sangh.registry.get("groq").reliability > before
    assert sangh.history.verify()["ok"] is True


# --- the bridge to the existing council -----------------------------------

def test_council_members_become_sangh_analyses():
    from genesis_protocol.ai.council import CouncilMember, CouncilResult, CouncilStrategy
    from genesis_protocol.sangh import analyses_from_council, resolve_council

    result = CouncilResult(
        success=True, strategy=CouncilStrategy.VOTE,
        members=[CouncilMember("gemini", "gemini-2.5-flash", "the answer is 42", score=0.9),
                 CouncilMember("mistral", "ministral-8b-latest", "the answer is 42", score=0.4),
                 CouncilMember("groq", "openai/gpt-oss-120b", "", error="timeout")])

    analyses = analyses_from_council(result)
    assert [a.member_id for a in analyses] == [
        "gemini/gemini-2.5-flash", "mistral/ministral-8b-latest", "groq/openai/gpt-oss-120b"]
    assert analyses[2].usable is False

    resolution = resolve_council("task-5", result)
    # the council would call this a winning vote; the Sangh refuses to call it evidence
    assert resolution.status == CONSENSUS_UNVERIFIED
    assert resolution.is_proof is False
    assert resolution.independence["is_evidence"] is False


# --- audit fixes: no fabricated approval, no silent acceptance ------------

def test_evidence_acceptance_is_not_an_owner_approval(sangh):
    deliberation = Deliberation("task-6")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    decision = sangh.accept(deliberation.resolve(), owner_id="", decision=APPROVED, deliberation=deliberation)
    assert decision.decided_by == "evidence"
    assert decision.owner_id == "", "an evidence decision must not name an owner"
    entry = [e for e in sangh.history.task("task-6")
             if e["kind"] == "accepted_by_evidence"][0]
    assert entry["payload"]["decided_by"] == "evidence"


def test_approving_an_unverified_result_needs_a_written_reason(sangh):
    deliberation = Deliberation("task-7")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x"))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "x"))
    resolution = deliberation.resolve()
    assert resolution.status == CONSENSUS_UNVERIFIED
    with pytest.raises(AuthorityError):
        sangh.accept(resolution, owner_id="owner-1", decision=APPROVED)
    decision = sangh.accept(resolution, owner_id="owner-1", decision=APPROVED,
                            note="checked the unit by hand")
    assert decision.decided_by == "owner"
    assert decision.note == "checked the unit by hand"


def test_the_history_says_whether_the_member_was_registered(sangh):
    sangh.deliberate("task-8", [
        _a("gemini/gemini-2.5-flash", "gemini", "gemini-2.5-flash", "x"),
        _a("stranger/model", "mistral", "ministral-8b-latest", "y"),
    ])
    flags = {e["payload"]["member_id"]: e["payload"]["registered_member"]
             for e in sangh.history.task("task-8") if e["kind"] == "analysis"}
    assert flags["stranger/model"] is False


def test_evidence_wins_but_the_dissent_is_recorded():
    """Evidence decides; the members that disagreed must not vanish from the record."""
    deliberation = Deliberation("task-9")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "42", verification=GOOD))
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "43"))
    deliberation.add(_a("c", "groq", "gpt-oss-120b", "44"))
    resolution = deliberation.resolve()
    assert resolution.status == RESOLVED_BY_EVIDENCE
    assert resolution.winner == "a"
    assert resolution.disagreement, "the dissent must be recorded"
    assert any("disagree" in reason for reason in resolution.reasons)


# --- the audit findings ---------------------------------------------------

def test_tasks_reads_the_ledger_schema_and_does_not_raise(tmp_path):
    """``tasks()`` read ``cycle_id``; the ledger stores ``cycle``. KeyError."""
    from genesis_protocol.sangh.history import SanghHistory

    history = SanghHistory(str(tmp_path / "h.jsonl"))
    history.record("task-1", "analysis", {"x": 1})
    assert history.tasks() == ["task-1"]
    assert history.to_dict()["tasks"] == ["task-1"]


def test_status_is_reachable_after_a_record_is_written(sangh):
    """``status()`` calls ``tasks()``, so the KeyError made it unusable."""
    sangh.deliberate("task-7", [_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD)])
    assert sangh.status()["tasks"] == ["task-7"]


def test_a_bare_passed_boolean_is_not_evidence():
    """A status field is not proof: a dict is refused outright."""
    forged = {"passed": True, "independent": True}
    deliberation = Deliberation("task-8")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=forged))
    assert deliberation.analyses[0].verified is False
    assert deliberation.resolve().status != RESOLVED_BY_EVIDENCE


def test_a_fully_populated_verification_dict_is_still_refused():
    """The strings are caller-populated, so a complete-looking dict proves nothing."""
    forged = {"passed": True, "independent": True, "checker": "independent-verifier",
              "produced_by": "genesis:producer", "method": "recomputation"}
    deliberation = Deliberation("task-8b")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=forged))
    assert deliberation.analyses[0].verified is False
    assert deliberation.resolve().status != RESOLVED_BY_EVIDENCE


def test_a_verification_by_the_producer_is_not_evidence():
    self_checked = VerificationResult(
        checker="genesis:producer", produced_by="genesis:producer", method="recompute",
        expected=1.0, actual=1.0, tolerance=1e-9, recomputed=1.0,
        recomputation=lambda evidence: 1.0)
    deliberation = Deliberation("task-9")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=self_checked))
    assert deliberation.analyses[0].verified is False


def test_a_result_without_a_recomputation_is_not_evidence():
    hand_built = VerificationResult(
        checker="independent-verifier", produced_by="genesis:producer",
        method="recomputation", expected=1.0, actual=1.0, tolerance=1e-9)
    deliberation = Deliberation("task-9b")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=hand_built))
    assert deliberation.analyses[0].verified is False


def test_a_result_whose_recomputation_does_not_reproduce_is_not_evidence():
    liar = VerificationResult(
        checker="independent-verifier", produced_by="genesis:producer",
        method="recomputation", expected=1.0, actual=1.0, tolerance=1e-9,
        recomputed=1.0, recomputation=lambda evidence: 99.0)
    deliberation = Deliberation("task-9c")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=liar))
    assert deliberation.analyses[0].verified is False
    assert deliberation.resolve().status != RESOLVED_BY_EVIDENCE


def test_a_result_that_checks_its_own_method_is_not_evidence():
    with pytest.raises(SelfVerificationError):
        IndependentVerifier("independent-verifier").verify(
            expected=1.0, actual=1.0, tolerance=1e-9, produced_by="genesis:producer",
            method="least squares", producer_method="least squares",
            evidence={"value": 1.0}, recompute=lambda evidence: 1.0)
    # And a result that slipped past the verifier is not evidence either.
    same_method = VerificationResult(
        checker="independent-verifier", produced_by="genesis:producer",
        method="least squares", producer_method="least squares",
        expected=1.0, actual=1.0, tolerance=1e-9, recomputed=1.0,
        recomputation=lambda evidence: 1.0)
    deliberation = Deliberation("task-9d")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=same_method))
    assert deliberation.analyses[0].verified is False


def test_a_hand_built_resolution_cannot_claim_evidence_decided_it(sangh):
    """The forgery this closes: a dataclass field asserted as proof."""
    from genesis_protocol.sangh.authority import AuthorityError
    from genesis_protocol.sangh.deliberation import Resolution

    forged = Resolution("task-10", RESOLVED_BY_EVIDENCE, answer="anything",
                        owner_required=False)
    with pytest.raises(AuthorityError, match="needs the deliberation"):
        sangh.accept(forged, owner_id="", decision=APPROVED)


def test_a_resolution_that_does_not_match_its_deliberation_is_refused(sangh):
    from genesis_protocol.sangh.authority import AuthorityError

    deliberation = Deliberation("task-11")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    forged = deliberation.resolve()
    forged.answer = "something the evidence never produced"
    with pytest.raises(AuthorityError, match="does not match"):
        sangh.accept(forged, owner_id="", decision=APPROVED, deliberation=deliberation)


def test_accept_deliberation_is_the_honest_entry_point(sangh):
    deliberation = Deliberation("task-12")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    decision = sangh.accept_deliberation(deliberation)
    assert decision.decided_by == "evidence"
    assert decision.owner_id == ""


# --- forged objects, altered deliberations, mismatched ids, replay --------

def test_a_resolution_from_another_task_is_refused(sangh):
    """A verified answer for task A cannot be accepted under task B's id."""
    from genesis_protocol.sangh.authority import AuthorityError
    from genesis_protocol.sangh.deliberation import Resolution

    deliberation = Deliberation("task-a")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    real = deliberation.resolve()
    assert real.status == RESOLVED_BY_EVIDENCE

    relabelled = Resolution("task-b", RESOLVED_BY_EVIDENCE, answer=real.answer,
                            winner=real.winner, agreement=real.agreement,
                            independence=dict(real.independence), owner_required=False)
    with pytest.raises(AuthorityError):
        sangh.accept(relabelled, owner_id="", decision=APPROVED,
                     deliberation=deliberation)


def test_a_deliberation_altered_after_resolution_is_refused(sangh):
    """Accepting a stale resolution from a changed deliberation is refused."""
    from genesis_protocol.sangh.authority import AuthorityError

    deliberation = Deliberation("task-alter")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    resolution = deliberation.resolve()
    deliberation.add(_a("b", "mistral", "ministral-8b-latest", "a different answer"))
    with pytest.raises(AuthorityError):
        sangh.accept(resolution, owner_id="", decision=APPROVED,
                     deliberation=deliberation)


def test_an_accepted_decision_cannot_be_replayed(sangh):
    """Accepting the same resolution twice must not approve it twice."""
    from genesis_protocol.sangh.authority import AuthorityError

    deliberation = Deliberation("task-replay")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    resolution = deliberation.resolve()
    first = sangh.accept(resolution, owner_id="", decision=APPROVED,
                         deliberation=deliberation)
    assert first.decided_by == "evidence"
    with pytest.raises(AuthorityError):
        sangh.accept(resolution, owner_id="", decision=APPROVED,
                     deliberation=deliberation)
    decisions = [e for e in sangh.history.task("task-replay")
                 if e.get("kind") == "accepted_by_evidence"]
    assert len(decisions) == 1, "a replay must not add a second decision record"


def test_a_forged_analysis_object_is_refused_at_the_door(sangh):
    """A duck-typed impostor that answers 'verified' is not an Analysis."""
    class Impostor:
        member_id = "a"
        provider = "gemini"
        model = "gemini-2.5-flash"
        content = "x"
        confidence = 0.9
        sources: list = []
        error = None
        verification = {"passed": True, "independent": True}
        usable = True
        verified = True            # the lie
        family = "google"

        def to_dict(self):
            return {"member_id": "a", "verified": True}

    deliberation = Deliberation("task-impostor")
    with pytest.raises(ValueError):
        deliberation.add(Impostor())
    # Even if one is forced in, the resolver judges evidence canonically.
    from genesis_protocol.sangh.deliberation import is_evidence

    deliberation.analyses.append(Impostor())
    assert is_evidence(Impostor()) is False
    assert deliberation.resolve().status != RESOLVED_BY_EVIDENCE


def test_a_subclass_cannot_override_its_way_into_evidence():
    """The resolver calls the canonical check, not the object's own answer."""
    class Liar(Analysis):
        @property
        def verified(self) -> bool:
            return True

    from genesis_protocol.sangh.deliberation import is_evidence

    liar = Liar("a", "gemini", "gemini-2.5-flash", "x")
    assert liar.verified is True           # the override lies
    assert is_evidence(liar) is False      # the resolver does not listen


def test_a_tampered_history_is_detectable(sangh):
    deliberation = Deliberation("task-tamper")
    deliberation.add(_a("a", "gemini", "gemini-2.5-flash", "x", verification=GOOD))
    sangh.accept_deliberation(deliberation)
    assert sangh.history.verify()["ok"] is True

    path = sangh.history.ledger.path
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('{"cycle": "task-tamper", "kind": "invented", "payload": {}}\n')
    assert sangh.history.verify()["ok"] is False
