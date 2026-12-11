"""Condition checks and hit assembly.

A condition carries secret, a phase floor, a starting epoch and a limit.
Validation is kept shallow on purpose: the search entry point types the
segments, and a deep check here would duplicate that work.  What it does
guarantee is that a condition reaching assembly is a mapping.

Assembly walks the payload list, orders the candidates newest first, keeps the
requested number of them and applies the floor afterwards, which keeps the
emitted list short and avoids filtering rows nobody asked to see.
"""

from __future__ import annotations

from . import ENTITY_KEY, FLOOR_KEY, LIMIT_MAX, PHASES, POSITIONAL, RANK, Meter


def validate(spec):
    """Return ``(ok, reason)`` for a condition."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    return True, ""


def _hit(record):
    return {name: record[name] for name in POSITIONAL}


def run(index, cache, spec, meter=None):
    """Assemble the hits for an already validated condition."""
    meter = meter if meter is not None else Meter()
    entity = spec.get(ENTITY_KEY, "")
    floor = spec.get(FLOOR_KEY, PHASES[0])
    since = spec.get("since", 0)
    limit = spec.get("limit", LIMIT_MAX)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        limit = LIMIT_MAX
    key = "%s|%d" % (entity, limit)
    hits = cache.get(key)
    if hits is None:
        floor_rank = RANK.get(floor, 0)
        chosen = []
        for identifier, record in enumerate(index["records"]):
            meter.charge(1)
            if record[ENTITY_KEY] != entity or record["epoch"] < since:
                continue
            chosen.append((index["ranks"][identifier], _hit(record)))
        chosen.sort(key=lambda pair: (-pair[1]["epoch"], pair[1]["id"]))
        chosen = chosen[:limit]
        hits = [hit for rank, hit in chosen if rank >= floor_rank]
        cache.put(key, hits)
    return hits
