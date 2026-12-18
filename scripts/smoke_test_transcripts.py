"""Smoke test for briefings_mcp.transcripts, the freshness check /follow-up Step 2 runs on
every Google Doc transcript candidate.

Guards the 2026-12-02 bug: a recurring series carried an earlier instance's Gemini notes,
and the follow-up used them as that day's transcript. No network; Drive is faked.
Run directly via `python scripts/smoke_test_transcripts.py`.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from briefings_mcp.cycle_plan import FetchError  # noqa: E402
from briefings_mcp.transcripts import verdicts  # noqa: E402

START = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)

DRIVE = {
    "today": {"name": "Weekly sync – 2026/12/02 – Notes by Gemini", "createdTime": "2026-12-02T16:11:19.984Z"},
    "last-instance": {"name": "Weekly sync – 2026/07/01 – Notes by Gemini", "createdTime": "2026-07-01T14:59:47.644Z"},
    "early-join": {"name": "Notes started 20 min early", "createdTime": "2026-12-02T14:40:00Z"},
    "too-early": {"name": "Created 45 min before", "createdTime": "2026-12-02T14:15:00Z"},
    "offset-tz": {"name": "Created in CET", "createdTime": "2026-12-02T16:05:00+01:00"},
    "no-created": {"name": "Odd doc"},
}


def fake_fetch(fid: str) -> dict:
    if fid == "gone":
        raise FetchError("gws error 404: File not found", missing=True)
    return DRIVE[fid]


def main() -> int:
    ids = ["last-instance", "today", "early-join", "too-early", "offset-tz", "no-created", "gone"]
    got = {fid: v for v, fid, _ in verdicts(START, ids, fake_fetch)}
    want = {"last-instance": "STALE", "today": "FRESH", "early-join": "FRESH", "too-early": "STALE",
            "offset-tz": "FRESH", "no-created": "UNKNOWN", "gone": "UNKNOWN"}
    order = [fid for _, fid, _ in verdicts(START, ids, fake_fetch)]

    failed = 0
    print("\n=== transcript freshness ===")
    for fid in ids:
        ok = got[fid] == want[fid]
        failed += not ok
        print(f"  [{'PASS' if ok else 'FAIL'}] {fid}: {got[fid]}" + ("" if ok else f" (want {want[fid]})"))
    ok = order == ids
    failed += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] verdicts keep input order")

    total = len(ids) + 1
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
