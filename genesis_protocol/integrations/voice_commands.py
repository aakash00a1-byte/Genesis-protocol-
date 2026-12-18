"""Talking to Genesis and ordering it are the same act, so they share a turn.

The owner should not have to type ``/do`` to start work: he says "ye kaam
OpenHands ko do" and it is a work order. He says "approve 245" and it is the
same approval the Telegram ``/approve`` produces - the same queue, the same
merge gate, the same CI requirement. Voice is a transport, never a permission.

Two rules make that safe enough to allow:

* **A command is confirmed before it acts.** Speech recognition mishears, so a
  work order or an approval is read back and needs an explicit "haan". Nothing
  irreversible happens on one utterance.
* **Owner-only means owner-only.** The parser does not decide who is speaking;
  the caller passes ``is_owner`` and a non-owner gets a plain refusal.

This module is stdlib-only and transport-agnostic so the grammar can be tested
without a web server, a microphone, or a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

WORK_ORDER = "work_order"
APPROVE = "approve"
REJECT = "reject"
LIST_ORDERS = "list_orders"
SING = "sing"
HELP = "help"
NONE = "none"

OWNER_ONLY = frozenset({WORK_ORDER, APPROVE, REJECT})


@dataclass(frozen=True)
class Intent:
    kind: str
    arg: str = ""
    needs_confirmation: bool = False

    @property
    def owner_only(self) -> bool:
        return self.kind in OWNER_ONLY


_YES = frozenset({
    "haan", "han", "ha", "haan ji", "hanji", "yes", "yeah", "yep", "yup",
    "confirm", "confirmed", "ok", "okay", "theek hai", "thik hai", "sahi hai",
    "bilkul", "kar do", "kardo", "bhej do", "bhejo", "chalo", "chal",
    "haan kar do", "haan bhej do", "haan approve", "approve kar do",
})

_NO = frozenset({
    "nahi", "nahin", "na", "no", "nope", "cancel", "mat karo", "ruko",
    "ruk jao", "rehne do", "chhodo", "chodo", "band karo", "nahi karo",
})

_APPROVE_RE = re.compile(
    r"\b(?:approve|approved|merge\s*kar(?:o|do|de)?|merge\s*kr)\b", re.IGNORECASE
)
_REJECT_RE = re.compile(
    r"\b(?:reject|rejected|merge\s*mat\s*kar(?:o|do)?|close\s*kar(?:o|do)?)\b",
    re.IGNORECASE,
)
_ORDERS_RE = re.compile(
    r"\b(?:work\s*orders?|tasks?\s*(?:list|dikhao|batao)|mere\s+kaam|kaam\s+kya\s+chal)\b",
    re.IGNORECASE,
)
# A song request is a song noun near a request verb, in either order, with a
# few words between them ("ek geet suna do", "gaana gaa ke sunao", "tum gaana
# gaa sakte ho"). Word-by-word, not one regex: CodeQL flagged the regex form as
# polynomial on long space runs, and a scan over tokens is linear by
# construction and easier to read. "gaana kaisa hai" is still conversation.
_SONG_NOUNS = frozenset({
    "gaana", "gana", "gaane", "geet", "geeth", "song", "songs", "tarana", "taraana",
})
_SONG_VERBS = frozenset({
    "sunao", "sunaao", "suna", "sunna", "sun", "suno",
    "gao", "gaao", "gaa", "ga", "banao", "banake", "banakar", "sing", "singing",
})
_BARE_SONG_VERBS = frozenset({"sing", "singing"})
_SING_AND_PLAY_VERBS = frozenset({"ga", "gaa", "gao", "gaao"})
_HEAR_VERBS = frozenset({"sunao", "sunaao", "suna", "suno"})
_WORD_RE = re.compile(r"[a-z']+")
_SONG_WINDOW = 4


def _song_request(text: str) -> Optional[str]:
    """The tail of a song request, or None when this is not one."""
    words = list(_WORD_RE.finditer(text.lower()))
    nouns = [i for i, w in enumerate(words) if w.group() in _SONG_NOUNS]
    verbs = [i for i, w in enumerate(words) if w.group() in _SONG_VERBS]

    for i in nouns:
        for j in verbs:
            if abs(i - j) <= _SONG_WINDOW:
                return text[max(words[i].end(), words[j].end()):]

    for j in verbs:
        word = words[j].group()
        if word in _BARE_SONG_VERBS:
            return text[words[j].end():]
        # "ga kar sunao" - sing, then let me hear it.
        if word in _SING_AND_PLAY_VERBS:
            for k in verbs:
                if 0 < k - j <= 2 and words[k].group() in _HEAR_VERBS:
                    return text[words[k].end():]
    return None


_HELP_RE = re.compile(
    r"\b(?:kya\s+kya\s+kar\s+sakta|kaunse\s+commands?|commands?\s+kya|"
    r"kaise\s+order\s+du|kaise\s+kaam\s+du|madad\s+chahiye\s+commands)\b",
    re.IGNORECASE,
)

# "openhands ko do", "agent ko bhej do", "gluten se karwa do"
_ROUTE_RE = re.compile(
    r"(?:open\s*hands|openhands|agent|gluten)\s*(?:ko|se)?\s*"
    r"(?:do|de\s*do|dedo|de|bhej\s*do|bhejdo|bhejo|karwa\s*do|karwa\s*de|"
    r"kar\s*do|kardo|kar\s*de|handle\s*kar(?:o|do)?|de\s*do)",
    re.IGNORECASE,
)
# "kaam do ki ...", "task do ki ..."
_TASK_RE = re.compile(
    r"\b(?:kaam|task|kaamkaaj)\s*(?:do|de\s*do|bhej\s*do)\s*(?:ki|that)\b",
    re.IGNORECASE,
)
_KI_RE = re.compile(r"\b(?:ki|that)\b", re.IGNORECASE)
_NUMBER_RE = re.compile(r"#?\s*(\d{1,7})")
_WORD_NUMBERS = {
    "ek": 1, "one": 1, "two": 2, "teen": 3, "three": 3, "chaar": 4,
    "four": 4, "paanch": 5, "five": 5, "chhe": 6, "six": 6, "saat": 7,
    "seven": 7, "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10,
    "ten": 10,
}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _number(text: str) -> Optional[int]:
    match = _NUMBER_RE.search(text)
    if match:
        return int(match.group(1))
    for word in _clean(text).lower().split():
        if word in _WORD_NUMBERS:
            return _WORD_NUMBERS[word]
    return None


def is_yes(text: str) -> bool:
    said = _clean(text).lower().rstrip(" .!?")
    return said in _YES


def is_no(text: str) -> bool:
    said = _clean(text).lower().rstrip(" .!?")
    return said in _NO


def _instruction_from(text: str, match: re.Match) -> str:
    """The part of the sentence that is the actual work."""
    before = text[: match.start()].strip(" ,.:-")
    after = text[match.end():].strip(" ,.:-")
    if after:
        ki = _KI_RE.search(after)
        if ki:
            after = after[ki.end():].strip(" ,.-")
        return after
    return before


# Words that ask for the song or ask whether it can sing - never a topic.
_SCAFFOLD = frozenset({
    "ek", "koi", "mujhe", "mujhko", "zara", "zaraa", "thoda", "please", "plz", "kya",
    "tum", "aap", "sakte", "sakta", "sakti", "ho", "hain", "hai", "hoon",
    "do", "de", "dena", "ke", "kar", "ko", "liye", "liy",
    "sunao", "sunaao", "suna", "sunna", "sun", "suno",
    "gao", "gaao", "gaa", "ga", "banao", "banake", "banakar", "sing", "singing",
    "a", "an", "the", "me", "to",
})


def _song_topic(tail: str) -> str:
    """The topic a song request carries, without the polite scaffolding."""
    text = tail.strip(" ,.:-?!")
    for _ in range(8):
        word = _WORD_RE.match(text)
        if not word or word.group() not in _SCAFFOLD:
            break
        text = text[word.end():].strip(" ,.:-?!")
    return text


def parse(text: str) -> Intent:
    """Understand one spoken turn as a command, or as ordinary conversation."""
    said = _clean(text)
    if not said:
        return Intent(NONE)
    low = said.lower()

    # Approval and rejection are short, high-stakes verbs: they must look like
    # an instruction, not like "I approve of that design".
    if _APPROVE_RE.search(low):
        number = _number(low)
        if number is not None or len(low.split()) <= 5:
            return Intent(APPROVE, str(number) if number is not None else "", True)
    if _REJECT_RE.search(low):
        number = _number(low)
        if number is not None or len(low.split()) <= 5:
            return Intent(REJECT, str(number) if number is not None else "", True)

    # Routing first: "voice command test likho" is work to do, not a question
    # about what commands exist.
    task = _TASK_RE.search(said)
    if task:
        instruction = said[task.end():].strip(" ,.:-")
        if instruction:
            return Intent(WORK_ORDER, instruction, True)

    route = _ROUTE_RE.search(said)
    if route:
        instruction = _instruction_from(said, route)
        if len(instruction) >= 4:
            return Intent(WORK_ORDER, instruction, True)

    song_tail = _song_request(said)
    if song_tail is not None:
        return Intent(SING, _song_topic(song_tail))

    if _ORDERS_RE.search(low):
        return Intent(LIST_ORDERS)

    if _HELP_RE.search(low):
        return Intent(HELP)

    return Intent(NONE)


def readback(intent: Intent) -> str:
    """What is said back before anything happens."""
    if intent.kind == WORK_ORDER:
        return (
            f"Theek hai. OpenHands ko ye kaam dunga: {intent.arg}. "
            f"Bhejna hai to haan bolo."
        )
    if intent.kind == APPROVE:
        target = f"PR #{intent.arg}" if intent.arg else "wo PR"
        return (
            f"{target} approve karne ja raha hoon. Merge hoga aur deploy chalega. "
            f"Pakka hai to haan bolo."
        )
    if intent.kind == REJECT:
        target = f"PR #{intent.arg}" if intent.arg else "wo PR"
        return f"{target} reject kar dunga, merge nahi hoga. Haan bolo."
    return ""


HELP_TEXT = (
    "Bolke ye kar sakte ho: kaam dene ke liye bolo OpenHands ko do ki ye karo. "
    "Approve ke liye bolo approve aur PR number. Reject ke liye bolo reject aur number. "
    "Kaam ki list ke liye bolo work orders. "
    "Gaana ke liye bolo gaana sunao."
)

NOT_OWNER_TEXT = "Ye command sirf owner ke liye hai."


def needs_number(intent: Intent) -> bool:
    return intent.kind in (APPROVE, REJECT) and not intent.arg


def number_prompt(intent: Intent) -> str:
    verb = "approve" if intent.kind == APPROVE else "reject"
    return f"PR number bolo, jaise: {verb} 245."
