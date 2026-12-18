"""Smoke test for briefings_mcp.ledger.purge_older_than, the 60-day retention purge the
scheduler's Monday housekeeping runs (Google's Workspace AI Tools Addendum, enforced from
2027-02-01, bars keeping Workspace-derived data indefinitely).

Runs against a throwaway ledger in a temp dir; the real ~/.briefings is never touched.
Run directly via `python scripts/smoke_test_purge.py`.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from briefings_mcp import ledger  # noqa: E402

NOW = datetime(2027, 2, 1, 9, 0, tzinfo=timezone.utc)


def _entry(entry_id: str, created_at) -> str:
    return json.dumps({"id": entry_id, "type": "decision", "summary": f"Example {entry_id}",
                       "created_at": created_at}) + "\n"


def _iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check(name: str, got, want, results: list[bool]) -> None:
    ok = got == want
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" — got {got!r}, want {want!r}"))


def main() -> int:
    results: list[bool] = []
    with tempfile.TemporaryDirectory() as tmp:
        ledger.LEDGER_DIR = Path(tmp)
        ledger.LEDGER_PATH = Path(tmp) / "decisions.jsonl"

        print("\n=== purge_older_than(60) ===")
        lines = [
            _entry("old", _iso(90)),
            _entry("just-over", _iso(60.01)),
            _entry("just-under", _iso(59.99)),
            "\n",
            _entry("fresh", _iso(1)),
            _entry("offset-tz", (NOW - timedelta(days=61)).isoformat()),
            _entry("naive", (NOW - timedelta(days=61)).replace(tzinfo=None).isoformat()),
            _entry("garbled", "not a date"),
            _entry("null-date", None),
            _entry("last-no-newline", _iso(2)).rstrip("\n"),
        ]
        ledger.LEDGER_PATH.write_text("".join(lines), encoding="utf-8")
        os.chmod(ledger.LEDGER_PATH, 0o644)

        removed = ledger.purge_older_than(60, now=NOW)
        kept = [json.loads(l)["id"] for l in ledger.LEDGER_PATH.read_text().splitlines() if l.strip()]
        _check("removes the four entries past 60 days", removed, 4, results)
        _check("keeps recent and unparseable entries in order", kept,
               ["just-under", "fresh", "garbled", "null-date", "last-no-newline"], results)
        _check("kept lines are byte-identical", ledger.LEDGER_PATH.read_text().splitlines()[0],
               lines[2].rstrip("\n"), results)
        _check("file ends with a newline", ledger.LEDGER_PATH.read_text().endswith("\n"), True, results)
        _check("rewritten file is mode 600", oct(ledger.LEDGER_PATH.stat().st_mode & 0o777), "0o600", results)
        _check("no tmp file left behind", ledger.LEDGER_PATH.with_suffix(".jsonl.tmp").exists(), False, results)

        print("\n=== nothing to purge ===")
        mtime = ledger.LEDGER_PATH.stat().st_mtime_ns
        _check("returns 0", ledger.purge_older_than(60, now=NOW), 0, results)
        _check("leaves the file untouched (cache stays valid)", ledger.LEDGER_PATH.stat().st_mtime_ns, mtime, results)

        print("\n=== edge cases ===")
        ledger.LEDGER_PATH.unlink()
        _check("missing ledger returns 0", ledger.purge_older_than(60, now=NOW), 0, results)
        try:
            ledger.purge_older_than(0)
            _check("days=0 is refused", "no error", "ValueError", results)
        except ValueError:
            _check("days=0 is refused", "ValueError", "ValueError", results)

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
