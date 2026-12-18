# Changelog

All notable changes to meeting-intelligence are noted here. The format is loosely based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions track the
`.claude-plugin/plugin.json` manifest.

## Unreleased

### Changed

- **Least-privilege Google access.** `briefings-gws-login` (installed to
  `~/.local/bin`) signs `gws` in with Calendar, Gmail, Drive and Docs read plus
  Gmail send, instead of the broad default. Use it instead of plain
  `gws auth login`, which would restore broad access; the expiry alert now says
  so. The Claude allow rules installed by `update.sh` and `install.sh` drop
  blanket `gws`, `python3` and `curl` for read-only `gws` commands.
- **Digest nudges go through the send helper** (`briefings_mcp.send nudge`).
  It reads recipient, subject and body from the awaiting-digest file and
  refuses unless the trigger is your own reply on that digest's thread, so
  nothing else can make the system email another person. Raw
  `gws gmail +send` is no longer used by any command.
- **Ledger entries older than 60 days are now deleted** (`ledger.purge_older_than`).
  The Monday housekeeping runs it after auto-expiry, then drops the
  `decisions.db` cache so purged entries don't linger there, and the weekly
  health email reports the count. Google's Workspace AI Tools Addendum,
  enforced from 2027-02-01, bars keeping data derived from Workspace
  indefinitely. Every ledger reader already looks back 60 days or less, so
  briefings and digests are unaffected; searching the ledger for older
  decisions is what goes. Export anything you want to keep before upgrading.
  The 30-day file cleanup also covers `~/Briefings/.outbox` and `.tmp` now.
- **Scheduler decisions moved from prose to code** (`briefings_mcp/cycle_plan.py`).
  Which events are real meetings, which already have a follow-up, whether the
  75-minute transcript grace has passed, which awaiting threads have an
  unprocessed reply, and which state files have expired are now computed by
  one tested helper. The scheduler uses it as the pre-flight gate, so Claude
  only wakes for a meeting that needs a follow-up or a thread with a new reply
  (it used to wake for any awaiting file, about 96 runs a day). `/follow-up`
  runs the same helper and obeys its plan, with a by-hand fallback. Fixes the
  2026-10-20 bug where a pre-meeting briefing's state file suppressed a 1:1
  follow-up, and retires the "delta gate" drift for good.
- **Weekly health summary is an email** (`briefings_mcp/health.py`). The
  Slack-only version had been dropped silently since Slack was disabled on
  2026-08-05. It now lists failures, the week's ATTENTION flags, state-file
  problems and housekeeping, and its subject says whether anything needs a look.

### Fixed

- Replying `extend` to a transcript request now records a watermark, so the
  reply is no longer re-read every cycle with the 7-day expiry pushed forward
  forever.
- `/follow-up` Step 0 dispatches `YYYY-MM-DD-1000-awaiting-digest.md` (no
  trailing dash) to the digest branch by rule rather than by luck.
- A half-written Gmail draft in an awaiting thread no longer counts as a reply,
  and a bot send whose id wasn't recorded no longer reads as a new reply (which
  could have made the bot answer itself every cycle).

### Added

- **ATTENTION channel** (`briefings_mcp/attention.py`). Headless runs flag
  problems with the system itself on `ATTENTION:` lines; the scheduler emails
  them (same point at most once a week, at most two emails a day) and records
  every one for the weekly email.
- **`MY_NAME` config field** — optional entry in `~/.briefings_config`. Widens the
  `/digest` "Yours" matcher so commitments recorded under your display name
  (e.g. "Jane Doe") get attributed correctly. Falls back to the local-part of
  `MY_EMAIL` if absent. `install.sh` prompts for it as a third question.
- **`not-mine: N` and `not-mine: N → <name>` digest reply keywords** — disown
  a Yours item the extractor over-attributed to you, optionally reassigning to
  a named person. Backed by a new `briefings_mcp.ledger.update_commitment_owner`
  mutator with the same atomic-rewrite shape as `update_commitment_state`.
- **`drop-owed: N` digest reply keyword** — drop an Owed-to-you item that was
  captured as a commitment but is actually FYI noise. Symmetric counterpart to
  `drop: N` for the other section.
- **Per-section digest cap** — `## Yours` and `## Owed to you` are now sorted
  newest-first and capped at 15 items each. The overflow count is surfaced in
  an italic "…and N more older items hidden" line so suppressed items remain
  visible-by-inference. Older items become visible as you prune the recent
  ones with `done:` / `drop:` / `not-mine:` / `drop-owed:`.
