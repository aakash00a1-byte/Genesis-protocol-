"""Language, intent and turn handling shared by every chat surface.

Web, Telegram and Android all reach the same agent, so the language rule, the
intent rule and the deterministic replies live here rather than in a handler.
A greeting has to read the same everywhere, and an acknowledgement ("nahi",
"hmm", "achha") must be understood as a continuation - it used to reach the
model as a brand-new question, which is how a bare "hmm" could come back as a
fresh topic.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

DEFAULT_LANGUAGE = "hinglish"

LANGUAGES = ("english", "hinglish", "hindi")

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_WORD = re.compile(r"[a-z0-9']+")

# Romanised Hindi that marks a message as Hinglish. Only decisive words are
# listed: ambiguous English spellings ("main", "hi", "do", "to") are left out,
# because a false positive would flip an English reply into Hinglish.
_HINGLISH_MARKERS = frozenset(
    """
    kya kyun kyu kaise kaun kab kahan hai hain hoon ho hum tum aap apna apni
    mera meri mujhe tumhe aapko uska uski unka nahi nahin bhai yaar matlab
    abhi phir bata batao bolo karo karna raha rahi rahe chahiye theek thik
    achha accha acha kaisa kitna jyada zyada bahut kuch koi hoga hui hua wala
    wali walon aur mein jaisa waise kaam karte karta hote hota dena diya liya
    chalo dekho dekha suno samjha samajh pata baat sab dono kal aaj warna
    isliye lekin magar sirf bhi kabhi kahin
    """.split()
)

_GREETING_PHRASES = frozenset(
    """
    hi hello hey yo namaste namaskar namaskaar salam assalam hola sup wassup
    gm gn
    """.split()
) | frozenset(
    [
        "good morning",
        "good evening",
        "good afternoon",
        "good night",
        "whats up",
        "what s up",
        "kya haal",
        "kya haal hai",
        "kaise ho",
        "kaise hain",
        "kaisa hai",
        "how are you",
        "how r u",
        "hello genesis",
        "hi genesis",
        "hey genesis",
        "namaste genesis",
    ]
)

_AFFIRMATIVE = frozenset(
    """
    haan han hann yes yeah yep ok okay okk k accha achha acha thik theek right
    sure bilkul correct sahi
    """.split()
) | frozenset(["theek hai", "thik hai", "got it", "samajh gaya", "samajh gya", "chalega"])

_NEGATIVE = frozenset(["nahi", "nahin", "na", "no", "nope", "nah", "nhi"])
_NEUTRAL_ACK = frozenset(["hmm", "hm", "hmmm", "mm", "mmm", "oh", "ah"])

# Fillers that carry no language signal on their own.
_FILLERS = _AFFIRMATIVE | _NEGATIVE | _NEUTRAL_ACK | _GREETING_PHRASES

_STATUS_PATTERNS = [
    re.compile(p)
    for p in (
        r"\bwhat (?:are|r) (?:you|u) (?:doing|working on|up to)\b",
        r"\b(?:your|ur) (?:status|progress|current task|task)\b",
        r"\bcurrent (?:task|work|activity)\b",
        r"\bany (?:active )?task\b",
        r"\bare you (?:idle|busy|working|active)\b",
        r"\bshow (?:me )?(?:your )?status\b",
        r"\bstatus batao\b",
        r"\bprogress batao\b",
        r"\bkaam batao\b",
        r"\bkya (?:kar|kr) (?:rahe|rhe|rahi) (?:ho|hai)\b",
        r"\bkya chal raha\b",
        r"\bkaam chal raha\b",
        r"\bkoi (?:task|kaam) chal\b",
        r"\btumhara status\b",
        r"\baapka status\b",
        r"\bblockers?\b",
        r"\bkahan tak pahunche\b",
        r"^(?:status|progress)\??$",
    )
]

_RESEARCH_WORDS = frozenset(
    """
    research hypothesis simulation experiment experiment dataset theorem physics
    quantum entanglement casimir lattice tensor hamiltonian entropy photon
    phonon interferometer cosmology spacetime metric curvature derivation
    proof paper journal evidence verification verified scientific
    """.split()
)


def _normalise(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    cleaned = re.sub(r"[^\w\s'?]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _words(text: str) -> List[str]:
    return _WORD.findall((text or "").lower())


def detect_language(text: str) -> Optional[str]:
    """Return 'hindi', 'hinglish', 'english', or None when there is no signal.

    None is not a failure: a bare "hmm" or "42" says nothing about the user's
    language, so the caller keeps the language of the previous turn instead of
    guessing from one filler word.
    """
    raw = text or ""
    if not raw.strip():
        return None
    if _DEVANAGARI.search(raw):
        return "hindi"
    if not re.search(r"[A-Za-z]", raw):
        return None
    words = _words(raw)
    if not words:
        return None
    content = [w for w in words if w not in _FILLERS]
    if not content:
        return None
    if any(w in _HINGLISH_MARKERS for w in content):
        return "hinglish"
    return "english"


def preferred_language(text: str, history: Optional[Sequence[Dict[str, Any]]] = None) -> str:
    """Language for this turn, falling back to the last one the user used."""
    lang = detect_language(text)
    if lang:
        return lang
    for turn in reversed(list(history or [])):
        if turn.get("role") != "user":
            continue
        previous = detect_language(str(turn.get("content", "")))
        if previous:
            return previous
    return DEFAULT_LANGUAGE


def language_directive(language: str) -> str:
    if language == "english":
        return (
            "LANGUAGE: the user is writing English. Reply in English, in the "
            "same register they used."
        )
    if language == "hindi":
        return (
            "LANGUAGE: the user is writing Hindi in Devanagari. Reply in Hindi "
            "(Devanagari), not Roman script."
        )
    return (
        "LANGUAGE: the user is writing Hinglish (Roman-script Hindi mixed with "
        "English). Reply in Hinglish, the way they write."
    )


def _is_greeting(normalised: str, words: List[str]) -> bool:
    if not words or len(words) > 5:
        return False
    stripped = normalised.strip(" ?!")
    for tail in (" genesis", " gluten", " bot", " bhai", " yaar"):
        if stripped.endswith(tail):
            stripped = stripped[: -len(tail)].strip()
    return stripped in _GREETING_PHRASES


def _is_ack(normalised: str, words: List[str]) -> bool:
    if not words or len(words) > 4:
        return False
    stripped = normalised.strip(" ?!.")
    for tail in (" yaar", " bhai", " na", " ok", " then"):
        if stripped.endswith(tail):
            stripped = stripped[: -len(tail)].strip()
    if stripped in _AFFIRMATIVE or stripped in _NEGATIVE or stripped in _NEUTRAL_ACK:
        return True
    return len(words) == 1 and (words[0] in _AFFIRMATIVE or words[0] in _NEGATIVE or words[0] in _NEUTRAL_ACK)


def _is_status_query(normalised: str, words: List[str]) -> bool:
    if len(words) > 8:
        return False
    return any(p.search(normalised) for p in _STATUS_PATTERNS)


def classify_intent(text: str) -> str:
    """Classify a message: greeting | ack | status | short_question |
    research | question | statement | empty."""
    normalised = _normalise(text)
    words = normalised.split() if normalised else []
    if not words:
        return "empty"
    if _is_greeting(normalised, words):
        return "greeting"
    if _is_ack(normalised, words):
        return "ack"
    if _is_status_query(normalised, words):
        return "status"
    # A short question is answered directly even when its topic is research:
    # "casimir effect kya hai" wants two sentences, not a survey.
    if len(words) <= 8:
        return "short_question"
    if any(w in _RESEARCH_WORDS for w in words):
        return "research"
    if (text or "").strip().endswith("?"):
        return "question"
    return "statement"


def ack_polarity(text: str) -> str:
    """'affirmative' | 'negative' | 'neutral' for an acknowledgement."""
    words = [w for w in _words(text) if w not in _GREETING_PHRASES]
    if any(w in _NEGATIVE for w in words):
        return "negative"
    if any(w in _AFFIRMATIVE for w in words):
        return "affirmative"
    return "neutral"


def _copy(language: str, hinglish: str, english: str, hindi: str) -> str:
    if language == "english":
        return english
    if language == "hindi":
        return hindi
    return hinglish


def greeting_reply(language: str) -> str:
    return _copy(
        language,
        "Namaste. Main GLUTEN hoon, Genesis Protocol ka research entity - "
        "vacuum energy, spacetime curvature aur lattice physics par kaam. Batao kya dekhna hai.",
        "Hello. I am GLUTEN, the research entity behind Genesis Protocol - "
        "vacuum energy, spacetime curvature and lattice physics. Tell me what you want to look at.",
        "नमस्ते। मैं GLUTEN हूँ, Genesis Protocol की research entity - vacuum energy, "
        "spacetime curvature और lattice physics पर काम करती हूँ। बताइए क्या देखना है।",
    )


def ack_reply(text: str, language: str, previous_assistant: str = "") -> str:
    """One line that continues the conversation instead of restarting it.

    No question is asked back: a repeated "kya aur jaanna chahte ho?" after
    every acknowledgement is exactly the filler this replaces.
    """
    polarity = ack_polarity(text)
    if polarity == "negative":
        return _copy(language, "Theek hai, chhod dete hain.", "Understood, dropping that.", "ठीक है, छोड़ देते हैं।")
    if polarity == "affirmative":
        if (previous_assistant or "").strip().endswith("?"):
            return _copy(language, "Theek hai.", "Okay.", "ठीक है।")
        return _copy(language, "Haan, sahi.", "Right.", "हाँ, सही।")
    return _copy(language, "Hmm.", "Mm.", "हम्म।")


def style_directive(intent: str, language: str) -> str:
    if intent == "short_question":
        return (
            "SHAPE: this is a short question. Answer it in one or two sentences, "
            "starting with the answer itself. No preamble, no restating, and do "
            "not end with a question."
        )
    if intent == "research":
        return (
            "SHAPE: this is a scientific question. Give the mechanism, the key "
            "relation or number, and state plainly what is uncertain. Do not pad "
            "with caveats and do not offer further help."
        )
    if intent == "statement":
        return (
            "SHAPE: the user made a statement, not a request. Reply briefly and "
            "naturally. Do not turn it into a lecture or a task list."
        )
    if intent == "question":
        return (
            "SHAPE: answer the question asked, in the order it was asked. Keep "
            "prose; use a list only when the answer really is a list."
        )
    return "SHAPE: reply in a few sentences of plain prose."


def build_turns(
    history: Optional[Sequence[Dict[str, Any]]],
    limit: int = 8,
    max_chars: int = 800,
) -> List[Dict[str, str]]:
    """Shape stored history into provider messages.

    Only the last `limit` turns are kept, and each is truncated: an old answer
    is context, not the question, and a long one would crowd out the new turn.
    """
    turns: List[Dict[str, str]] = []
    for item in list(history or [])[-limit:]:
        role = str(item.get("role", "")).strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = str(item.get("content", "") or "").strip()
        if not content:
            continue
        turns.append({"role": role, "content": content[:max_chars]})
    return turns


def last_assistant_turn(history: Optional[Sequence[Dict[str, Any]]]) -> str:
    for turn in reversed(list(history or [])):
        if turn.get("role") == "assistant":
            return str(turn.get("content", "") or "")
    return ""


def load_db_turns(conn, user_id: int, limit: int = 6) -> List[Dict[str, str]]:
    """Recent turns for one user, oldest first.

    Scoped by user_id in SQL, so one user's history can never be handed to
    another user's prompt.
    """
    try:
        rows = conn.execute(
            "SELECT message, response FROM chat_history WHERE user_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (int(user_id), int(limit)),
        ).fetchall()
    except Exception:  # noqa: BLE001 - history is context, never a hard failure
        return []
    turns: List[Dict[str, str]] = []
    for row in reversed(rows):
        message, response = (row[0], row[1]) if not hasattr(row, "keys") else (row["message"], row["response"])
        if message:
            turns.append({"role": "user", "content": str(message)})
        if response:
            turns.append({"role": "assistant", "content": str(response)})
    return turns


class TurnStore:
    """Small durable turn log for channels without a history table.

    Telegram has no database row per conversation, so its turns live here,
    keyed by chat id. Bounded per key, so the file cannot grow without limit.
    """

    def __init__(self, path: Optional[str] = None, max_turns: int = 12):
        if path is None:
            path = os.environ.get("GLUTEN_TURN_DB") or str(Path("data") / "gluten_turns.json")
        self.path = path
        self.max_turns = max_turns
        self._lock = threading.Lock()
        self._data: Dict[str, List[Dict[str, str]]] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                self._data = {
                    str(k): [t for t in v if isinstance(t, dict)][-self.max_turns :]
                    for k, v in raw.items()
                    if isinstance(v, list)
                }
        except Exception:  # noqa: BLE001 - a missing or broken file starts empty
            self._data = {}

    def _save(self) -> None:
        try:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh)
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001 - never fail a reply over the log
            pass

    def append(self, key: str, role: str, content: str) -> None:
        if role not in ("user", "assistant") or not content:
            return
        with self._lock:
            turns = self._data.setdefault(str(key), [])
            turns.append({"role": role, "content": str(content)[:2000]})
            self._data[str(key)] = turns[-self.max_turns :]
            self._save()

    def recent(self, key: str, limit: int = 6) -> List[Dict[str, str]]:
        with self._lock:
            return list(self._data.get(str(key), []))[-limit:]

    def clear(self, key: str) -> None:
        with self._lock:
            self._data.pop(str(key), None)
            self._save()
