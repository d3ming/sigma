# Use Sigma's evidence

Start at the site's `/llms.txt` for the page and data indexes. Pages have Markdown counterparts; structured feeds preserve the speaker, timestamp and source link. Follow those links when a claim matters to a decision.

An episode's Markdown page is a map of its recording, and each entry opens one part in the speaker's exact words. Quote from a part, not from a claim or a summary: those are paraphrases.

On a machine with the private data root, start at `<data root>/library/README.md` instead. It leads from a subject, show or person to a map of each recording, and from the map to line ranges in the saved transcript. It also holds recordings that were never published, marked `UNPUBLISHED`; keep those private. `sigma library map` makes the folder, commands that change a run refresh it, and `sigma library map --check` says whether it is current.

Use `sigma search --site <site-origin> --person "Guest Name" --since YYYY-MM-DD --json` to find
recorded episodes. Use `--text` for the words you are after, in any order, with `"quotes"` around words that must be said together; `--subject` for one subject; and
`--episode` for an episode ID or any YouTube, Apple, Spotify or publisher page link to it. Search returns one result per episode with the
published Markdown summary and any complete local or hosted transcript. With `--text`, the best match comes first. A transcript match gives
the exact words with their time, file and lines, the map, and the public part's address when there is one. Words no transcript holds are listed as not found. A published reference carries the editor's timestamp and relationship.

Point `SIGMA_DATA_ROOT` at the configured private root for transcript text search. Add `--site`
to include published editorial and guest metadata. With a site and no local library, search uses
the public catalog. On a machine without the CLI, use `/find/` or the feeds listed at `/llms.txt`. Read a full local transcript with `sigma transcript <episode-id> --json`
to see which copies were considered. `sigma library stats` describes local coverage; `sigma find`
looks for new candidates outside the collection.

Claims are checked against transcripts, not filings or prices. A transcript can misspell a name, omit context or mishear a figure; source grounding does not make a speaker's claim true. When a name is uncertain, use the role rather than inventing an attribution.

Signals report what public sources said. They are not the operator's positions or instructions to trade. Missing data stays missing, and an incomplete day names its missing source rather than borrowing an older day's values.
