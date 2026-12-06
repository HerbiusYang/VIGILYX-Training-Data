#!/usr/bin/env python3
"""Append one reviewed unit to the corpus under a shared directory lock (POSIX)."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from validate_records import parse_json


SPLITS = ("corpus", "test", "validation")
WORKDIR = ".vigilyx-commit"
JOURNAL = "journal.json"


def read_json(path):
    return parse_json(path.read_text(encoding="utf-8-sig"))


def dataset_path(directory, split):
    path = directory / (split + ".json")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected a regular dataset file: {path}")
    return path


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def hashes(directory):
    return {s: sha256(dataset_path(directory, s)) for s in SPLITS}


def hash_map(value):
    if (not isinstance(value, dict) or set(value) != set(SPLITS)
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in value.values())):
        raise ValueError("expected a SHA-256 hash for corpus, test and validation")
    return value


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_directory(directory, lock_fd):
    if not os.path.samestat(directory.stat(), os.fstat(lock_fd)):
        raise ValueError("the locked dataset directory was replaced or unmounted")


def cleanup(work):
    allowed = {s + ext for s in SPLITS for ext in (".before", ".after")} | {JOURNAL, "journal.tmp"}
    entries = list(work.iterdir())
    if any(p.name not in allowed or not stat.S_ISREG(p.lstat().st_mode) for p in entries):
        raise ValueError(f"unexpected contents in transaction directory: {work}")
    for path in entries:
        if path.name != JOURNAL:
            path.unlink()
    (work / JOURNAL).unlink(missing_ok=True)
    work.rmdir()
    sync_directory(work.parent)


def recover(directory, lock_fd, force_rollback=False):
    """A published journal precedes every replacement. Partial installs roll back."""
    check_directory(directory, lock_fd)
    work = directory / WORKDIR
    if not os.path.lexists(work):
        return
    if not stat.S_ISDIR(work.lstat().st_mode):
        raise ValueError(f"invalid transaction directory: {work}")
    journal = work / JOURNAL
    if not journal.exists():
        cleanup(work)  # Died during preparation, or after a completed cleanup.
        return
    info = read_json(journal)
    if not isinstance(info, dict) or info.get("version") != 1:
        raise ValueError(f"unrecognized transaction journal: {journal}")
    before, after = hash_map(info.get("before")), hash_map(info.get("after"))
    current = hashes(directory)
    if current != after or force_rollback:
        conflicts = []
        for split in SPLITS:
            if before[split] == after[split] or current[split] == before[split]:
                continue
            if current[split] != after[split]:
                conflicts.append(split)
                continue
            backup = work / (split + ".before")
            target = dataset_path(directory, split)
            if sha256(backup) != before[split] or sha256(target) != after[split]:
                raise ValueError(f"cannot safely roll back {split}; retained {work}")
            check_directory(directory, lock_fd)
            os.replace(backup, target)
            sync_directory(directory)
        if conflicts:
            raise ValueError(f"external change in {', '.join(conflicts)}; inspect retained {work}")
    cleanup(work)


def record_ids(additions):
    requested = {}
    for split, rows in additions.items():
        if not isinstance(rows, list):
            raise ValueError(f"{split} candidates must be a JSON array")
        for record in rows:
            rid = record.get("id") if isinstance(record, dict) else None
            if not isinstance(rid, str) or not rid.strip() or rid in requested:
                raise ValueError(f"missing or duplicate candidate ID in {split}: {rid!r}")
            requested[rid] = (split, record)
    if not requested:
        raise ValueError("provide at least one reviewed record")
    return requested


def canonical(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def record_digest(record):
    return hashlib.sha256(canonical(record).encode("utf-8")).digest()


def is_replay(existing, requested):
    found = set()
    for split, rows in existing.items():
        if not isinstance(rows, list):
            raise ValueError(f"{split} dataset must be a JSON array")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise ValueError(f"{split} contains a record without a string ID")
            rid = row["id"]
            if rid in requested:
                dest, candidate = requested[rid]
                if dest != split or rid in found or canonical(row) != canonical(candidate):
                    raise ValueError(f"existing ID {rid} has different content, split or multiplicity")
                found.add(rid)
    if found and len(found) != len(requested):
        raise ValueError("partial replay: only some candidate IDs are already present")
    return bool(found)


def stage(work, split, records, prior, expected_hash):
    target = dataset_path(work.parent, split)
    with target.open("rb") as source:
        mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)
        old = source.read()
    if hashlib.sha256(old).hexdigest() != expected_hash:
        raise ValueError(f"{split} changed during preparation")
    backup_path = work / (split + ".before")
    with backup_path.open("xb") as backup:
        os.fchmod(backup.fileno(), mode)
        backup.write(old)
        backup.flush()
        os.fsync(backup.fileno())
    if sha256(backup_path) != expected_hash:
        raise ValueError(f"backup readback failed for {split}")
    # The original array has already been parsed. Insert immediately before its
    # final whitespace and closing bracket, preserving all original bytes.
    end = len(old) - 1
    while end >= 0 and old[end] in b" \t\r\n":
        end -= 1
    if end < 0 or old[end] != ord("]"):
        raise ValueError(f"{split} is missing its closing array bracket")
    while end and old[end - 1] in b" \t\r\n":
        end -= 1
    staged = work / (split + ".after")
    with staged.open("xb") as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(memoryview(old)[:end])
        for i, row in enumerate(records):
            stream.write(b",\n" if prior or i else b"\n")
            encoded = json.dumps(row, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write(("  " + encoded.replace("\n", "\n  ")).encode("utf-8"))
        stream.write(memoryview(old)[end:])
        stream.flush()
        os.fsync(stream.fileno())
    del old
    digest = sha256(staged)
    parsed = read_json(staged)
    if (not isinstance(parsed, list) or len(parsed) != len(prior) + len(records)
            or any(record_digest(row) != expected for row, expected in zip(parsed, prior))
            or any(canonical(row) != canonical(expected) for row, expected in zip(parsed[len(prior):], records))):
        raise ValueError(f"staged {split} failed record-by-record readback")
    if sha256(staged) != digest:
        raise ValueError(f"staged {split} changed during readback")
    return digest, len(parsed)


def require_current(directory, expected):
    if hashes(directory) != expected:
        raise ValueError("dataset changed since the expected snapshot")


def file_version(path):
    status = path.lstat()
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns


def install(directory, lock_fd, before, prior, additions, totals):
    check_directory(directory, lock_fd)
    work = directory / WORKDIR
    work.mkdir(mode=0o700)
    try:
        sync_directory(directory)
        after = before.copy()
        for split, records in additions.items():
            if records:
                after[split], totals[split] = stage(work, split, records, prior[split], before[split])
        with (work / "journal.tmp").open("x", encoding="utf-8") as stream:
            json.dump({"version": 1, "before": before, "after": after}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(work / "journal.tmp", work / JOURNAL)
        sync_directory(work)
        expected = before.copy()
        for split in SPLITS:
            if additions[split]:
                staged = work / (split + ".after")
                if sha256(staged) != after[split]:
                    raise ValueError(f"staged {split} changed before install")
                target = dataset_path(directory, split)
                version = file_version(target)
                require_current(directory, expected)
                check_directory(directory, lock_fd)
                if file_version(target) != version:
                    raise ValueError(f"{split} changed while verifying the current datasets")
                os.replace(staged, target)
                sync_directory(directory)
                expected[split] = after[split]
        require_current(directory, after)
        check_directory(directory, lock_fd)
    except Exception:
        recover(directory, lock_fd, force_rollback=True)
        raise
    cleanup(work)
    return after


def run(args):
    directory = args.data_dir.resolve(strict=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        recover(directory, fd)
        before = hashes(directory)
        check_directory(directory, fd)
        if args.action == "baseline":
            return before
        baseline = hash_map(read_json(args.baseline))
        additions = {s: read_json(getattr(args, s)) if getattr(args, s) else [] for s in SPLITS}
        requested = record_ids(additions)
        existing = {s: read_json(dataset_path(directory, s)) for s in SPLITS}
        totals = {s: len(rows) for s, rows in existing.items()}
        if is_replay(existing, requested):
            require_current(directory, before)
            check_directory(directory, fd)
            return {"status": "already_applied", "added": dict.fromkeys(SPLITS, 0), "totals": totals, "sha256": before}
        if baseline != before:
            raise ValueError("baseline mismatch; recheck the current datasets before submitting this unit")
        from commit_checks import validate_additions
        validate_additions(existing, additions)
        # Only one large parsed dataset needs to be resident while its staged
        # copy is verified. Keep ordered per-record hashes of every old prefix.
        prior = {s: [record_digest(row) for row in existing[s]] for s in SPLITS if additions[s]}
        del existing
        verified_totals = totals.copy()
        after = install(directory, fd, before, prior, additions, verified_totals)
        added = {s: verified_totals[s] - totals[s] for s in SPLITS}
        return {"status": "committed", "added": added, "totals": verified_totals, "sha256": after}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("baseline", "apply"):
        command = commands.add_parser(action)
        command.add_argument("--data-dir", type=Path, required=True)
        if action == "apply":
            command.add_argument("--baseline", type=Path, required=True)
            for split in SPLITS:
                command.add_argument("--" + split, type=Path, metavar="CANDIDATES")
    try:
        print(json.dumps(run(parser.parse_args()), ensure_ascii=False))
    except (OSError, ValueError, ImportError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
