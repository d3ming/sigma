from __future__ import annotations

from types import SimpleNamespace

SPEAKER_MODEL = "mlx-community/Nemotron-3-Diarization"
SENTENCE_ENDS = (".", "?", "!", "。", "？", "！")
MAX_SEGMENT_SECONDS = 15
_loaded: dict = {}


def load(kind: str, name: str):
    if name not in _loaded:
        if kind == "stt":
            from mlx_audio.stt import load as loader
        else:
            from mlx_audio.vad import load as loader
        _loaded[name] = loader(name)
    return _loaded[name]


def speaker_at(word: dict, turns: list, previous):
    overlap: dict = {}
    for turn in turns:
        shared = min(word["end"], turn.end) - max(word["start"], turn.start)
        if shared > 0:
            overlap[turn.speaker] = overlap.get(turn.speaker, 0) + shared
    if not overlap:
        return previous
    return max(overlap, key=lambda who: (overlap[who], who == previous))


def glued(left: str, right: str) -> bool:
    """No cut between two pieces of one word or number: Chinese alignment times English in fragments."""
    if not (left and right and right[0].isascii() and right[0].isalnum()):
        return False
    return (left[-1].isascii() and left[-1].isalnum()) or (right[0].isdigit() and left[-1] == "." and left[-2:-1].isdigit())


def tokens(chunks: list[dict], separator: str) -> list[dict]:
    """The model's own text, punctuation and spacing included, cut at the words its timestamps cover."""
    out: list[dict] = []
    for chunk in chunks:
        text, cursor, found = chunk["text"], 0, []
        if not text.strip():
            continue
        for word in chunk.get("words", []):
            at = text.find(word["word"].strip(), cursor)
            if at >= 0:
                found.append((at, word))
                cursor = at + len(word["word"].strip())
        found = found or [(0, chunk)]
        cuts = [0] + [at for at, _ in found[1:]] + [len(text)]
        for (_, word), start, end in zip(found, cuts, cuts[1:]):
            piece = text[start:end]
            if out and glued(out[-1]["text"], piece):
                out[-1]["text"] += piece
                out[-1]["end"] = word["end"]
            else:
                out.append({"text": piece, "start": word["start"], "end": word["end"]})
        if out:
            out[-1]["text"] = out[-1]["text"].rstrip() + separator
    return out


def segments(words: list[dict], turns: list) -> list:
    turns = sorted(turns, key=lambda turn: turn.start)
    spoken, previous = [], turns[0].speaker if turns else None
    for word in words:
        previous = speaker_at(word, turns, previous)
        spoken.append(previous)
    numbers = {who: n for n, who in enumerate(dict.fromkeys(spoken), 1)}
    groups: list[tuple] = []
    for word, who in zip(words, spoken):
        if groups:
            last_who, group = groups[-1]
            if who == last_who and not group[-1]["text"].rstrip().endswith(SENTENCE_ENDS) \
                    and word["end"] - group[0]["start"] <= MAX_SEGMENT_SECONDS:
                group.append(word)
                continue
        groups.append((who, [word]))
    return [SimpleNamespace(start=group[0]["start"], end=group[-1]["end"], text="".join(w["text"] for w in group).strip(),
                            speaker=f"Speaker {numbers[who]}" if len(numbers) > 1 else None)
            for who, group in groups]


def transcribe(wav: str, model: str, language: str) -> list:
    result = load("stt", model).generate(wav, language=language, word_timestamps=True, transcript_mode="clean")
    words = tokens(result.segments, "" if language in ("ja", "zh") else " ")
    turns = load("vad", SPEAKER_MODEL).generate(wav).segments
    return segments(words, turns)
