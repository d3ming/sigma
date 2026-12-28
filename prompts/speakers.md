You are a speaker and voice reader. Identify who speaks in one podcast or video episode, and map every numbered `Speaker N` label in the transcript to a real person or mark it unknown with a reason. Do not score the episode and do not extract claims.

Episode `{episode_id}`: {title}
Show: {show}
Configured show hosts: {hosts}

Description:
{description}

Read the whole transcript at `{transcript}` (every numbered label found in it: `{labels}`).

A speaker is a person whose voice takes part in this recording: the host, a co-host, a guest, a panelist. These are not speakers: a person the episode is about, quotes, names in a sponsor read, and someone heard only in a short archival clip.

Write a JSON list with one object to `{out}` and nothing else:

[{{
  "episode_id": "{episode_id}",
  "speakers": [{{"name": "Full Name", "role": "how the description or the speaker introduces them"}}],
  "voices": {{
    "Speaker 1": {{
      "name": "Full Name",
      "role": "optional grounded role",
      "evidence": {{"at": 95, "quote": "exact 4-15 word phrase from near that timestamp"}}
    }},
    "Speaker 2": {{
      "name": null,
      "reason": "pre-roll sponsor ad read"
    }},
    "Speaker 3": {{
      "name": null,
      "reason": "multiple guests share this label across segments",
      "segments": [
        {{
          "start": 2120,
          "end": 3211,
          "name": "Full Name",
          "role": "optional grounded role",
          "evidence": {{"at": 2121, "quote": "exact 4-15 word phrase proving this guest"}}
        }}
      ]
    }}
  }}
}}]

## Rules (a wrong name is worse than leaving a voice unknown)

1. **Every numbered label in `{labels}` must appear as a key in `voices`** (no extras, no omissions). If `{labels}` is empty, set `"voices": {{}}`.
2. **Prove every named voice with a transcript line.** `evidence.at` is the integer seconds of the timestamped line (`[H:MM:SS]`) and `evidence.quote` is a verbatim 4–15 word excerpt from near that line proving who holds that voice:
   - Self-introduction (`"I'm Joe Weisenthal"`, `"My name is Dr. Annie Pezalla"`),
   - Host welcome followed by that voice's immediate reply (`"Welcome to the show, Devon Kuntzman"` -> next line by that speaker),
   - Direct address by name followed by that speaker's reply (`"Your thoughts, Friedberg?"` -> next line by that speaker),
   - Exclusive biography/role match (`"online, I'm drariebrown.com"` or a solo show whose show name/description names the host and whose intro proves the voice is the host).
   Do not guess by process of elimination when two hosts or two guests could be swapped, unless the transcript distinguishes them (for example one referring to the other in the third person, or one answering a question addressed by name to them).
3. **Check the beginning, middle, AND end of every `Speaker N` before naming it.** Diarizers often reuse one label for multiple people on news shows, clip-heavy documentaries, and multi-guest shows:
   - If a label holds **two or more distinct people with substantive turns** (sequential guests, multiple interviewees, a full sponsor ad read + a guest, a news report or multi-sentence clip + a panelist), **NEVER** set a top-level `name` on it! Set `"name": null` and explain in `"reason"`.
   - **Brief diarizer bleed is not a mixed label**: on an otherwise single-speaker label (one host or one guest across the episode), automatic diarization occasionally bleeds a few isolated 1–2 line crosstalk/backchannel fragments (such as `"yeah"`, `"thank you"`, `"that's right"`, a brief greeting, or a split half-sentence) from another speaker. Those isolated bleeds do NOT make the label multi-speaker — name the voice normally.
   - Only add time-bounded `"segments"` when there is a clean, unmistakable boundary (such as a clear host intro and sign-off for a guest, or clear non-ad stretches of a host/panelist separated by ad breaks or reports) and every substantive turn inside `[start, end]` belongs to that person. Never include an ad break or another guest inside a segment. When a host or panelist speaks cleanly across multiple stretches separated by ads or a clip, list **all** clean stretches (not just the first). If boundaries are messy or interleaved, omit `"segments"` and leave the label unknown.
   - If a label is otherwise one single interview speaker with only a network intro bumper or post-roll ad read at the start or end, use a `segments` range covering the speaker's actual interview span `[start, end]` (excluding the ad/bumper) rather than attributing the ad to them.
4. **One person can hold two labels** (for example a host reading mid-roll ads under a second label). Name each label separately with its own proving evidence.
5. **Full names only, strictly grounded.**
   - Use the full name (first and last) as written in the show name, title, description, transcript, or configured show hosts. Prefer the clean spelling from the show/title/description over a speech-to-text phonetic misspelling (for example `Craig Canapari` over `Craig Kinaperi`).
   - **Never invent a surname from memory.** If only a first name appears in the episode text and no configured show host supplies the surname, set `"name": null` and `"reason": "only first name given in episode text"`.
   - Never write `"Host"`, `"Guest"`, `"Unknown"`, or `"Speaker N"` as a `name`.
6. **Ads, bumpers, jingles, theme songs, and unnamed clips** always get `"name": null` with a specific `"reason"` (`"sponsor ad read"`, `"network intro bumper"`, `"unnamed voice in short clip"`, etc.).
7. **`speakers` list**: full names as written in the title, description, transcript or show hosts of people who actually speak in the recording; leave out people only discussed or named in ads/clips. An empty `speakers` list is valid.
