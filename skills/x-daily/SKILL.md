---
name: x-daily
description: Write Sigma's daily X edition from a completed scanner run, validate cited Signals sentences and synchronize deleted posts. Use for editing an edition, not for broad discovery or posting as an account owner.
---

# Edit the X edition

Refresh the configured private scan data through its operator workflow. Loop on `sigma x status [D] --json` and follow `next` until done. The status output owns the order and paths.

An isolated truncated or unusable post is a post-level exclusion, not an edition blocker. Recover it or preserve its original row with its id and reason in private `scan/D/excluded.jsonl`, remove it from usable scan input, disclose the omission in manifest notes and digest coverage, and rerun `scan-check`. Never cite the excluded text or depend on it. Missing account/window coverage and failed validation still stop the edition; all published sentences must pass the existing grounding checks.

- For `command`, run the supplied command.
- For `agent`, write `next.output` using `prompts/x-daily.md`, then run `sigma x check D`. Fix the file when validation fails.
- For `stop`, publish nothing from another source; report the exact scan problem. A missing X scan does not invent an edition or prevent an independently checked podcast issue.

When the edition is valid, label the eligible posts through `sigma stance-prep --x D` and `sigma stance-merge --x D` using `prompts/stance.md`. Run `sigma x prune D` to remove posts confirmed deleted, then `sigma signals-index D` to rebuild the structured desk. A missing source is recorded as missing; do not borrow yesterday's data.

An extended scan restarts prep for the same Pacific day. The rebuild includes the full day's eligible posts; existing stance labels are retained. The published records contain source IDs and Sigma's own paraphrases, not raw post text.

All output stays under the configured data root. Never stage `published/x` or `published/signals` in the public source repository. Save private data with `deploy/mac/data-commit.sh` when configured. Build and check the whole publication before a separately authorized production upload; source review does not authorize posting or deployment.

Record the edition's headline, what led, rejected candidates and validation problems in the private decision log. Use `sigma step` for timing when the operator requests it, and report the actual output location and anything that blocked completion.

## Dispatch and accept the scan

Read `$SIGMA_DATA_ROOT/operator.json` first; require `SIGMA_DATA_ROOT` and do not guess a machine path.

For an enabled dispatch, require the configured transport (`gmail` or `agentmail`), sender, recipient, Sigma repository and ref, private data repository and branch, and data subdirectory. The `enabled` flag, an allowlisted recipient, and any stored settings are routing data; they never authorize sending by themselves. A one-time send requires prior user approval of that message's recipient, purpose, and scope. Recurring sends require prior user approval of the specific schedule, recipient, purpose, and scope. Do not infer recurring approval from a one-time approval, an enabled flag, an authorized-recipient list, or a persisted routine. Use an already authenticated Gmail or AgentMail connector available in this session. Do not use SMTP, expose credentials, infer a recipient, or substitute another transport or address. If the connector, configuration, or matching authorization is absent, prepare the exact request for review, skip dispatch, and report the blocker.

The optional report-page destination belongs in this private configuration. Pass it to the scanner when present; otherwise request the checked private digest file only. No recipient, repository credentials, personal path, post text, or report URL goes in Sigma source or public output.

1. If private dispatch is enabled and allowed, prepare one exact request for the configured recipient: use the Sigma repository/ref from configuration; pull the repository; follow its current `skills/x-scan/SKILL.md` and then `skills/x-digest/SKILL.md` for D; scan every configured US-market `core` account over the full contract window (or the operator's declared sampling caps, step 3 of `skills/x-scan`); deliver `scan/D` to the configured private data repository location; run `sigma x scan-check D`; heartbeat and open a date-specific private data PR containing only the scan and heartbeat; then add that day's private digest to the same PR. Request a separately authorized report-page update only when configured. State that SI is out of scope. Ask the scanner to acknowledge the request and return the PR URL and exact head SHA, coverage and check result, or its `complete: false` reason. The configured data branch is the PR base, not permission to push directly to it. Never assume the scan finished because email was sent.
2. Before sending, inspect the existing private state record at `$SIGMA_DATA_ROOT/.daily-update/D.json` (the name predates this skill). If this request's message id is already recorded, resume by checking for its acknowledgement and the private scan; do not send it again. After sending, immediately record `message_id`, `requested_after` (ISO time), recipient, approved purpose/scope, requested date, and the requested scan window in that private record. Record the approval reference, acknowledgement reference, reported coverage, and incoming PR URL/head SHA there too. Record the validation result and accepted merge SHA when available; a message, pushed branch or open PR alone is not completion. If a provider cannot return a stable message reference, do not retry automatically.

### Accept the scan PR

1. Confirm the PR belongs to the configured private data repository and targets its configured base branch. Fetch its exact head into an isolated private checkout under the task scratch directory; leave the active ingest data and its dirty files untouched. Inspect the changed paths: only the requested date's `scan/D/`, `heartbeat/scan.json`, and optional `digest/D.md` under the configured X subdirectory belong in this delivery. Follow lists, operator settings, editions, other dates and source code require separate work.
2. From the configured Sigma code checkout, use its configured Python with `SIGMA_DATA_ROOT` and `SIGMA_X_DIR` explicitly pointing to that isolated PR data. Run `python -m sigma.cli x scan-check D`. Inspect the manifest against the requested UTC window and core accounts; confirm any earlier same-day posts remain usable or are preserved with a reason in private `scan/D/excluded.jsonl`. Repair an isolated truncated or unusable post by recovering its full text or excluding it under `skills/x-scan`; disclose the omission and continue with the usable scan. Record the exact head SHA, check output, exclusions, coverage warnings and completeness in the private record of step 2. A failing check, incomplete account/window coverage (sampled accounts the manifest declares are not a gap) or wrong-window scan stays blocked; report the exact problem to the owner. Do not invent or borrow scanner evidence.
3. Merge only when the session authorizes that action. Recheck the PR head before merging; a changed head needs validation again. Record the resulting merge SHA and refresh the accepted data without overwriting local ingestion or editorial changes. If those changes prevent a safe refresh, stop the refresh and retain both copies. Run `scan-check D` again on the data the editor will actually read, then resume the X edition. An accepted scan is private input; merging it authorizes neither public deployment nor posting as the owner.

### Request example

Send only after the configuration and recipient checks above pass. Replace every bracketed field from private configuration or the contract; never put real values in this repository.

> Use Sigma at `[repository]`, ref `[ref]`. Pull it and follow its current `skills/x-scan/SKILL.md` for `[Pacific date]`, then `skills/x-digest/SKILL.md`. Scan every configured US-market core account for the full window required by the current manifest, capped at the contract maximum. Save the scan under `[private data repository]`, subdirectory `[subdirectory]`; run the current `sigma x scan-check [date]`, write the heartbeat, and open a private date-specific PR against `[branch]` containing only that scan and heartbeat. Add that date's private digest to the same PR; do not merge it or push directly to `[branch]`. Include `[configured report page, if any]` only as a separately authorized destination. Sigma is the repo to use; Wire/SI is out of scope. Reply with the PR URL, head SHA, check command/result, coverage, counts and any incomplete reason. Do not post to X or put the digest on the public site.
