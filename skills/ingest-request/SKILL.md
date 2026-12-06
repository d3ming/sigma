---
name: ingest-request
description: Handle owner-sent episode links, one-off ingestion of named sources, and on-demand scans of the followed podcasts and YouTube channels over a date range, for grounded notes, reports or publication.
---

# Ingest on request

A request names sources and, usually, a topic. Do what it asks, well: read every named source in full, keep every claim tied to
its source, and write only what the sources support. Do not widen it into a sweep; suggest extra sources in the reply instead.

## 1. Record the request

Write `$SIGMA_DATA_ROOT/requests/<YYYY-MM-DD>-<slug>.md` before ingesting: who asked, the sources as given, the topic, the
output wanted (a Picks entry, notes, a private report, or a public post), the deadline if any, and the model and transcription
budget the job will use. Add one line per source as it lands
(ingested, partial, or unreadable and why). This file is how the requester follows the job.

## 2. Ingest each source by type

| Source | How | State |
|---|---|---|
| Podcast episode or YouTube video | `sigma custom-run <slug> --url <url>` for Picks. For a private request, use `sigma custom-run <slug> --notes-only <url>` in its own run. Either queues transcription itself; for non-English audio, prefix it with `SIGMA_WHISPER_LANGUAGE=<code>`. | Claims cite seconds |
| X post or thread | [Bird](https://github.com/steipete/bird), read-only, signed in through the operator's browser. Run `bird thread <id> --all --json` and keep the tweets whose `authorId` is the root's: that is the whole multi-tweet thread plus the author's own replies, which often hold the links the post leaves out | Fails when the browser session is unreadable or expired; then recover below or record it unreadable |
| Every followed podcast and YouTube channel over a date range | `sigma scan --since YYYY-MM-DD --until YYYY-MM-DD` (Pacific days, inclusive; `--until` defaults to today). It also runs the people.yaml search and queues transcription | Claims cite seconds |
| Article, PDF, filing, release | [source-reading](../source-reading/SKILL.md): read the original, keep the canonical URL and a section or paragraph locator | Private notes only; no publish check yet |

For a scan, take the dates from the request and ask when it gives none: a guessed window silently drops or adds episodes.
Then follow `sigma status <run>` through transcription, scoring, `sigma edit` and export, as for a weekly run.

Follow `sigma status <run>` through each Picks stage. The edit does not wait for scores: when status prints an
`in parallel` command, start it first, then do the scoring step in the same turn, and run status again when both are
done. At export, complete the independent source review below.
The publisher runs `make publish`, then checks the production episode page and its entry under Picks before closing the private request.
Contributors hand off through the private data PR in [operators.md](../../docs/operators.md). Record the live link or
the exact failed gate in the request.

When an X read fails, look for a public copy instead of working around the login: search the post's numeric ID in
quotes, then the handle with a distinctive phrase, and prefer a copy the author controls. A mirror or archive is a
third-party copy: match the handle, ID and date, check for a missing ending or thread gaps, and record the copy's URL
and that it is not the original. If nothing reliable turns up, ask the requester for the text or screenshots.

Prefer the original over a summary of it: the issuer's filing over coverage of it, the episode over a clip. A paywalled or
login-only source is read only through access the owner already has; otherwise record it as unreadable.

## 3. Grounded notes

Follow [source-reading](../source-reading/SKILL.md) for each source: speaker or author, publication time, retrieval time,
URL, locator, what the source says, what corroborates it, and your inference, kept apart. Save them in the data root's
private notes beside the request.

For a Picks editorial, have the existing independent reviewer check what the edit leaves out. For market-relevant episodes, use the [source-first review](../../prompts/edit.md#source-first-review-before-publication)
before comparing the draft with the source. For other episodes, compare the source's strongest conclusion, concrete
evidence and material caveat with the homepage insights and chronology. Restore important omissions at their
source timestamps and rerun editor validation. Keep the review with the private request.

For a requested episode deep dive, add researched references to the public episode's editor entry. Link each original
work, name its author or publisher when helpful, and explain what it adds to the write-up. Set each relationship to
`discussed`, `related`, or `inferred` and give the episode timestamp when the discussion supports one. Ask the same
reviewer to verify the links, context, and attribution. Keep the speaker's claims in the episode summary and external
findings in the references.

## 4. Report or post

Write from the notes only. Every sourced sentence names its speaker and links its locator; an opinion is labelled as one.
Do not restate the owner's private research or the other teams' work; link to the request's notes for the requester instead.

- A **private report** goes where the request says, outside this repository.
- A **public post** is a draft until the owner has curated it (AGENTS.md, what needs the owner's go): it joins the data
  root's `research/index.json` only after his explicit yes to that draft. Podcast and X claims
  pass their existing checks; a claim from an article, PDF or filing has no publish check yet, so it stays out of public
  output.

Finish by updating the request file and replying with what was ingested, what could not be read and why, and where the
output is. Record in the request file the hours from request to output and whether every citation check passed; add
whether the requester reused the notes when you learn it.
