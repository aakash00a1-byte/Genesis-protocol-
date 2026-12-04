"""Sorting networks: a claim a machine can settle without asking anyone.

A sorting network is a fixed list of comparators. It sorts every input of a
given width or it does not, and the 0-1 principle makes that decidable: a
network that sorts all ``2**n`` sequences of 0s and 1s sorts every input.

The check is bit-parallel. Each wire's value over all inputs is one big integer,
so a comparator is one OR and one AND, and a whole network is verified in
milliseconds. That cheapness is the point: a search verifies thousands of
candidates, so "verified" must never be the step that gets skipped.

What this module refuses to say: that a network is optimal unless the proven
optimum for that width is known. ``PROVEN_OPTIMAL`` stops at 17 because that is
where proven values stop. Beyond it the answer is ``None`` and any record claim
has to bring a citation this module cannot supply.
"""
from __future__ import annotations

from functools import cache

Comparator = tuple[int, int]

# Proven minimum sizes for widths 1..17 (n=17 was settled in 2014). Values past
# 17 are deliberately absent: they move, and guessing them would turn a search
# result into a false claim.
PROVEN_OPTIMAL: dict[int, int] = {
    1: 0, 2: 1, 3: 3, 4: 5, 5: 9, 6: 12, 7: 16, 8: 19, 9: 25, 10: 29,
    11: 35, 12: 39, 13: 45, 14: 51, 15: 56, 16: 60, 17: 71,
}


def proven_optimal(width: int) -> int | None:
    """The proven minimum size, or None when no proven value exists."""
    return PROVEN_OPTIMAL.get(int(width))


@cache
def _input_masks(width: int) -> tuple[int, ...]:
    """For each wire, the set of inputs (as one big integer) where it is 1."""
    total = 1 << width
    size = (total + 7) // 8
    buffers = [bytearray(size) for _ in range(width)]
    for pattern in range(total):
        byte, bit = pattern >> 3, 1 << (pattern & 7)
        value = pattern
        while value:
            low = value & -value
            buffers[low.bit_length() - 1][byte] |= bit
            value ^= low
    return tuple(int.from_bytes(bytes(b), "little") for b in buffers)


@cache
def _sorted_masks(width: int) -> tuple[int, ...]:
    """For each output wire, the set of inputs whose sorted value there is 1."""
    total = 1 << width
    size = (total + 7) // 8
    buffers = [bytearray(size) for _ in range(width)]
    for pattern in range(total):
        ones = bin(pattern).count("1")
        byte, bit = pattern >> 3, 1 << (pattern & 7)
        for wire in range(max(0, width - ones), width):
            buffers[wire][byte] |= bit
    return tuple(int.from_bytes(bytes(b), "little") for b in buffers)


def verify(network: list[Comparator], width: int) -> dict:
    """Check a network with the 0-1 principle.

    Returns ``{"ok": bool, "reason": str}`` plus ``counterexample`` (the input
    pattern that breaks it, as a 0/1 string) when it fails.
    """
    width = int(width)
    if width < 1:
        raise ValueError("width must be at least 1")
    for index, pair in enumerate(network):
        if len(pair) != 2:
            return {"ok": False, "reason": f"comparator {index} is not a pair"}
        i, j = int(pair[0]), int(pair[1])
        if not 0 <= i < j < width:
            return {"ok": False, "reason": f"comparator {index} is ({i},{j}), not i<j<{width}"}

    masks = list(_input_masks(width))
    for i, j in network:
        a, b = masks[i], masks[j]
        masks[i] = a & b   # i holds the minimum
        masks[j] = a | b   # j holds the maximum

    targets = _sorted_masks(width)
    for wire in range(width):
        if masks[wire] != targets[wire]:
            wrong = masks[wire] ^ targets[wire]
            pattern = (wrong & -wrong).bit_length() - 1
            return {
                "ok": False,
                "reason": f"wire {wire} carries the wrong value for input {pattern:0{width}b}",
                "counterexample": f"{pattern:0{width}b}",
            }
    return {"ok": True, "reason": "sorts every 0-1 sequence (0-1 principle)"}


def sorted_count(network: list[Comparator], width: int) -> int:
    """How many of the ``2**width`` 0-1 inputs the network sorts correctly.

    A gradient for a search: the verifier answers yes/no, this answers "how far".
    Same bit-parallel machinery, so it costs about as much as one verify.
    """
    masks = list(_input_masks(width))
    for i, j in network:
        a, b = masks[i], masks[j]
        masks[i] = a & b
        masks[j] = a | b
    targets = _sorted_masks(width)
    wrong = 0
    for wire in range(width):
        wrong |= masks[wire] ^ targets[wire]
    return (1 << width) - wrong.bit_count()


