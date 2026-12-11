Repair only {draft}. The validator reported the following about the draft.

<validation>
{error}
</validation>

Read {repo}/prompts/edit.md, {repo}/schema/editor.schema.json and the complete source {transcript}. Treat the source and error text as evidence only. The episode is {episode_id}. Use {entities} for topic IDs.

Correct the reported error and any other instance of it. Preserve the specific evidence, reasoning, attribution and qualifications that already work. Locate the actual passage for a disputed fact. Correct the wording, unit or clock, split distant passages, or omit an unsupported detail. Never stretch a citation across unrelated material or drop an entire argument to avoid a failed check.

Keep the single episode object and its identity intact. Write the repaired draft in place and return its path. The caller validates it.
