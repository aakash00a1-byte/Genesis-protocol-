"""Owner commands in plain language — "ye karo", not "/do ye karo".

The owner talks. This turns one sentence into the same intent a slash command
carries, and returns ``None`` for everything else so ordinary chat still reaches
the agent. Stdlib-only, like the rest of this package, so the harness can import
it without the app.

Deliberate limits, all of them about not acting on a guess:

* A bare "haan" or "theek hai" is **not** an approval. Approval is the merge
  gate; it stays an explicit act, and an approve intent is parked for the
  harness exactly as ``/approve`` is, never applied here.
* Only the owner is interpreted. A stranger's "isko merge karo" is chat, and
  the caller decides who counts as the owner.
* Status wording wins over work wording, because "check karo kitne PR hain" is
  a question, not an order to run an agent.
* No message without a work verb becomes an order, so "kya haal hai" is chat.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# How the owner addresses the bot, and the filler that starts a spoken order.
# Stripped only from the front, and only once each, so the instruction itself
# keeps its words.
_ADDRESS = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay|achha|accha|arre|are|bhai|bro|sir|genesis|"
    r"gluten|sun|suno|ab|abhi|toh|to|please|plz|pls|zara|thoda)\b[\s,:-]*)+",
    re.IGNORECASE,
)

_NUMBER = re.compile(r"#?(\d{1,5})\b")

_STATUS = (
    re.compile(r"\b(kitne|kitni|kitna|how many)\b[^.?!]*\b(pr|prs|pull requests?|order|orders|tasks?)\b"),
    re.compile(r"\b(open|pending|baaki|bache|bacha)\b[^.?!]*\b(pr|prs|pull requests?|order|orders|kaam|tasks?)\b"),
    re.compile(r"^(status|tasks?|list|queue)\b"),
    re.compile(r"\b(status|list|queue)\b[^.?!]*\b(bata|batao|bta|dikhao|show|de|do)\b"),
    re.compile(r"\b(kya|kaun|kaunsa)\b[^.?!]*\b(chal raha|chal rahi|pending|baaki|bache)\b"),
    re.compile(r"\b(kaam|kaam-kaaj|order|orders|pr|prs|tasks?)\b[^.?!]*\b(pending|baaki|bache|bacha)\b"),
    re.compile(r"\bkaam\s*ka\s*status\b"),
)

# "merge kar do" is an approval, and must be read before the work verbs, which
# would otherwise swallow it as an order.
_APPROVE = re.compile(
    r"\b(approve|apruv|aproove|merge|land)\b[^.?!]*\b(kar|kro|kardo|kariye|kijiye|karo|do|de|dijiye)\b"
    r"|^(approve|apruv|aproove|merge|land)\b"
    r"|\bapprove\s*#?\d"
    r"|\bmerge\s*#?\d",
)

_REJECT = re.compile(
    r"\b(reject|rejct|close|band)\b[^.?!]*\b(kar|kro|kardo|kariye|karo|do|de|dijiye)\b"
    r"|\bmat\s*(merge|approve)\b"
    r"|\bmerge\s*mat\b"
    r"|\b(reject|rejct)\s*#?\d",
)

_CANCEL = re.compile(r"\b(cancel|kansal|rok|band|hata)\b[^.?!]*\b(order|kaam|task|kaam)\b|\bcancel\b")

_WORK_VERB = re.compile(
    r"\b("
    r"kar\s*do|kardo|karo|kro|kariye|kijiye|kijie|"
    r"banao|bana\s*do|banado|bana|"
    r"hatao|hata\s*do|hatado|hata|"
    r"badlo|badal\s*do|badaldo|badal|"
    r"fix|add|update|change|implement|refactor|write|likho|likh\s*do|"
    r"remove|delete|deploy|improve|sudharo|theek\s*karo|thik\s*karo|"
    r"verify|test\s*likho|check\s*karo|banao|likh"
    r")\b"
)

# "aisa mat karo" is a complaint, not an order: a negated verb must not start
# an agent conversation. "mat merge karo" is still a reject, and is read first.
_NEGATED_VERB = re.compile(r"\bmat\b[^.?!]*\b(kar|kro|kardo|karo|banao|hatao|badlo|kijiye)\b")


@dataclass(frozen=True)
class OwnerIntent:
    """What the owner meant, in the same shape a slash command produces."""

    verb: str  # do | cancel | tasks | approve | reject
    arg: str = ""
    reason: str = ""

    def as_command(self) -> str:
        """The slash command this intent is equivalent to."""
        return f"/{self.verb}" + (f" {self.arg}" if self.arg else "")


def _clean(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", str(text or "")).strip()
    return _ADDRESS.sub("", collapsed).strip()


def interpret_owner_message(text: str) -> OwnerIntent | None:
    """Read one owner sentence as a command, or return None for plain chat."""
    cleaned = _clean(text)
    if not cleaned:
        return None
    lowered = cleaned.lower()
    number = _NUMBER.search(lowered)
    digits = number.group(1) if number else ""

    if _CANCEL.search(lowered) and not _APPROVE.search(lowered):
        return OwnerIntent("cancel", digits, "cancel wording")
    if _REJECT.search(lowered):
        return OwnerIntent("reject", digits, "reject wording")
    if _APPROVE.search(lowered):
        return OwnerIntent("approve", digits, "approve wording")
    for pattern in _STATUS:
        if pattern.search(lowered):
            return OwnerIntent("tasks", "", "status wording")
    if _WORK_VERB.search(lowered) and not _NEGATED_VERB.search(lowered):
        return OwnerIntent("do", cleaned, "work verb")
    return None
