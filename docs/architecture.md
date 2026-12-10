# Architecture

An agent makes editorial judgments. Deterministic code collects sources, transcribes, validates the agent's files, stores evidence and builds the site. The pipeline makes no model calls except `sigma edit`, which starts the configured editor agent once per episode: prompts and schemas make each handoff inspectable.

The data root is the only owner of deployment-specific inputs and output. Code resources stay with the package; private follows, runs, caches, transcripts and publication records stay with the operator. This prevents a clone from silently reading another checkout's state.

Published claims remain tied to their source and timestamp. A schema failure, copied passage or ungrounded number stops the publication step. Scores and stance labels are retained so yesterday's editorial judgment does not shift when a prompt changes. Manifest writes are locked because transcription and editorial work may overlap.

The static site reads checked publication records. Posts pass a separate opt-in check before any build output is replaced. Canonical transcripts live in the private data root under their source runs. The library indexes them for local research.

Deployment builds on the operator's machine, then uploads the prebuilt output. Content determines whether a deployment is needed; a Git commit is insufficient because the private data root can change independently. The same frozen content must pass checks and reach the upload.

The initial review is `seed` into `develop`. Reviewing source and cutting over a production instance are separate decisions. Changing a domain or an account needs the owner's explicit authorization.

Speaker labels that name someone are checked at the cited segment. "Speaker 1" labels, from the Mac transcriber's diarization or a publisher's voice tags, mark turns and name nobody, so attribution from them still needs editorial review.

## Podcast and YouTube discovery

A source normally uses its preferred discovery route and then fallbacks. Set `discover_youtube: true` with a
`youtube` channel URL to also find full videos absent from its podcast feed. Confirmed counterparts retain the RSS
episode, publisher audio and transcript preference. Counterparts are collapsed before source caps and transcription;
ambiguous matches remain in source health for verification. A failed supplemental lookup keeps RSS results and reports
incomplete YouTube coverage. Video identity does not establish timestamp alignment between media versions.

## Episode editing

Investment scores and their claims remain owned by ranking. A run may separately contain `editor.json`, written with
`prompts/edit.md` and checked by `python -m sigma.editor <run>`; `sigma edit <run>` drafts each missing edit with the
`podcast_editor` role's model and effort, checks it alone and merges it, and the weekly status requires it for every
ranked episode scoring 7 or more. Each edit names an existing episode and the SHA-256
of its complete timestamped source transcript. `key_insights` is importance ordered and has no ticker requirement;
`dense_summary` is chronological. The publication exporter validates source identity, intervals, explicit speaker
labels, figures in each cited interval and extended copied text before replacing output. Editorial inference remains
separate from the attributed account; automated checks do not establish semantic truth or identify unlabelled voices.

The exporter projects the two fields into episode metadata without rewriting scores, claims or stance labels. Frozen
publication inputs retain the editorial file and its transcript evidence. [Editor evaluation](editor-evaluation.md)
defines the separate, source-based prompt refinement and model comparison workflow. The app JSON and episode Markdown keep both
fields. `/episodes.json` retains interviews; `/social/episodes.json` exposes eligible creator episodes with their independent
rating and `style: influencer`. Expanding a homepage card shows key insights; the episode page additionally shows the dense summary. Episodes
without an edit retain their existing claim view. Publisher show artwork is retained separately as `show_image_url`
for homepage identity. Release preparation caches one compact PNG per source URL before the offline renderer copies it
into the static output; source metadata keeps the original URL. Cards without prepared artwork use one shared local placeholder. Episode artwork and verified
YouTube thumbnails remain on episode headers. Neither artwork selection nor editing changes the source timeline.


## Transcript links

Sigma serves complete timestamped transcripts for published episodes with a public source link by default. The site copies only the transcript body from the source run and checks it for private content. Copy for LLM includes the episode ID and prefers that Sigma URL, then the publisher’s transcript URL, then the local `sigma transcript` lookup.

For a takedown, add the episode ID and a reason to `transcript-withheld.json` in the private data root and run the normal release. This removes the hosted copy from the new deployment and leaves the canonical transcript available for grounding. Existing deployment archives and caches may require separate removal.
