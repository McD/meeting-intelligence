"""JSONL ledger of decisions and commitments.

Per R1, the ledger lives at ~/.briefings/decisions.jsonl with mode 600 inside a 700 directory.
The MCP server (U4) is the read path for external agents; commands/briefing.md reads the JSONL
inline; commands/follow-up.md is the sole writer for new entries. v1 is single-writer, so no
locking.

Writes are mostly append-only. Phase 2 removed `update_why` when the Why? capture loop was
retired. Phase 3 deliberately walks that back for one specific field: `update_commitment_state`
mutates a commitment entry's `state` so the actions tracker digest's reply-keyword updates
(`done:`, `drop:`) can persist. All other fields remain append-only. The atomic-rewrite shape
(tmp file + os.replace) is safe under the single-writer guarantee; supersede-event alternatives
push reconciliation into every reader for negligible gain.

Phase 4 adds a dedup-on-write guard in `append`: commitment entries whose `source_meeting` +
`summary` (exact or first-60-char-prefix) already match a recent entry are silent-skipped.
Prevents /follow-up --force re-runs from accumulating duplicate copies of the same action item.
The companion `scripts/dedup_ledger.py` cleans up duplicates already on disk.

`append` also applies the user's transcription corrections (`corrections.json` beside the
ledger) so a misheard product name doesn't split one topic into two tags.
`scripts/apply_corrections.py` applies them to entries already on disk.

`purge_older_than` deletes whole entries past a retention window. The scheduler's Monday
housekeeping calls it with 60 days, because Google's Workspace AI Tools Addendum (enforced
from 2027-02-01) bars keeping data derived from Workspace indefinitely. Every reader looks
back 60 days or less, so the purge never removes anything a briefing or digest would show.
"""

from __future__ import annotations

import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from . import schema

LEDGER_DIR = Path.home() / ".briefings"
LEDGER_PATH = LEDGER_DIR / "decisions.jsonl"

_DIR_MODE = 0o700
_FILE_MODE = 0o600


@contextmanager
def _restricted_umask():
    """Force mode-077 umask around create operations so freshly-made paths inherit 600/700,
    matching the umask 077 pattern at scripts/scheduler.sh:13.
    """
    old = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(old)


def _ensure_paths() -> None:
    """Create the ledger directory and file if missing, with mode 700 / 600."""
    with _restricted_umask():
        LEDGER_DIR.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
        if not LEDGER_PATH.exists():
            LEDGER_PATH.touch(mode=_FILE_MODE)
    # Belt-and-suspenders: enforce modes even if the paths pre-existed with looser permissions.
    os.chmod(LEDGER_DIR, _DIR_MODE)
    os.chmod(LEDGER_PATH, _FILE_MODE)


_CORRECTED_FIELDS = ("summary", "why", "why_notes")


def load_corrections(directory: Path | None = None) -> dict[str, str]:
    """Read `corrections.json` beside the ledger: {"misheard word": "right word"}.

    Kept outside the repo because the words are usually real product or company names.
    Missing or unreadable file means no corrections.
    """
    path = (directory or LEDGER_DIR) / "corrections.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f"WARN: ignoring {path}: {exc}", file=sys.stderr)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k).lower(): str(v) for k, v in data.items() if k and v}


def _match_case(original: str, replacement: str) -> str:
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement.lower()


def apply_corrections(entry: dict, corrections: dict[str, str] | None = None) -> dict:
    """Return a copy of `entry` with transcription corrections applied.

    Topic tags that equal a wrong word are renamed (and deduped); whole-word matches in the
    free-text fields are replaced, keeping the original capitalisation.
    """
    if corrections is None:
        corrections = load_corrections()
    if not corrections:
        return entry

    fixed = dict(entry)
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(w) for w in corrections) + r")\b", re.IGNORECASE
    )
    for field in _CORRECTED_FIELDS:
        if isinstance(fixed.get(field), str):
            fixed[field] = pattern.sub(
                lambda m: _match_case(m.group(0), corrections[m.group(0).lower()]),
                fixed[field],
            )
    if isinstance(fixed.get("topics"), list):
        topics: list = []
        for tag in fixed["topics"]:
            if isinstance(tag, str) and tag.lower() in corrections:
                tag = corrections[tag.lower()].lower()
            if tag not in topics:
                topics.append(tag)
        fixed["topics"] = topics
    return fixed


