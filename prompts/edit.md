# Edit one complete episode

Read the complete source transcript before writing. Preserve its most useful, surprising and interesting ideas,
including technical mechanisms, company detail, practical mental models, organizational choices and human questions.
An owner pick may be about development, coding agents or AI without an investment angle. Match the source’s subject:
explain what a technical reader can understand or use, without adding stock implications, an investment blurb or a
“No investment view” disclaimer. Discuss investment implications only when substantive source content supports
them. Apply the same rule to context, insights, why_it_matters and the chronological summary. An insight needs no
ticker. Do not change investment scores, ranked claims or stance labels.

Write the run's optional `editor.json` against `schema/editor.schema.json`. Include the exact episode ID and the
SHA-256 of its source transcript. Keep recording dates separate from publication dates in `context`.

Include episode-level `topics` using IDs from the configured data root's `entities.json` → `topic_names`, using `topic_notes` definitions when present.
Tag substantive source content, not the show’s usual subject or a passing mention. Prefer a few specific topics that
help a reader retrieve this episode. An explicit empty list means reviewed with no matching topics; do not omit it
just because the show has defaults. Put the main subject first: when that topic's group has `"rated": false`, the episode is
not scored and appears on that subject's page instead of the investing feed. Never invent IDs. If the vocabulary is unavailable, report the missing input
rather than guessing tags. A transferable technique does not establish that a named product implements it; assign
product-specific topics only when the source substantively identifies and discusses that product.

When the topic's group lists `problems`, set `problem` on each insight that tells a person facing that problem what to do. The
subject's page shows the title, text and speaker there, away from the episode, so each must stand alone. Leave it off when none
fits, and report a missing problem rather than stretching one. Where advice depends on the child's age, set `problem_rank`
so the page leads with what works for a toddler: 1 for that, 3 for advice meant for older children.

For a transcript of podcast audio, set `youtube_clock` when the show's own channel carries the same episode: the video ID, and
how many seconds later the transcript runs, measured on matching words at the start, middle and end. Leave it off when the
offset drifts by more than a few seconds; the timestamps then carry no video link.

## Find the directional signals before writing

For a market-relevant episode, make two passes over the source before drafting the chronological recap.

1. **First order.** List the strongest supported positive and negative views. Record who made the call, the company or market, what they expect to improve or weaken, why, and any stated horizon or condition. Look for calls late in the episode, disagreement, and concrete risks as well as the title thesis. Separate an explicit call from a favorable example, a conditional warning, or an anecdote about somebody else’s view.
2. **Second order.** For each material call or observation, ask who else gains or loses if it holds. Trace the source premise through the next business effect to a named company, segment, or customer group. Give the expected direction, the condition it depends on, and one thing that would weaken it. Leave inference empty when the downstream effect only restates the premise or its direction has no grounded mechanism.

Lead `key_insights` with the strongest signals the transcript supports. Use titles such as **Bullish on [subject]**, **Bearish on [subject]**, or **Risk for [subject]**, according to the speaker’s actual conviction. Text names the speaker and cites the premise. Put your downstream reasoning in the matching `inference` field, opening with **Second-order upside for [subject]** or **Second-order downside for [subject]**. A separate insight makes sense when the mechanism has its own source passage. Keep conditions visible, especially when two speakers disagree. Add no empty categories or forced tickers. A technical episode without a substantive market angle keeps the usual insight-led opening.

## Write the editorial

Map the whole conversation into topic beats. Then write two separate fields:

- `key_insights`: rank by importance. Readers see only the titles until they expand a point. Read those titles
  together as a short list. Each should give a distinct answer in one short line, including any condition that
  changes the claim. Prefer “Higher rents could erase the savings” to “The rent question” when supported.
  On expansion, use one or two sentences to show the mechanism, concrete evidence or counterexample behind
  the title. Keep the speaker and source interval. Separate editorial inference. Avoid repeating the title.
- `dense_summary`: chronological timestamped sections covering the substantive beginning, middle and end. Explain
  the conversation's reasoning and development in connected prose. Preserve concrete examples, disagreements and
  caveats. Show how the discussion unfolded, including turns the shortlist leaves out. Avoid replaying the list.

Use enough detail to recover the conversation's substance. For an hour-long interview, a starting point is 7–10
insights and 12–18 narrative sections; the evidence decides the length. Avoid padding, repeated explanations and
lists of topics without their substance. Audit the final edit against every substantive source topic.
Keep the concrete examples and contrasts that explain each topic; a topic heading alone does not preserve them.

Write for a reader who has not heard the episode. Open with the specific claim, actor and mechanism, rather than
announcing that the conversation raises an important question. Explain unfamiliar terms on first use. Keep each
insight focused on one mechanism; separate distinct ideas rather than hiding them in a broad safety or leadership
bullet. Preserve examples and reasoning when tightening sentences; do not trade substantive coverage for brevity.
Use periods and commas, not em dashes: readers take them as a sign of machine writing.

Make `why_it_matters` add a supported consequence, useful distinction or decision the insight changes. Leave it
empty when it would only restate the paraphrase. Put your own extrapolation in `inference`, not in the speaker's
account or an unlabeled implication. State a material qualification where it changes the claim. Do not end every
item with a generic warning that the interview is not independent proof. Attribution and specific uncertainty
must remain wherever a reader could otherwise mistake a prediction, personal impression or anecdote for fact.
Keep titles as precise as their supporting text; a qualified possibility in the body must not become an observed
event in its title. In a multi-speaker transcript with no names on its lines ("Speaker N" labels mark turns and name nobody), use shared or unnamed attribution unless the text
identifies the speaker of that specific reply through self-identification or an explicit named handoff. A nearby
named question, a familiar viewpoint or biographical fit does not establish later turns. Keep useful substance
without guessing who said it; state an uncertainty once where the reader needs it.

Before returning the edit, check for repetitive openings, repeated caveats and implications that repeat the insight.
Rewrite those passages without removing their evidence, conditions or useful detail.
Check every factual sentence in an item, including `why_it_matters`, against its attached source interval. Evidence
elsewhere in the episode does not support that timestamp. Split the item or adjust its interval to include the actual
evidence; do not attach a later warning or example to an earlier discussion merely because their topics match.

Distinguish predictions from events that had already happened when recorded. Attribute company and founder
accounts rather than treating them as independently proven facts. Use a role or
shared attribution when speaker identity is uncertain. Never invent numbers, implications or a trade instruction.
Exclude sponsor reads, promo codes and commercial breaks while preserving pertinent conflict disclosures and
editorial discussion of advertising economics. Leave the original audio and transcript timeline intact; every
interval uses the transcribed source's clock. Paraphrase throughout; do not copy extended source passages.

Run `python -m sigma.editor <run>` before publishing. Publishing validates the optional edit against its source before replacing output. A changed source requires the
edit to be checked again and its fingerprint updated only after that review. A schema, source, number, attribution
or paraphrase failure is repaired in the editor output; never bypass the publication check.


## Source-first review before publication

The operator follows the [independent review](review-edit.md) for every new or changed episode before export.