- **Slack done-detection** — `/digest` Step 2's pre-marking now also searches
  Slack via the `slack_search_public_and_private` MCP tool, in addition to
  the existing Gmail sent-items search. Applies to both `mine` items (looks
  for the user's own Slack messages mentioning the commitment's keywords) and
  `owed` items (looks for the owner's Slack messages). Mirrors the cross-
  source signal that `/briefing` already uses for attendee context.
- **Upcoming-meeting cross-reference** — `/digest` Step 2 now fetches the
  user's calendar for the next 14 days in one call, and annotates each item
  with `next_meeting: {name, date}` when one of its attendees has an event
  with the user in that window. Renders as an indented italic
  `*Next: <event> on <DD Mon>*` line below the item, giving the user a
  natural in-person moment to act on it.
- **`done-owed: N` digest reply keyword** — symmetric counterpart to `done: N`
  for the Owed-to-you section. Pairs with the new Slack pre-marking: the
  digest flags `*done?*` on an Owed item, the user confirms via
  `done-owed: N`, ledger entry transitions to `state: "done"`.
- **`research: <query>` reply keyword on every outbound email** — briefings,
  follow-ups, and digests now all accept a `research:` reply that runs web
  research via the `WebSearch` / `WebFetch` MCP tools and replies with a
  200–800 word synthesized answer on the same Gmail thread (mirrored to
  Slack). Works without a transcript — the right tool for "tell me more about
  this company / topic / person" replies that `expand:` could not service.
- **Briefings now create an awaiting-reply state file** at
  `~/Briefings/YYYY-MM-DD-HHmm-awaiting-reply-briefing-<slug>.md`, mirroring
  the existing follow-up state-file shape. The dispatcher in
  `commands/follow-up.md` Step 0 handles briefing-thread replies without
  modification (the `-awaiting-reply-` basename check matches both filenames).
  Pre-meeting replies asking for context now have a place to land.
- **Consistent HTML renderer across all three email types.**
  `commands/briefing.md` Step 7 was upgraded to the same renderer used by
  follow-ups and digests — italic, numbered lists, bulleted lists, links,
  bold all render identically across every email this system sends. Reply
  footers use the same `---` separator and bullet shape across briefing,
  follow-up, and digest.
- **`expand:` and `quote:` fail gracefully on briefing threads** (which have
  no transcript). The dispatcher now responds with a one-line nudge
  suggesting `research:` instead, rather than the older "transcript no longer
  available" wording that implied the transcript had been deleted.
- **`docs/README.md`** — short note framing the `docs/` folder as build-time
  working notes rather than authoritative product documentation.

### Changed

- **Genericised hardcoded identity strings** in `commands/digest.md` and
  `commands/follow-up.md`. The matcher now reads `MY_NAME` from config instead
  of literal first-name fallbacks; example strings in the bot-vs-user
  disambiguation and Teams transcript notes use generic placeholders. No
  behaviour change for installs that set `MY_NAME` to their actual full name.
- **Tighter `/follow-up` action-item extraction.** Step 3's prompt now
  explicitly excludes personal logistics, generic intentions, and passing
  mentions from action items, and explicitly assigns `owner` to the doer rather
  than to whoever's name appears in the action body. Step 4's ledger-write
  block repeats the owner rule at the durable boundary. Past extractions are
  cleanable via `not-mine:` / `drop-owed:`; the prompt change reduces the
  inflow of those items at source.
- **Digest filter skips unassigned owners.** Items with `owner` empty or equal
  to `"unassigned"` are filtered out of both Yours and Owed-to-you (kept in
  the ledger for audit; suppressed from the rendered digest).
- **Digest reply dispatcher parses every line, not just the first.** Step 5
  of `commands/follow-up.md` previously took only the first non-empty,
  non-quoted line and matched a single keyword. A reply like
  `done: 1, 3\ndone-owed: 2, 5` silently dropped the second line. The
  dispatcher now walks every line, classifies each independently, and
  aggregates the results into a single ack reply with one section per
  recognized keyword. The watermark is written once up-front (was: per
  keyword, with `send:` reversed) so a crash mid-execution can't double-fire
  any action. Unrecognized lines are listed in a `**Didn't recognize:**`
  section of the same ack rather than triggering a separate clarification
  email. Terminators (`cancel` / `skip` / `no` / standalone `done`) still
  override everything else.
- **`/digest` Step 2a is now aggressive about done-detection**, with three
  sources (Gmail, Slack, calendar history) and a `done_evidence` snippet
  rendered alongside `*done?*` so the user can confirm in seconds. Prior
  spec told the LLM "conservative wins — false positives erode trust";
  the inversion is intentional. False negatives (an actioned item sits
  stale week after week) were eroding trust more than false positives
  would. Calendar history is a new third signal: verbal-resolution
  commitments ("speak to X", "follow up with X", "call X") trip `done?`
  if the user has met with X since `created_at`. The calendar fetch is
  widened to span `earliest created_at → now+14d` and shared between
  Step 2a (past) and Step 2b (future). Items where all three sources
  fail are now counted and surfaced in the Slack heads-up as
  `(N couldn't be auto-checked)`.

### Changed

- **fastmcp 3.4 → 4.1** (2026-10-14; supersedes Dependabot's `<5` bump). The
  MCP SDK underneath moves 1.29 → 2.3. Verified by building a fresh venv and
  diffing raw stdio JSON-RPC responses from both versions against the live
  ledger across protocol versions 2024-11-05 through 2025-11-25: tool schemas,
  results, null returns and error paths are identical apart from the pydantic
  docs URL inside validation errors. Floor is 4.1 because that is what was
  tested. `smoke_test_u4_boot.sh` now accepts `VENV_PY=` to test another venv.

### Fixed

- **MCP tools no longer fail after 10 seconds idle** (2026-10-15). FastMCP runs
  tools on worker threads that retire after 10s idle, and the cached in-memory
  SQLite connection was tied to the thread that built it, so any later call
  failed with "SQLite objects created in a thread can only be used in that same
  thread" until the server restarted. Present since v1 under fastmcp 3 as well;
  the 4.1 restart just exposed it. The connection is now shared across threads
  behind a lock; tool results are unchanged.
- **The SQLite cache can no longer serve stale entries** (2026-10-15).
  `decisions.db` now records the `decisions.jsonl` mtime it was built from and is
  reused only on an exact match. Before, any cache newer than the JSONL was
  trusted, so restoring an older backup, or an append landing mid-rebuild, could
  leave the server serving the wrong entries until the next append. Each server
  process also writes its own temp file, so two Claude sessions rebuilding at once
  no longer break each other's save. An existing cache is rebuilt once on upgrade.
- **Token expiry is flagged a month ahead** (2026-10-14). From 335 days after
  the Keychain token was last written (its own `mdat`, so renewing resets it),
  the scheduler emails a renewal reminder at most once a week, plus a banner.
  Digest `.sent` markers are now included in the 30-day cleanup.
- **Headless runs survive Claude login expiry** (2026-10-14). The scheduler
  reads a one-year `claude setup-token` token from the login Keychain and
  passes it as `CLAUDE_CODE_OAUTH_TOKEN`. The auth-failure classifier now
  matches `Failed to authenticate: OAuth session expired`, which had slipped
  through to the generic branch for 30 hours of the 2026-10-13 outage.
- **A failed digest send is retried instead of counted as delivered**
  (2026-10-14). `/digest` writes `-1000-digest.sent` only after Gmail returns
  a message id; the scheduler gate, `/digest` Step 0 and the liveness check key
  on it. The 2026-10-08 tracker was lost because the pre-send `.md` counted.
- **Threaded replies work again on gws 0.22** (2026-10-14). `expand:`,
  `quote:`, `research:` responses and digest acks use `gws gmail +reply`;
  `+send --thread-id` no longer exists.
- **Scheduler log keeps history** (2026-10-14). It rotates to
  `scheduler.log.1` at 500 KB instead of trimming to the last 500 lines.
- **Setup scripts no longer re-add an ignored `Write()` permission rule**
  (2026-10-14); they add the equivalent `Edit()` rule.

- **Digest numbering resets across items in the rendered email.** The
  `md_to_html` renderer closed the `<ol>` on every indented continuation line
  (e.g. `*Next: …*`) and every blank line inside a list, so each numbered
  item with a continuation — and every Nudge draft, which has blank lines
  between header and body — became its own `<ol>` starting at 1. Reply
  keywords like `done: 3` therefore couldn't reliably target an item.
  Indented non-list lines now fold into the preceding `<li>` with a `<br>`
  separator, and blank lines inside a list defer the close until a heading
  or unindented prose is reached.
- **Digest meeting names render cleanly from `meeting_title`.** Commitments
  now persist the calendar event's original `summary` (e.g.
  `"AI Proposal Review (Data Tools)"`, `"1:1 Mark / Cedric"`) as
  `meeting_title` on the ledger entry. `/digest` uses this verbatim when
  rendering the `<meeting name>` slot, instead of slugifying or relying on
  LLM judgement to invert the slug back into a readable title. A new
  `briefings_mcp.format.pretty_meeting_title` helper handles the fallback for
  legacy entries written before `meeting_title` was captured — strips the
  date prefix, converts kebab to spaces, restores common acronyms (`AI`,
  `SC`, `McD`, `ScreenCloud`), and folds `1 1` into `1:1`.

## [0.2.0] — 2026-05-19

### Added

- **Decision ledger.** Append-only JSONL at `~/.briefings/decisions.jsonl` (mode 600
  inside a mode-700 directory) records decisions and commitments coming out of every
  follow-up. Single source of truth for "what did we last decide with these people".
- **SITREP brief shape.** `/briefing` now opens with a single-word verdict heading
  (`DECIDE-TODAY`, `DELEGATE`, `DEFER`, `DECLINE`, `PREP-HARD`, `LOW-STAKES`,
  `MOVE-ASYNC`) followed by `Trap:`, `Delta:`, `Comment:`, and — for external/mixed
  meetings only — `Counterparty:` sections. The fuller attendee/document/transcript
  detail follows underneath as a `## Detail` body. Designed to scan in 30 seconds.
- **Counterparty honesty label.** When Gmail/Drive/transcript signal is thin, the
  Counterparty section opens with the literal label *"Limited counterparty signal —
  first known interaction; role assumptions only"* rather than inventing detail.
- **Why-capture loop.** `/follow-up` now classifies extracted items as decisions or
  commitments, appends them to the ledger, and for high-stakes entries attaches a
  numbered "Why?" prompt to the follow-up email. The scheduler polls Gmail for replies
  on `*-awaiting-why-*.md` state files, parses `N: <reason>` lines (quoted text
  stripped), and folds the reasons back into the ledger.
- **Read-only MCP server.** `briefings_mcp` exposes three tools — `search_decisions`,
  `get_decision_by_id`, `list_attendees` — over stdio so Claude Desktop, Claude Code
  in unrelated projects, and other MCP consumers can query the corpus. Registered via
  `claude mcp add briefings --scope user`. SQLite cache at `~/.briefings/decisions.db`
  rebuilds on JSONL mtime change; cold start is sub-second.
- **`LOOKBACK_DAYS` config.** New entry in `~/.briefings_config` controls the
  `Delta:` section's lookback window. Default 60 days; surfaces quarterly cycles
  without dredging up stale context.
- **`scripts/verify-v1.sh`.** End-to-end smoke test covering file-system layout,
  package import, MCP registration, U3 + U4 unit smoke tests, and a fixture-ledger
  MCP-query roundtrip. `--with-email` flag adds a follow-up reply test against
  `MY_EMAIL`.

### Changed

- **`install.sh`** adds a new Step 10 that installs Python (via Homebrew if no
  Python ≥3.10 is on PATH), creates a dedicated runtime venv at
  `~/.briefings/venv`, editable-installs the `briefings_mcp` package so
  `git pull` propagates code changes without re-install, initialises the ledger
  file and `LOOKBACK_DAYS=60` config entry, and registers the MCP server. All
  new steps are idempotent — `~/.briefings/decisions.jsonl` is never truncated
  on re-run, the LOOKBACK_DAYS line is never double-appended, and
  `claude mcp add` is skipped if the server is already registered.
- **`update.sh`** refreshes the editable install after `git pull` and re-validates
  the MCP registration.

### Notes

- Runtime layout: a dedicated venv at `~/.briefings/venv` rather than
  `pip install --user` (PEP 668 blocks it on brew Python) or `uv tool install`
  (uv isn't yet a baseline dependency). Editable install means `update.sh`
  doesn't have to re-install on every code change.
- Schema additions are additive only: future fields can be added without breaking
  the JSONL ledger, and the SQLite index regenerates from JSONL on demand.

## [0.1.0] — 2026-04-13

- Initial release: `/briefing` and `/follow-up` slash commands, a `scheduler.sh`
  fired by launchd every 15 minutes, multi-source context (Gmail, Drive, Slack,
  prior transcripts), and email + Slack delivery.
