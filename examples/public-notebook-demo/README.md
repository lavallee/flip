# Public research notebook demo (offline)

A self-contained, offline Flip notebook investigating regional bus on-time
performance (2023–2025). It demonstrates the 2-step claim→evidence proof trail
without network access or API keys:

- **Captured & graded sources:** `F1` (official agency CSV, grade A, with pinned
  passage `F1§annual-2023-2025`) and `F2` (self-selected rider survey, grade C).
- **Honest claim states:** `C1` is `verified` (backed by `F1§annual-2023-2025`);
  `C2` stays `asserted` because a self-selected survey cannot verify route-level
  agency dispatch performance.
- **Question journey:** `Q1` is `answered` with a reopen condition; `Q2` stays
  `open` with a concrete resolution source.

## Run in one command

```bash
bash examples/public-notebook-demo/run.sh
```

The script runs `flip doctor`, `flip show`, `flip show --claims`, `flip resolve C1`,
`flip resolve F1`, and `flip question list` against `examples/public-notebook-demo/notebook/`.
Set `FLIP_BIN` to override how `flip` is invoked (for example `FLIP_BIN="uv run flip"`).