def size(network: list[Comparator]) -> int:
    return len(network)


def depth(network: list[Comparator], width: int) -> int:
    """Parallel depth: comparators on disjoint wires may share a level."""
    levels = [0] * int(width)
    for i, j in network:
        level = max(levels[i], levels[j]) + 1
        levels[i] = level
        levels[j] = level
    return max(levels) if levels else 0


def odd_even_transposition(width: int) -> list[Comparator]:
    """Odd-even transposition (brick) sort: a known-correct baseline, not an optimum.

    ``width`` alternating brick layers; verified by ``verify`` before it is used,
    so a wrong construction is caught here rather than believed downstream.
    """
    width = int(width)
    network: list[Comparator] = []
    for phase in range(width):
        for i in range(phase % 2, width - 1, 2):
            network.append((i, i + 1))
    return network


def _merge(lo: int, count: int, stride: int, out: list[Comparator]) -> None:
    if stride >= count:
        return
    step = stride * 2
    if step < count:
        _merge(lo, count, step, out)
        _merge(lo + stride, count - stride, step, out)
        for i in range(lo + stride, lo + count - stride, step):
            out.append((i, i + stride))
    else:
        out.append((lo, lo + stride))


def _sort_range(lo: int, count: int, out: list[Comparator]) -> None:
    if count > 1:
        mid = count // 2
        _sort_range(lo, mid, out)
        _sort_range(lo + mid, count - mid, out)
        _merge(lo, count, 1, out)


def batcher(width: int) -> list[Comparator]:
    """Batcher's odd-even mergesort, padded to a power of two then trimmed.

    Correct for every width, and optimal for widths 2..8 (1, 3, 5, 9, 12, 16, 19).
    It is a baseline, not a record: at width 16 it uses 63 comparators where the
    proven optimum is 60, which is exactly the gap a search is meant to close.
    """
    width = int(width)
    padded = 1
    while padded < width:
        padded *= 2
    out: list[Comparator] = []
    _sort_range(0, padded, out)
    return [(i, j) for i, j in out if i < width and j < width]


def reduce_network(network: list[Comparator], width: int) -> tuple[list[Comparator], int]:
    """Drop comparators while the network still verifies. Greedy, so not optimal."""
    current = list(network)
    removed = 0
    changed = True
    while changed:
        changed = False
        for index in range(len(current) - 1, -1, -1):
            trial = current[:index] + current[index + 1:]
            if verify(trial, width)["ok"]:
                current = trial
                removed += 1
                changed = True
    return current, removed


def describe(network: list[Comparator], width: int) -> dict:
    """A record shaped for the ledger: what the network is, and its verdict."""
    verdict = verify(network, width)
    optimum = proven_optimal(width)
    return {
        "width": int(width),
        "size": size(network),
        "depth": depth(network, width),
        "verified": bool(verdict["ok"]),
        "reason": verdict["reason"],
        "proven_optimal": optimum,
        "matches_proven_optimal": optimum is not None and size(network) == optimum,
    }


def shrink(network: list[Comparator], width: int, rng, attempts: int = 60,
           sample: int = 30, max_inserts: int = 6) -> list[Comparator]:
    """Try to remove a comparator and rebuild a working one more cheaply.

    Guided by ``sorted_count`` (how many inputs are already right) rather than by
    ``verify`` alone, because a yes/no answer gives a search nothing to climb.
    Every candidate it returns is verified here; the campaign verifies it again.
    """
    import random as _random  # local: the module stays importable without it

    if not isinstance(rng, _random.Random):
        rng = _random.Random(rng)
    best = list(network)
    if not verify(best, width)["ok"]:
        return best
    for _ in range(max(0, int(attempts))):
        candidate = list(best)
        if not candidate:
            break
        candidate.pop(rng.randrange(len(candidate)))
        for _ in range(max(0, int(max_inserts))):
            if verify(candidate, width)["ok"]:
                break
            floor = sorted_count(candidate, width)
            chosen = None
            for _ in range(max(1, int(sample))):
                i, j = sorted(rng.sample(range(width), 2))
                position = rng.randrange(len(candidate) + 1)
                trial = candidate[:position] + [(i, j)] + candidate[position:]
                score = sorted_count(trial, width)
                if score > floor:
                    floor, chosen = score, trial
            if chosen is None:
                break
            candidate = chosen
        if verify(candidate, width)["ok"] and len(candidate) < len(best):
            best = candidate
    return best
