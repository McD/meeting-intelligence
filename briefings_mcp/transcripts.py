"""Freshness check for transcript docs found by /follow-up Step 2.

A recurring calendar series keeps every earlier instance's "Notes by Gemini" doc
attached, so a new instance's event can carry last month's notes until Gemini
attaches today's. On 2026-12-02 a follow-up ran at 16:03, eight minutes before
that day's notes existed, took the only attachment (the 1 July notes) and sent a
follow-up for the July meeting. A Drive search on "modified today" has the same
hole. A doc only counts as this meeting's transcript if Drive says it was created
no earlier than FRESH_SLACK before the meeting started.

Usage (one standalone command, any number of doc ids):
    python -m briefings_mcp.transcripts --start 2026-12-02T15:00:00+00:00 <docId> [<docId> ...]

Prints one line per doc, FRESH, STALE or UNKNOWN, and uses only FRESH docs.
UNKNOWN means Drive couldn't be read, so the doc can't be trusted either.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta
from typing import Callable, Optional

from .cycle_plan import FetchError, _gws_json, parse_ts

# Gemini creates its doc when note-taking starts, which can be a few minutes
# before the scheduled start if people join early.
FRESH_SLACK = timedelta(minutes=30)


def is_fresh(created: datetime, start: datetime) -> bool:
    return created >= start - FRESH_SLACK


def fetch_doc(gws: str, file_id: str) -> dict:
    return _gws_json(gws, ["drive", "files", "get", "--params", json.dumps({
        "fileId": file_id, "fields": "name,createdTime", "supportsAllDrives": True})])


def verdicts(start: datetime, file_ids: list[str],
             fetch: Callable[[str], dict]) -> list[tuple[str, str, str]]:
    """Return (verdict, file_id, detail) for each doc, in the order given."""
    out = []
    for fid in file_ids:
        try:
            meta = fetch(fid)
        except FetchError as e:
            out.append(("UNKNOWN", fid, str(e)[:160]))
            continue
        created = parse_ts(meta.get("createdTime"))
        name = meta.get("name", "")
        if created is None:
            out.append(("UNKNOWN", fid, f"no createdTime for {name!r}"))
        elif is_fresh(created, start):
            out.append(("FRESH", fid, name))
        else:
            out.append(("STALE", fid, f"{name} (created {created.date().isoformat()}, before this meeting)"))
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check transcript docs were created for this meeting, not an earlier one.")
    ap.add_argument("--start", required=True, help="meeting start, ISO 8601 with offset (the plan's `start`)")
    ap.add_argument("file_ids", nargs="+")
    args = ap.parse_args(argv)

    start = parse_ts(args.start)
    if start is None:
        print(f"ERROR: unparseable --start {args.start!r}", file=sys.stderr)
        return 2
    gws = shutil.which("gws") or "/opt/homebrew/bin/gws"
    for verdict, fid, detail in verdicts(start, args.file_ids, lambda f: fetch_doc(gws, f)):
        print(f"{verdict} {fid} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
