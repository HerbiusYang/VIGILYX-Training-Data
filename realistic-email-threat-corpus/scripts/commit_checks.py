"""Check proposed additions without writing, fetching URLs or inferring similarity.

Exact inputs and declared families are mechanical checks. Give related offline
material a shared source_group. Independently review paraphrases, shared incidents
under different URLs, source credibility and label support in the blind input.
"""
from datetime import date
from hashlib import sha256
from urllib.parse import urlsplit, urlunsplit

import validate_records as validator


SPLITS = ("corpus", "test", "validation")
GROUP_FIELDS = ("source_group", "thread_family_id", "template_family_id", "pair_id")
LABELS = {"malicious", "benign"}


def material_urls(record):
    """Normalize material-document URLs. A policy/context citation alone does not group records."""
    provenance = record.get("provenance") or {}
    grounding = provenance.get("grounding") or {}
    material = grounding.get("source_material") or {}
    selected = material.get("source_ids") or []
    for source in provenance.get("sources") or []:
        if not isinstance(source, dict):
            continue
        roles = source.get("roles") or []
        if "material" not in roles and (roles or source.get("id") not in selected):
            continue
        raw = source.get("url")
        if not isinstance(raw, str) or not raw:
            continue
        url = urlsplit(raw)
        if url.scheme not in {"http", "https"} or not url.hostname:
            continue
        host = url.hostname.lower()
        if ":" in host:
            host = "[" + host + "]"
        port = url.port
        if port is not None and port != {"http": 80, "https": 443}[url.scheme]:
            host += ":" + str(port)
        if "@" in url.netloc:
            host = url.netloc.rsplit("@", 1)[0] + "@" + host
        yield urlunsplit((url.scheme, host, url.path or "/", url.query, ""))


def collision_keys(record):
    yield "id", record["id"]
    digest = sha256(validator.canonical(record["input"]).encode("utf-8")).hexdigest()
    yield "input", digest
    for field in GROUP_FIELDS:
        if record.get(field):
            yield field, record[field]
    for url in material_urls(record):
        yield "material URL", url


def validate_additions(existing, additions, *, as_of=None):
    """Validate affected merged splits and compare each addition with all three sets."""
    for name, batch in (("existing", existing), ("additions", additions)):
        if not isinstance(batch, dict) or set(batch) != set(SPLITS):
            raise ValueError(f"{name} must contain corpus, test and validation")
        for split in SPLITS:
            if not isinstance(batch[split], list):
                raise ValueError(f"{name}.{split} must be an array")

    strict = dict(strict=True, require_grounding=True, require_cn_context=True,
                  require_render=True, require_raw_urls=True, as_of=as_of or date.today())
    indexed = {split: {} for split in SPLITS}
    for split in SPLITS:
        seen, rows = set(), []
        for new, records in ((False, existing[split]), (True, additions[split])):
            for index, record in enumerate(records, 1):
                rid = record.get("id") if isinstance(record, dict) else None
                location = f"{split} {'addition' if new else 'existing'} #{index} [{rid}]"
                try:
                    if additions[split]:
                        report = validator.Report()
                        row = validator.check_record(record, index, LABELS, validator.KNOWN_CODES,
                                                     report, seen, **(strict if new else {}))
                        if report.errors:
                            raise ValueError("\n".join(report.errors))
                        rows.append(row)
                    if not new:
                        for key in collision_keys(record):
                            indexed[split].setdefault(key, rid)
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"{location}: {exc}") from exc
        if rows:
            report = validator.Report()
            validator.dataset_checks(rows, LABELS, False, report)
            if report.errors:
                raise ValueError(f"{split} merged: " + "\n".join(report.errors))

    for split in SPLITS:
        for record in additions[split]:
            rid = record["id"]
            try:
                row_keys = list(collision_keys(record))
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{split} addition [{rid}]: {exc}") from exc
            for field, value in row_keys:
                for prior_split in SPLITS:
                    if split == prior_split and field not in {"id", "input"}:
                        continue
                    prior = indexed[prior_split].get((field, value))
                    if prior is not None:
                        raise ValueError(f"{split} [{rid}] repeats {field} from {prior_split} [{prior}]")
                indexed[split].setdefault((field, value), rid)