_DEDUP_SCAN_LIMIT = 50  # Last-N entries scanned by dedup-on-write (Phase 4).
_DEDUP_PREFIX_LEN = 60  # Prefix length for near-duplicate summary matching.


def _is_duplicate_commitment(entry: dict) -> bool:
    """Phase 4 dedup-on-write: scan the last few ledger entries for a near-duplicate.

    A commitment is a near-duplicate when an existing entry shares its `source_meeting`,
    has `type == "commitment"`, and matches the summary exactly OR on the first 60 chars.
    Decisions are never deduped here; the first commitment for a meeting is never a duplicate.

    Fails open: any error reading the ledger returns False so the append proceeds. Better to
    write a possible duplicate than to silently drop data.
    """
    if entry.get("type") != "commitment":
        return False
    source_meeting = entry.get("source_meeting")
    summary = entry.get("summary") or ""
    if not source_meeting or not summary:
        return False
    if not LEDGER_PATH.exists():
        return False

    new_prefix = summary[:_DEDUP_PREFIX_LEN]
    try:
        # Tail the last N lines — cheap on a small ledger, bounded on a growing one.
        with open(LEDGER_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
        for raw in reversed(lines[-_DEDUP_SCAN_LIMIT:]):
            stripped = raw.strip()
            if not stripped:
                continue
            existing = json.loads(stripped)
            if existing.get("type") != "commitment":
                continue
            if existing.get("source_meeting") != source_meeting:
                continue
            existing_summary = existing.get("summary") or ""
            if existing_summary == summary:
                return True
            # Prefix-of-prefix match: catches Claude rephrasings where one summary
            # is a substring extension of another (e.g. "Send memo" vs "Send memo by Friday").
            # Both prefixes truncated at 60 chars; one starting-with the other is enough.
            existing_prefix = existing_summary[:_DEDUP_PREFIX_LEN]
            if existing_prefix and new_prefix and (
                existing_prefix.startswith(new_prefix)
                or new_prefix.startswith(existing_prefix)
            ):
                return True
    except (OSError, json.JSONDecodeError):
        return False

    return False


def append(entry: dict) -> None:
    """Validate entry against schema, then write one JSON line and fsync.

    Raises schema.SchemaError before any write happens on invalid input — the ledger remains
    untouched. v1 is single-writer (commands/follow-up.md), so no file locking.

    Phase 4: if `entry` is a commitment that already exists for the same source_meeting (by
    exact or 60-char-prefix summary match against the last 50 entries), the write is a
    silent no-op. The caller doesn't need to know; the digest stops showing duplicate
    actions on /follow-up --force re-runs.
    """
    entry = apply_corrections(entry)
    schema.validate(entry)
    if _is_duplicate_commitment(entry):
        return
    _ensure_paths()
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
    with open(LEDGER_PATH, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def _rewrite(lines_out: list[str]) -> None:
    """Replace the ledger with `lines_out` via a tmp file in the same directory plus
    os.replace, so a crash mid-write leaves the old file intact."""
    tmp_path = LEDGER_PATH.with_suffix(".jsonl.tmp")
    with _restricted_umask():
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.writelines(lines_out)
            f.flush()
            os.fsync(f.fileno())
    os.chmod(tmp_path, _FILE_MODE)
    os.replace(tmp_path, LEDGER_PATH)


def update_commitment_state(entry_id: str, new_state: str) -> bool:
    """Mutate one commitment entry's `state` field in place.

    Used by the actions tracker digest's reply-keyword flow (Phase 3 / `done:`, `drop:`). Only
    commitment entries are mutable; decision entries (and any other future types) are rejected.
    Returns True on a successful update, False when no entry matched the id (the ledger file is
    left untouched in that case).

    The whole file is rewritten atomically via a tmp file in the same directory plus os.replace.
    Safe under the single-writer guarantee documented in the module docstring. See `append` for
    the append-only contract for all other fields.

    Raises schema.SchemaError when `new_state` is not in COMMITMENT_STATES, or when the matched
    entry's type is not "commitment". Raises FileNotFoundError when the ledger file does not yet
    exist (caller should not be asking for updates against a ledger that has never been written).
    """
    if new_state not in schema.COMMITMENT_STATES:
        raise schema.SchemaError(
            f"new_state {new_state!r} not in {sorted(schema.COMMITMENT_STATES)}"
        )
    if not LEDGER_PATH.exists():
        raise FileNotFoundError(LEDGER_PATH)

    matched = False
    lines_out: list[str] = []
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        for raw_line in f:
            stripped = raw_line.strip()
            if not stripped:
                lines_out.append(raw_line)
                continue
            entry = json.loads(stripped)
            if entry.get("id") == entry_id:
                if entry.get("type") != "commitment":
                    raise schema.SchemaError(
                        f"entry {entry_id!r} is type {entry.get('type')!r}, expected 'commitment'"
                    )
                matched = True
                entry["state"] = new_state
                lines_out.append(
                    json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
            else:
                # Preserve untouched entries byte-for-byte so a state update doesn't reformat
                # the rest of the ledger.
                lines_out.append(raw_line if raw_line.endswith("\n") else raw_line + "\n")

    if not matched:
        return False

    _rewrite(lines_out)
    return True


def update_commitment_owner(entry_id: str, new_owner: str) -> bool:
    """Mutate one commitment entry's `owner` field in place.

    Used by the digest's `not-mine: N[ → <name>]` reply keyword to correct
    over-attribution (e.g. an item whose owner the extractor stamped as the user
    but which is actually someone else's, or genuinely unassigned). Only
    commitment entries are mutable; decision entries are rejected.

    Returns True on a successful update, False when no entry matched the id.
    Atomic-rewrite shape matches `update_commitment_state` — safe under the
    single-writer guarantee.

    Raises schema.SchemaError when `new_owner` is empty (use "unassigned" if you
    want to clear ownership without conflating with a real name), or when the
    matched entry's type is not "commitment". Raises FileNotFoundError when the
    ledger does not yet exist.
    """
    if not isinstance(new_owner, str) or not new_owner.strip():
        raise schema.SchemaError(
            "new_owner must be a non-empty string (use 'unassigned' to clear ownership)"
        )
    if not LEDGER_PATH.exists():
        raise FileNotFoundError(LEDGER_PATH)

    matched = False
    lines_out: list[str] = []
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        for raw_line in f:
            stripped = raw_line.strip()
            if not stripped:
                lines_out.append(raw_line)
                continue
            entry = json.loads(stripped)
            if entry.get("id") == entry_id:
                if entry.get("type") != "commitment":
                    raise schema.SchemaError(
                        f"entry {entry_id!r} is type {entry.get('type')!r}, expected 'commitment'"
                    )
                matched = True
                entry["owner"] = new_owner.strip()
                lines_out.append(
                    json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
            else:
                lines_out.append(raw_line if raw_line.endswith("\n") else raw_line + "\n")

    if not matched:
        return False

    _rewrite(lines_out)
    return True


def purge_older_than(days: int, now: datetime | None = None) -> int:
    """Delete every entry whose `created_at` is more than `days` days before `now`.

    Returns the number of entries removed; the file is left untouched when that is 0.
    Entries whose `created_at` won't parse are kept: losing data to a format quirk is
    worse than keeping one entry too long. Kept lines are preserved byte-for-byte.
    Atomic rewrite, safe under the single-writer guarantee.
    """
    if days < 1:
        raise ValueError(f"days must be >= 1, got {days}")
    if not LEDGER_PATH.exists():
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)

    removed = 0
    lines_out: list[str] = []
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        for raw_line in f:
            stripped = raw_line.strip()
            if not stripped:
                continue
            created = json.loads(stripped).get("created_at", "")
            try:
                created_dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
            except (AttributeError, TypeError, ValueError):
                created_dt = None
            if created_dt is not None and created_dt < cutoff:
                removed += 1
                continue
            lines_out.append(raw_line if raw_line.endswith("\n") else raw_line + "\n")

    if removed:
        _rewrite(lines_out)
    return removed


def iter_entries(since: date | None = None) -> Iterator[dict]:
    """Stream ledger entries in append order. If since is given, skip entries whose
    created_at date is earlier than since.

    Reads line-by-line so it stays cheap on a growing ledger. Malformed lines raise rather
    than silently skipping — corruption is louder than a quiet miss.
    """
    if not LEDGER_PATH.exists():
        return
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            if since is not None:
                created_at = entry.get("created_at", "")
                # Python 3.9 fromisoformat doesn't accept trailing 'Z' — normalise per scheduler.sh:86.
                normalised = created_at.replace("Z", "+00:00") if created_at.endswith("Z") else created_at
                entry_date = datetime.fromisoformat(normalised).date()
                if entry_date < since:
                    continue
            yield entry
