#!/usr/bin/env python3
"""Sample independent topic cards into a temporary plan. No corpus files are read or written."""

import argparse
from collections import Counter, defaultdict, deque
import json
from pathlib import Path
import random
import sys

from validate_records import parse_json


SPLITS = ("corpus", "test", "validation")
CARD_FIELDS = ("id", "subject_type", "subject", "semantic_key", "source_group", "split")


def text_key(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a nonempty string without surrounding whitespace")
    return value


def key_list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    keys = [text_key(item, field) for item in value]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{field} must contain distinct keys")
    return keys


def read_cards(rows, field, locks):
    if not isinstance(rows, list):
        raise ValueError(f"{field} must be an array")
    by_id = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"{field}[{index}] must be an object")
        for key in CARD_FIELDS:
            text_key(row.get(key), f"{field}[{index}].{key}")
        if "topics" in row:
            key_list(row["topics"], f"{field}[{index}].topics")
        rid, group, split = row["id"], row["source_group"], row["split"]
        if rid in by_id:
            raise ValueError(f"duplicate {field} id: {rid}")
        if split not in SPLITS or locks.setdefault(group, split) != split:
            raise ValueError(f"invalid or conflicting split for source_group {group}: {split}")
        by_id[rid] = row
    return by_id


def match_round(kinds, offers, subject_counts, limit, rng):
    """Match one distinct semantic key per type, rerouting an earlier choice when necessary."""
    chosen = {}
    owner = {}
    usage = subject_counts.copy()
    for start in kinds:
        queue = deque([start])
        parents = {}
        visited = {start}
        free = None
        while queue and free is None:
            kind = queue.popleft()
            subjects = list(offers[kind])
            rng.shuffle(subjects)
            subjects.sort(key=lambda subject: usage[subject])
            for subject in subjects:
                # Each subject's distinct keys were shuffled once when the pool was prepared.
                for semantic, variants in offers[kind][subject].items():
                    if semantic in parents:
                        continue
                    parents[semantic] = (kind, rng.choice(variants))
                    if semantic not in owner:
                        free = semantic
                        break
                    other = owner[semantic]
                    if other not in visited:
                        visited.add(other)
                        queue.append(other)
                if free is not None:
                    break
        while free is not None:
            kind, card = parents[free]
            previous = chosen.get(kind)
            chosen[kind] = card
            owner[free] = kind
            usage[card["subject"]] += 1
            if previous:
                usage[previous["subject"]] -= 1
            free = previous["semantic_key"] if previous else None
        if len(chosen) == limit:
            break
    return list(chosen.values())


