"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
"""

from __future__ import annotations

import gc
import random
import re
import sys
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rotaledger import Meter, index, pipeline  # noqa: E402

ENTITIES = ('rot-payments', 'rot-orders', 'rot-search', 'rot-ledger', 'rot-archive', 'rot-gateway', 'rot-billing', 'rot-auth')
VOCAB = ('material', 'wrapped', 'cutover', 'overlap', 'custody', 'escrow', 'lease', 'window', 'proof', 'sealed', 'derive', 'digest', 'pending', 'grace', 'stale', 'archive', 'trigger', 'quorum', 'carrier', 'salt', 'label', 'bundle', 'vault', 'tier')
PHASES = ('staged', 'active', 'retiring', 'revoked')
WEIGHTS = (0.2, 0.4, 0.3, 0.1)
RANK = {name: position for position, name in enumerate(PHASES)}
ENTITY_KEY = "secret"
FLOOR_KEY = "min_phase"
PHASE_KEY = "phase"
DELIM = "|"
FIELDS = 5
EPOCH_MIN = 1600000000
EPOCH_MAX = 1900000000
BODY_MAX = 120
EXTRA_MIN = 1
EXTRA_MAX = 9999
OPS = ()
HIT_KEYS = ('id', 'epoch', 'secret', 'generation', 'phase')
SINCE_POINTS = (1600000000, 1650000000, 1700000000)

CORPUS = 400
BATCH_BAD = 20
QUERIES = 40
CAPACITY = 8

LARGE_CORPUS = 4000
LARGE_BAD = 200
LARGE_QUERIES = 400

ACC_MIN = 0.95
QUERY_OPS_MAX = 1906
QUERY_OPS_ONE_MAX = 1842
WARM_RATIO_MAX = 0.05
INDEX_BYTES_MAX = 19514
BUILD_OPS_MAX = 2919
LARGE_QUERY_OPS_MAX = 183410
LARGE_MEMORY_MAX = 3625747
ACCEPTED_EXPECT = CORPUS - BATCH_BAD
FIELD_COUNT = 11

_EPOCH = re.compile(r"[0-9]{10}\Z")
_ENTITY = re.compile(r"[a-z][a-z0-9_-]{1,15}")
_EXTRA = re.compile(r"[1-9][0-9]{0,3}")


def row(epoch, entity, phase, extra=4, body="wrapped material"):
    return "%d|%s|%d|%s|%s" % (epoch, entity, extra, phase, body)


def bad_lines():
    """Ten lines that must not survive intake."""
    return [
        "not-a-record-line",
        "1700000000|rot-payments|4|staged",
        "170000000|rot-payments|4|staged|wrapped",
        "1500000000|rot-payments|4|staged|wrapped",
        "1700000000|Rot-Payments|4|staged|wrapped",
        "1700000000|rot-payments|0|staged|wrapped",
        "1700000000|rot-payments|4|frozen|wrapped",
        "1700000000|rot-payments|4|staged|   ",
        "1700000000|rot-payments|4|staged|" + "x" * 121,
        "1700000000|rot-payments|4|staged|wrapped|extra",
    ]


def make_lines(seed, n):
    rng = random.Random(seed)
    epoch = 1700000000
    lines = []
    for _ in range(n):
        epoch += rng.randint(17, 57)
        phase = rng.choices(PHASES, weights=WEIGHTS)[0]
        entity = rng.choice(ENTITIES)
        extra = rng.randint(1, 9999)
        body = "%s %s material" % (rng.choice(VOCAB), rng.choice(VOCAB))
        lines.append(row(epoch, entity, phase, extra, body))
    return lines


def batch_with_rejects(seed, total, bad):
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    pool = bad_lines()
    noisy = [pool[position % len(pool)] for position in range(bad)]
    return good[:half] + noisy + good[half:]


def parse_reference(lines):
    records = []
    for line in lines:
        if not isinstance(line, str):
            continue
        parts = line.strip().split(DELIM)
        if len(parts) != FIELDS:
            continue
        serial_text, phase, entity, body = parts[0], parts[3], parts[1], parts[4]
        if not _EPOCH.match(serial_text):
            continue
        if not EPOCH_MIN <= int(serial_text) <= EPOCH_MAX:
            continue
        if not _ENTITY.match(entity):
            continue
        if not _EXTRA.match(parts[2]):
            continue
        if int(parts[2]) < EXTRA_MIN or int(parts[2]) > EXTRA_MAX:
            continue
        if phase not in RANK:
            continue
        text = " ".join(body.split())
        if not text or len(text) > BODY_MAX:
            continue
        records.append(
            {
                "id": len(records),
                "epoch": int(serial_text),
                ENTITY_KEY: entity,
                "generation": int(parts[2]),
                "phase": phase,
                "body": text,
            }
        )
    return records


def reference_hits(records, spec):
    floor = RANK[spec[FLOOR_KEY]]
    hits = [
        {name: record[name] for name in HIT_KEYS}
        for record in records
        if record[ENTITY_KEY] == spec[ENTITY_KEY]
        and RANK[record[PHASE_KEY]] >= floor
        and record["epoch"] >= spec["since"]
    ]
    hits.sort(key=lambda item: (-item["epoch"], item["id"]))
    return hits[: spec["limit"]]


def make_specs(seed, n, limit=5):
    rng = random.Random(seed)
    return [
        {
            ENTITY_KEY: rng.choice(ENTITIES),
            FLOOR_KEY: rng.choice(PHASES),
            "since": rng.choice(SINCE_POINTS),
            "limit": limit,
        }
        for _ in range(n)
    ]


def f1(got, want):
    got_ids = {hit["id"] for hit in got}
    want_ids = {hit["id"] for hit in want}
    if not want_ids:
        return 1.0 if not got_ids else 0.0
    if not got_ids:
        return 0.0
    common = len(got_ids & want_ids)
    if not common:
        return 0.0
    precision = common / len(got_ids)
    recall = common / len(want_ids)
    return 2 * precision * recall / (precision + recall)


def rows():
    out = []
    random.seed(20261119)
    lines = batch_with_rejects(21, CORPUS, BATCH_BAD)
    reference = parse_reference(lines)

    build_meter = Meter()
    state = pipeline.build(lines, capacity=CAPACITY, meter=build_meter)
    out.append(("ingest+build ops", build_meter.ops, "<=", BUILD_OPS_MAX))

    report = pipeline.summarize(state)
    out.append(("accepted count", report["accepted"], "==", ACCEPTED_EXPECT))
    out.append(("rejected count", report["rejected"], "==", BATCH_BAD))
    out.append(("summary fields", len(report), "==", FIELD_COUNT))

    data = index.serialize(state["index"])
    out.append(("serialized bytes", len(data), "<=", INDEX_BYTES_MAX))

    specs = make_specs(31, QUERIES)
    scores = []
    for spec in specs:
        got = pipeline.search(state, spec)["hits"]
        scores.append(f1(got, reference_hits(reference, spec)))
    out.append(("mean f1", round(sum(scores) / len(scores), 4), ">=", ACC_MIN))

    state2 = pipeline.build(lines, capacity=CAPACITY)
    for spec in specs:
        pipeline.search(state2, spec)
    out.append(("query ops (%d)" % QUERIES, state2["meter"].ops, "<=", QUERY_OPS_MAX))

    state3 = pipeline.build(lines, capacity=CAPACITY)
    for spec in make_specs(32, QUERIES, limit=1):
        pipeline.search(state3, spec)
    out.append(("query ops (limit 1)", state3["meter"].ops, "<=", QUERY_OPS_ONE_MAX))

    large_lines = batch_with_rejects(71, LARGE_CORPUS, LARGE_BAD)
    large_reference = parse_reference(large_lines)
    large_state = pipeline.build(large_lines, capacity=CAPACITY)
    large_specs = make_specs(201, LARGE_QUERIES)
    large_scores = [
        f1(pipeline.search(large_state, spec)["hits"], reference_hits(large_reference, spec))
        for spec in large_specs
    ]
    out.append(("10x mean f1", round(sum(large_scores) / len(large_scores), 4), ">=", ACC_MIN))
    out.append(("10x query ops", large_state["meter"].ops, "<=", LARGE_QUERY_OPS_MAX))

    memory_lines = batch_with_rejects(72, LARGE_CORPUS, LARGE_BAD)
    memory_specs = make_specs(202, LARGE_QUERIES)
    gc.collect()
    tracemalloc.start()
    memory_state = pipeline.build(memory_lines, capacity=CAPACITY)
    for spec in memory_specs[:100]:
        pipeline.search(memory_state, spec)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    out.append(("10x peak memory", peak, "<=", LARGE_MEMORY_MAX))

    state4 = pipeline.build(lines, capacity=CAPACITY)
    warm_specs = [
        {
            ENTITY_KEY: ENTITIES[position % 3],
            FLOOR_KEY: PHASES[position % len(PHASES)],
            "since": 1700000000,
            "limit": 5,
        }
        for position in range(8)
    ]
    before = state4["meter"].ops
    first = [pipeline.search(state4, spec)["hits"] for spec in warm_specs]
    first_cost = state4["meter"].ops - before
    before = state4["meter"].ops
    second = [pipeline.search(state4, spec)["hits"] for spec in warm_specs]
    second_cost = state4["meter"].ops - before
    ratio = 1.0 if not first_cost else second_cost / first_cost
    out.append(("warm/cold ops ratio", round(ratio, 3), "<=", WARM_RATIO_MAX))
    warm_wrong = sum(
        1
        for spec, hits in zip(warm_specs, second)
        if f1(hits, reference_hits(reference, spec)) < 1.0
    )
    out.append(("warm answers wrong", warm_wrong, "==", 0))

    cold = pipeline.build(lines, capacity=CAPACITY)
    mismatches = 0
    for spec in specs[:12]:
        want = reference_hits(reference, spec)
        a = pipeline.search(cold, spec)["hits"]
        b = pipeline.search(cold, spec)["hits"]
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    out.append(("consistency mismatches", mismatches, "==", 0))

    malformed_state = pipeline.build(bad_lines())
    bad_report = pipeline.summarize(malformed_state)
    out.append(("malformed rejected", bad_report["rejected"], "==", len(bad_lines())))

    probe = pipeline.build(make_lines(22, 60), capacity=CAPACITY)
    snapshot = (pipeline.text(probe), index.serialize(probe["index"]))
    leaked = 0
    for spec in (
        {ENTITY_KEY: ENTITIES[0].upper(), FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 5},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: "fatal", "since": 1700000000, "limit": 5},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 0},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 99},
        {ENTITY_KEY: "", FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 5},
        {ENTITY_KEY: 7, FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 5},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: PHASES[0], "limit": 5},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": 5, "extra": 1},
        {ENTITY_KEY: ENTITIES[0], FLOOR_KEY: PHASES[0], "since": 1700000000, "limit": True},
        "not a condition",
    ):
        try:
            answer = pipeline.search(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    if (pipeline.text(probe), index.serialize(probe["index"])) != snapshot:
        leaked += 1
    out.append(("bad requests accepted", leaked, "==", 0))

    one = pipeline.build(make_lines(23, 200), capacity=CAPACITY)
    two = pipeline.build(make_lines(23, 200), capacity=CAPACITY)
    same_bytes = index.serialize(one["index"]) == index.serialize(two["index"])
    out.append(("identical bytes", 1 if same_bytes else 0, "==", 1))
    same_text = pipeline.text(one) == pipeline.text(two)
    out.append(("identical summary", 1 if same_text else 0, "==", 1))
    return out


def main():
    print("%-24s %14s %5s %-12s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    try:
        measured = rows()
    except Exception as exc:  # pragma: no cover - the initial build can raise
        print("measurement failed: %r" % (exc,))
        return 1
    for name, value, op, limit in measured:
        if op == "<=":
            ok = value <= limit
        elif op == ">=":
            ok = value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-24s %14s %5s %-12s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
