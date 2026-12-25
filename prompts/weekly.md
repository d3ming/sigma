# Weekly runbook

Produce the week's checked edition in the configured data root. Do not change code, accounts or schedules while operating it.

Use `sigma scan --weekly`, or the run the weekly job already made, and the run directory it prints. Existing scores retain their original ownership.

Follow `sigma status <run> --weekly` and its next action. Score batches using the named rank prompts, validate them, and select the weekly ranking. Every ranked episode scoring 7 or more needs its full write-up in `editor.json` (`prompts/edit.md`) before publication: status names `sigma edit <run>` until each has one, and a short `reason` in `ranked.json` does not replace it. If `sigma edit` leaves an episode without an entry, read its draft and log in `<run>/edits/`, repair the draft against the check's error, and rerun `sigma edit <run>`: it checks an existing draft before calling Codex and merges one that passes. Never publish around it. If themes are requested, use `prompts/themes.md`; source citations must identify the actual ranked claims. Before export, complete the [independent source review](review-edit.md) for each new or changed write-up. Validate and publish with the command status supplies. A missing manifest, transcript or valid claim blocks publication rather than weakening the check.

Optional stance labels use `sigma stance-prep <run>` and `sigma stance-merge <run>` with `prompts/stance.md`. Existing labels are retained. Record selection reasons and exclusions in the private decision log.

Save output only in the configured data root. `deploy/mac/data-commit.sh` can save it when the data root belongs to a private Git repository. Never stage publication output or transcripts in Sigma. Build and inspect the complete site before any production upload; `AGENTS.md` says which uploads need the owner's approval.

Finish with the issue and theme titles, actual output location, source dates and any blocker. State whether it was only built or actually deployed.