def sample_topics(pool, size, *, split=None, seed=None, topic=None):
    if not isinstance(pool, dict):
        raise ValueError("pool must be a JSON object")
    if type(size) is not int or size < 0:
        raise ValueError("size must be a nonnegative integer")
    if split is not None and split not in SPLITS:
        raise ValueError("unsupported split")
    if topic is not None:
        text_key(topic, "topic")
    kinds = key_list(pool.get("expected_subject_types"), "expected_subject_types")
    if not kinds:
        raise ValueError("expected_subject_types must name at least one type")
    priority = set(key_list(pool.get("priority_subject_types", []), "priority_subject_types"))
    if not priority.issubset(kinds):
        raise ValueError("priority_subject_types must be a subset of expected_subject_types")
    locks = pool.get("source_group_splits", {})
    if not isinstance(locks, dict):
        raise ValueError("source_group_splits must be an object mapping groups to splits")
    locks = dict(locks)
    for group, target in locks.items():
        text_key(group, "source_group_splits key")
        if target not in SPLITS:
            raise ValueError(f"invalid source_group_splits value for {group}")
    completed = read_cards(pool.get("completed", []), "completed", locks)
    candidates = read_cards(pool.get("candidates"), "candidates", locks)
    if "expected_topics" in pool:
        topics = key_list(pool["expected_topics"], "expected_topics")
    else:
        topics = list(dict.fromkeys(tag for cards in (completed, candidates)
                                   for card in cards.values() for tag in card.get("topics", [])))
    if topic is not None and topic not in topics:
        topics.append(topic)
    available_by_topic = {tag: set() for tag in topics}
    completed_topics = Counter()
    used = set(key_list(pool.get("used_semantic_keys", []), "used_semantic_keys"))
    completed_types = Counter()
    subjects = Counter()
    for card in completed.values():
        used.add(card["semantic_key"])
        completed_types[card["subject_type"]] += 1
        subjects[card["subject"]] += 1
        completed_topics.update(card.get("topics", []))

    rng = random.SystemRandom() if seed is None else random.Random(seed)
    offers = {kind: {} for kind in kinds}
    locations = defaultdict(list)
    for rid, card in candidates.items():
        kind, subject, semantic = card["subject_type"], card["subject"], card["semantic_key"]
        if kind not in offers:
            raise ValueError(f"candidate {rid} has undeclared subject_type {kind}")
        tags = card.get("topics", [])
        if rid in completed:
            prior = completed[rid]
            if any(card[k] != prior[k] for k in CARD_FIELDS):
                raise ValueError(f"completed id {rid} has different planning fields")
            if "topics" in card and "topics" in prior and set(tags) != set(prior["topics"]):
                raise ValueError(f"completed id {rid} has different topics")
        if semantic in used or (split is not None and card["split"] != split):
            continue
        for tag in tags:
            if tag in available_by_topic:
                available_by_topic[tag].add(semantic)
        if topic is not None and topic not in tags:
            continue
        choices = offers[kind].setdefault(subject, {})
        if semantic not in choices:
            locations[semantic].append((kind, subject))
        choices.setdefault(semantic, []).append(card)
    coverage = {}
    for kind, by_subject in offers.items():
        keys = set()
        for subject, choices in by_subject.items():
            items = list(choices.items())
            rng.shuffle(items)
            by_subject[subject] = dict(items)
            keys.update(choices)
        coverage[kind] = {"completed_count": completed_types[kind], "available_semantic_keys": len(keys),
                          "selected_count": 0}

    counts = completed_types.copy()
    selected = []
    while len(selected) < size:
        available = [kind for kind in kinds if offers[kind]]
        if not available:
            break
        minimum = min(counts[kind] for kind in available)
        tied = [kind for kind in available if counts[kind] == minimum]
        rng.shuffle(tied)
        if minimum == 0 and priority:
            tied.sort(key=lambda kind: kind not in priority)
        round_cards = match_round(tied, offers, subjects, size - len(selected), rng)
        for card in round_cards:
            kind, semantic = card["subject_type"], card["semantic_key"]
            counts[kind] += 1
            subjects[card["subject"]] += 1
            coverage[kind]["selected_count"] += 1
            for other_kind, other_subject in locations.pop(semantic):
                choices = offers[other_kind][other_subject]
                del choices[semantic]
                if not choices:
                    del offers[other_kind][other_subject]
        selected.extend(round_cards)
    rng.shuffle(selected)
    result = {
        "status": "plan", "requested_size": size, "selected_count": len(selected),
        "shortfall": size - len(selected), "split": split, "seed": seed,
        "selected": selected, "coverage": coverage,
        "uncovered_subject_types": [kind for kind in kinds if counts[kind] == 0],
        "unavailable_subject_types": [kind for kind in kinds if not coverage[kind]["available_semantic_keys"]],
    }
    if topics or "expected_topics" in pool:
        selected_topics = Counter(tag for card in selected for tag in card.get("topics", []))
        result["topic"] = topic
        result["topic_coverage"] = {
            tag: {"completed_count": completed_topics[tag], "available_semantic_keys": len(available_by_topic[tag]),
                  "selected_count": selected_topics[tag]} for tag in topics
        }
        result["uncovered_topics"] = [tag for tag in topics if not (completed_topics[tag] or selected_topics[tag])]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pool", type=Path, help="UTF-8 JSON pool with expected_subject_types and candidates")
    parser.add_argument("--size", required=True, type=int,
                        help="additional independent topic cards to plan; a paired unit counts as one card")
    parser.add_argument("--split", choices=SPLITS, help="restrict new selections; completed coverage stays batch-wide")
    parser.add_argument("--topic", help="draw only cards explicitly tagged with this topic; report shortfall if exhausted")
    parser.add_argument("--seed", type=int, help="reproduce the plan for the same ordered input (default: system randomness)")
    args = parser.parse_args()
    try:
        result = sample_topics(parse_json(args.pool.read_text(encoding="utf-8-sig")), args.size,
                               split=args.split, seed=args.seed, topic=args.topic)
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
