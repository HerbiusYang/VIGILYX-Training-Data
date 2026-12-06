#!/usr/bin/env python3
"""Locate verbatim Chinese sentences reused across families of adapted benign emails.

Print aggregate counts and positions for human review. Standard notice wording
can legitimately recur. Only current message bodies in the two named registers
are examined. No message text is printed or changed.
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from typing import NamedTuple

from validate_records import CJK_RE, CLOSING_RE, CONTACT_LINE_RE, FOOTER_RE, GREETING_RE, own_body


REGISTERS = ("daily_business", "formal_notice")
SENTENCE = re.compile(r"[^。！？!?]+(?:[。！？!?]+[”’」』]*|$)")
FIELD = re.compile(r"^[\w（）()/、 -]{1,12}[：:][^。！？!?]*$")
OPAQUE_ID = re.compile(r"[a-zA-Z0-9_-]{1,96}")


class Occurrence(NamedTuple):
    record_id: str
    family: str
    scenario: str
    location: dict


def sentence_locations(body):
    """One-based line and sentence positions in the canonical current body."""
    for number, raw in enumerate(own_body(body).splitlines(), 1):
        line = raw.strip()
        if line == "--" or FOOTER_RE.match(line) or re.fullmatch(r"\[SIGNATURE_\d+\]", line):
            break
        if CONTACT_LINE_RE.match(line):
            continue
        for position, match in enumerate(SENTENCE.finditer(line), 1):
            sentence = match.group().strip()
            if len(CJK_RE.findall(sentence)) < 12:
                continue
            if sentence.endswith(("：", ":")) or FIELD.fullmatch(sentence) or CLOSING_RE.fullmatch(sentence):
                continue
            if GREETING_RE.fullmatch(sentence) and not re.search(r"[，,：:]\s*\S", sentence):
                continue
            yield sentence, number, position


def example_locations(matches):
    """Prefer references that let a reviewer compare different scenarios and families."""
    remaining = sorted(matches, key=lambda item: item.record_id)
    examples, scenarios, families = [], set(), set()

    def diversity(item):
        new_scenario = bool(item.scenario and item.scenario not in scenarios)
        return (int(new_scenario) + int(item.family not in families), new_scenario)

    while remaining and len(examples) < 3:
        chosen = max(remaining, key=diversity)
        remaining.remove(chosen)
        families.add(chosen.family)
        scenarios.add(chosen.scenario)
        examples.append(chosen.location)
    return examples


def review(records, min_families=2, limit=10):
    if not isinstance(records, list):
        raise ValueError("expected a canonical JSON array of records")
    if min_families < 2 or not 1 <= limit <= 100:
        raise ValueError("--min-families must be at least 2 and --limit must be from 1 to 100")
    occurrences = {register: defaultdict(list) for register in REGISTERS}
    families = {register: set() for register in REGISTERS}
    totals = dict.fromkeys(REGISTERS, 0)
    record_ids = set()
    for index, row in enumerate(records):
        if not isinstance(row, dict):
            raise ValueError(f"record at index {index} must be an object")
        register = row.get("register")
        if row.get("language") != "zh" or register not in REGISTERS:
            continue
        target, source = row.get("target"), row.get("provenance")
        if not isinstance(target, dict) or target.get("label") != "benign":
            continue
        if not isinstance(source, dict) or source.get("kind") != "source-adapted":
            continue
        rid = row.get("id")
        if not isinstance(rid, str) or not rid.strip() or rid in record_ids:
            raise ValueError(f"expected a unique nonempty record id at index {index}")
        family = row.get("thread_family_id") or rid
        scenario = row.get("scenario_type")
        if not isinstance(family, str) or (scenario is not None and not isinstance(scenario, str)):
            raise ValueError(f"invalid family or scenario_type at index {index}")
        inp = row.get("input")
        current = inp.get("current_email") if isinstance(inp, dict) else None
        if not isinstance(current, dict) or not isinstance(current.get("body"), str):
            raise ValueError(f"expected a current email body at index {index}")
        record_ids.add(rid)
        families[register].add(family)
        totals[register] += 1
        seen = set()
        for sentence, line, position in sentence_locations(current["body"]):
            if sentence in seen:
                continue
            seen.add(sentence)
            location = {"line": line, "sentence_in_line": position}
            if OPAQUE_ID.fullmatch(rid):
                location["record_id"] = rid
            else:
                location["array_index"] = index
            occurrences[register][sentence].append(Occurrence(rid, family, scenario or "", location))

    result = {}
    for register in REGISTERS:
        findings = []
        for sentence, matches in occurrences[register].items():
            count = len({item.family for item in matches})
            if count >= min_families:
                findings.append((count, len(matches), sentence, matches))
        findings.sort(key=lambda item: (-item[0], -item[1], item[2]))
        result[register] = {
            "eligible_records": totals[register], "eligible_families": len(families[register]),
            "matching_sentences": len(findings),
            "items": [{"sentence_sha256": hashlib.sha256(sentence.encode("utf-8")).hexdigest(),
                       "families": count, "records": n_records,
                       "scenario_types": len({item.scenario for item in matches if item.scenario}),
                       "examples": example_locations(matches)}
                      for count, n_records, sentence, matches in findings[:limit]],
        }
    return {"min_families": min_families, "limit_per_register": limit, "registers": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--min-families", type=int, default=2)
    parser.add_argument("--limit", type=int, default=10, help="maximum findings per register (1–100)")
    args = parser.parse_args()
    try:
        with args.path.open(encoding="utf-8-sig") as handle:
            report = review(json.load(handle), args.min_families, args.limit)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
