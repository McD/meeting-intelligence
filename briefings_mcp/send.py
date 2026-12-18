"""Send email to the user, and only the user, as one simple command.

Headless runs used to send with a compound shell command: write the body to a
temp file with a heredoc, read it back with `$(cat ...)`, pipe it into
`gws gmail +reply`. The permission rule `Bash(gws *)` only matches a command that
starts with `gws`, so those went to auto mode's classifier, which sometimes
blocked them (2026-10-14, and the 2026-10-20 `expand:` reply). A blocked reply is
a silent failure: the user asked for something and nothing arrived.

This helper gives every self-addressed send one shape that a narrow allow rule
can match (update.sh installs it):

    ~/.briefings/venv/bin/python3 -m briefings_mcp.send self  --subject S --html-file F
    ~/.briefings/venv/bin/python3 -m briefings_mcp.send self  --subject S --markdown-file F
    ~/.briefings/venv/bin/python3 -m briefings_mcp.send reply --message-id ID --html-file F
    ~/.briefings/venv/bin/python3 -m briefings_mcp.send nudge --digest-file F --index N --reply-message-id ID

It is deliberately narrower than gws:
- `self` always sends to MY_EMAIL from ~/.briefings_config; there is no --to.
- `reply` first checks that the message being replied to was sent by MY_EMAIL.
  gws +reply answers the original sender, so this keeps a reply from ever going
  to a third party on the thread.
- body files must live under ~/Briefings/, so it can't be pointed at other
  local files.
- `nudge` is the only path to anyone else. It sends the Nth pre-drafted nudge
  from an awaiting-digest file, taking recipient, subject and body from that
  file rather than the command line, and only when --reply-message-id is the
  user's own reply on that digest's thread. Raw `gws gmail +send` to other
  people used to be allowed by a blanket `Bash(gws *)` rule, so a run steered by
  a crafted email could have mailed anyone; removing that rule needs this.

Prints gws's JSON response (with `id` and `threadId`) on success, exit 0.
Exit 2 on a refused request, 1 on a send failure.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .cycle_plan import _my_email_from_config, _parse_gws_output
from .replies import parse_from_address

ALLOWED_ROOT = Path("~/Briefings").expanduser()


class Refused(Exception):
    pass


def body_path(raw: str, root: Optional[Path] = None) -> Path:
    """Resolve a body file and refuse anything outside `root` (symlinks resolved)."""
    root = root or ALLOWED_ROOT
    p = Path(raw).expanduser().resolve()
    if root.resolve() not in p.parents:
        raise Refused(f"body file must be under {root}: {raw}")
    if not p.is_file():
        raise Refused(f"body file not found: {raw}")
    return p


def check_reply_target(from_header: str, my_email: str) -> None:
    _, address = parse_from_address(from_header)
    if address.lower() != my_email.lower():
        raise Refused(f"message was sent by {address or 'unknown'}, not {my_email}; refusing to reply")


def _gws(gws: str, args: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run([gws, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, f"{type(e).__name__}: {e}"
    return p.returncode, p.stdout + (p.stderr if p.returncode else "")


def _message_meta(gws: str, message_id: str) -> tuple[str, str]:
    """Return (From header, threadId) for a message."""
    rc, out = _gws(gws, ["gmail", "users", "messages", "get", "--params", json.dumps({
        "userId": "me", "id": message_id, "format": "metadata", "metadataHeaders": ["From"]})])
    data = _parse_gws_output(out) or {}
    if rc != 0 or "error" in data:
        raise Refused(f"could not read message {message_id}: {out.strip()[:200]}")
    sender = ""
    for h in (data.get("payload") or {}).get("headers") or []:
        if (h.get("name") or "").lower() == "from":
            sender = h.get("value") or ""
            break
    return sender, data.get("threadId") or ""


def _message_from(gws: str, message_id: str) -> str:
    return _message_meta(gws, message_id)[0]


_ADDRESS = re.compile(r"^[^@\s,;<>\"']+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def load_nudge(digest_file: str, index: int, root: Optional[Path] = None) -> tuple[str, dict]:
    """Return (digest thread_id, nudge) for the 1-based `index` in an awaiting-digest file."""
    path = body_path(digest_file, root)
    if not path.name.endswith("-awaiting-digest.md"):
        raise Refused(f"not an awaiting-digest file: {path.name}")
    fields = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("thread_id", "nudges"):
            fields[key.strip()] = value.strip()
    try:
        nudges = json.loads(fields.get("nudges") or "[]")
    except ValueError:
        raise Refused(f"unreadable nudges in {path.name}")
    if not isinstance(nudges, list) or not 1 <= index <= len(nudges):
        raise Refused(f"no nudge #{index} in {path.name} ({len(nudges) if isinstance(nudges, list) else 0} drafted)")
    nudge = nudges[index - 1]
    if not isinstance(nudge, dict) or not all(isinstance(nudge.get(k), str) and nudge.get(k) for k in ("to", "subject", "body")):
        raise Refused(f"nudge #{index} is incomplete")
    if not _ADDRESS.match(nudge["to"].strip()):
        raise Refused(f"nudge #{index} recipient is not a single address: {nudge['to']!r}")
    if not fields.get("thread_id"):
        raise Refused(f"{path.name} has no thread_id")
    return fields["thread_id"], nudge


def check_nudge_trigger(from_header: str, reply_thread: str, digest_thread: str, my_email: str) -> None:
    check_reply_target(from_header, my_email)
    if reply_thread != digest_thread:
        raise Refused("the triggering reply is not on this digest's thread")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Email the user, or send a digest nudge the user asked for.")
    sub = ap.add_subparsers(dest="mode", required=True)
    s = sub.add_parser("self", help="new email to MY_EMAIL")
    s.add_argument("--subject", required=True)
    r = sub.add_parser("reply", help="reply on a thread to a message MY_EMAIL sent")
    r.add_argument("--message-id", required=True)
    n = sub.add_parser("nudge", help="send a pre-drafted digest nudge to its recipient")
    n.add_argument("--digest-file", required=True, help="the ~/Briefings/*-awaiting-digest.md file the reply belongs to")
    n.add_argument("--index", type=int, required=True, help="1-based nudge number from `send: N`")
    n.add_argument("--reply-message-id", required=True, help="the user's reply on the digest thread that asked for it")
    n.add_argument("--dry-run", action="store_true", help="pass --dry-run to gws; nothing is sent")
    for p in (s, r):
        body = p.add_mutually_exclusive_group(required=True)
        body.add_argument("--html-file")
        body.add_argument("--markdown-file", help="rendered with briefings_mcp.render (the follow-up/briefing renderer)")
        body.add_argument("--text-file")
        p.add_argument("--dry-run", action="store_true", help="pass --dry-run to gws; nothing is sent")
    args = ap.parse_args(argv)

    gws = os.environ.get("GWS") or "gws"
    my_email = _my_email_from_config()
    try:
        if not my_email:
            raise Refused("MY_EMAIL missing from ~/.briefings_config")
        if args.mode == "nudge":
            thread_id, nudge = load_nudge(args.digest_file, args.index)
            sender, reply_thread = _message_meta(gws, args.reply_message_id)
            check_nudge_trigger(sender, reply_thread, thread_id, my_email)
            cmd = ["gmail", "+send", "--to", nudge["to"].strip(), "--subject", nudge["subject"], "--body", nudge["body"]]
            html = False
        elif args.html_file:
            body, html = body_path(args.html_file).read_text(), True
        elif args.markdown_file:
            from .render import md_to_html
            body, html = md_to_html(str(body_path(args.markdown_file))), True
        else:
            body, html = body_path(args.text_file).read_text(), False
        if args.mode == "reply":
            check_reply_target(_message_from(gws, args.message_id), my_email)
            cmd = ["gmail", "+reply", "--message-id", args.message_id, "--body", body]
        elif args.mode == "self":
            cmd = ["gmail", "+send", "--to", my_email, "--subject", args.subject, "--body", body]
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    if html:
        cmd.append("--html")
    if args.dry_run:
        cmd.append("--dry-run")

    rc, out = _gws(gws, cmd)
    data = _parse_gws_output(out)
    if rc != 0 or data is None or "error" in data or (not args.dry_run and "id" not in data):
        print(f"SEND FAILED (rc={rc}): {out.strip()[:400]}", file=sys.stderr)
        return 1
    print(json.dumps(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
