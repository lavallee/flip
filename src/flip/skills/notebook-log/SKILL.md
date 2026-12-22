---
name: notebook-log
description: Session hygiene for a working episode — invoke around every LLM run, research sweep, or extended work burst inside a notebook.
---

# notebook-log

The reasoning chain is evidence too. One session record per working episode;
promote what matters out of it before the episode ends.

## Orient cheaply first

`flip show` → `HANDOFF.md` → targeted `flip open <id>`, in that order — cold
orientation by reading pages cost ~40K tokens on a 507-page notebook.
Generated `index.md` files are directory listings, never reading material
(`references/index.md` alone measured 73KB). At scale, narrow before you
read: `flip question list --status open`, `flip claim list --status
needs-2nd`, `flip source list` — then open only the pages this episode
touches.

**Directives come first.** When `flip next` or `flip show` opens with a
`DIRECTIVES` block, those lines are standing instructions from a person about
how this notebook is to be worked. Follow every one for the whole episode. Never
withdraw one a person set; if a directive blocks the work, say so in the log and
stop there. `flip directive list` shows them again.

Use `flip cli` for current syntax. Set `FLIP_ACTOR` before opening the session;
the explicit `--actor` flag overrides it for one command.

## Checklist

1. **Open the session before the work.**
   ```bash
   export FLIP_ACTOR="agent:<name>"
   flip session start <slug> --model <model> --tools <tool> --tools <tool>
   ```
   It prints the session page path (`sessions/<UTC stamp>-<slug>.md` — an
   entity page, `type: Work Session`). Fill in **Goal** and **Prompt** now,
   while they're true.
2. **Log as you go.** Terse work-log lines for anything a future reader must
   retrace: `flip log "fetched X"`, `flip log "hit wall: Y requires auth"`.
   Walls and pivots are the payload — git can't recover the why.
   Research sweeps belong inside this session: `flip find "<q>"` for candidate
   leads (kept in `log/leads.jsonl`, so `flip lead list` shows the ones still
   open after the sweep), `flip ask "<q>"` for cited synthesis (it saves its raw output under
   `sessions/raw/` and logs a breadcrumb automatically), `flip recall "<q>"` for
   what you already hold. `ask` synthesis remains a grade-C lead until the cited
   public sources are captured and judged.
3. **Promote before you close.** Walk the episode's output and route each
   item to its page or ledger:
   - leads worth relying on → `flip add-source` + `flip grade`
     (session text itself is grade C until promoted)
   - assertions the work now leans on → `flip claim add --source ...`
   - follow-ups → `flip question add "<q>"`
   - forks resolved → `flip decide --question ... --decision ... --why ...`
   - roads not taken → `flip pass "<thing>" --reason "<why rejected>"`;
     for a search that found nothing add `--about <id>` and `--control
     "<a search that should succeed there, and what it returned>"`
   - leads still open (`flip lead list`) → capture, `flip pass --url`, or
     `flip lead dismiss <url> --reason "<why>"`; leave open only what the next
     episode should pick up
4. **Record key outputs** in the session file's **Key outputs** section —
   pointers and ids (`[A3]`, `[C2]`, `[Q1]`), not re-pasted content. Keep or
   point to the raw transcript when it exists.
5. **Close it.**
   ```bash
   flip session end <slug> --summary "<what the episode accomplished, one cold-pickup line>"
   ```
6. **Sanity check.** `flip show` — the episode's residue should be visible
   there (open questions, claims needing work, recent log), not trapped in
   the session file.

Do not let findings live only in the session transcript — an unpromoted
session is a lead that dies with the context window; if the work will rely
on it, it goes through source/claim/question pages before `session end`.
