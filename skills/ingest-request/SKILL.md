---
name: ingest-request
description: Route shared links to private intake and handle one-off requests for grounded notes, reports, scans or explicit publication.
---

# Ingest on request

A link shared with any agent, including Sigma, goes to the same configured private source intake. Use the returned source
evidence in the current task when relevant. If the adapter is unavailable, report the gap and keep the request private.
Distinguish a saved link from available media evidence.

For a request with a specified output, read every named source in full, keep each claim tied to its source, and stay within
the requested scope. Keep work on shared links and on-demand scans private unless the owner explicitly asks for public output.

## 1. Record the request

Write `$SIGMA_DATA_ROOT/requests/<YYYY-MM-DD>-<slug>.md` before ingesting: who asked, the sources as given, the topic, the
output wanted (a Picks entry, notes, a private report, or a public post), the deadline if any, and the model and transcription
budget the job will use. Add one line per source as it lands
(ingested, partial, or unreadable and why). This file is how the requester follows the job.

## 2. Ingest each source by type

| Source | How | State |
|---|---|---|
| Podcast episode or YouTube video | For an explicit public Pick request, use `sigma custom-run <slug> --url <url>`, with `--topic <id>` when its main subject is not rated (`"rated": false` in `entities.json`), so it is never scored. If a private request needs episode evidence, use `sigma custom-run <slug> --notes-only <url>` in a dedicated run. Both queue transcription when needed. For non-English audio, prefix the command with `SIGMA_WHISPER_LANGUAGE=<code>`. | Claims cite seconds |
| X post or thread | [Bird](https://github.com/steipete/bird), read-only, signed in through the operator's browser. Run `bird thread <id> --all --json` and keep the tweets whose `authorId` is the root's: that is the whole multi-tweet thread plus the author's own replies, which often hold the links the post leaves out | Fails when the browser session is unreadable or expired; then recover below or record it unreadable |
| Every followed podcast and YouTube channel over a date range | `sigma scan --since YYYY-MM-DD --until YYYY-MM-DD` (Pacific days, inclusive; `--until` defaults to today). It also runs the people.yaml search and queues transcription | Claims cite seconds |
| Article, PDF, filing, release | [source-reading](../source-reading/SKILL.md): read the original, keep the canonical URL and a section or paragraph locator | Private notes only; no publish check yet |

For an on-demand scan, take the dates from the request and ask when it gives none. Use `sigma status <run>` to track
transcription. For a private scan, use the resulting evidence for the requested private output and leave the run out of
publication. Status can suggest export for a scan. Proceed to checked export only for an explicitly requested public issue,
with independent source review before export.

For an explicit public Pick, follow `sigma status <run>` through each Picks stage. When status prints an
`in parallel` edit command, start it first, do the scoring step in the same turn, and run status again when both are done.
Complete the independent source review before checked export. When the episode's subject has a guide, add its advice there
after export ([guide.md](../../prompts/guide.md)). The publisher runs `make publish` and checks the production
episode page and its entry under Picks. Contributors hand off through the private data PR in
[operators.md](../../docs/operators.md). Record the live link or the exact failed gate in the request.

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

For every new or changed episode write-up, complete the [independent source review](../../prompts/review-edit.md)
before export. Keep the findings and repairs with the request.

For an explicitly requested public episode deep dive, add researched references to the episode's editor entry. Link each original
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
