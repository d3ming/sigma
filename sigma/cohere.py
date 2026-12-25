from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from . import timing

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


def chunk_bounds(waveform, rate: int) -> list[tuple[int, int]]:
    """The upstream model's quiet-boundary split: at most 35s, cut at the quietest 0.1s of the last 5s."""
    import mlx.core as mx

    size, search, window = 35 * rate, 5 * rate, 1600
    bounds, position, total = [], 0, len(waveform)
    while position < total:
        end = min(position + size, total)
        if end < total:
            start = end - search
            count = len(range(start, end - window, window))
            frames = waveform[start:start + count * window].reshape(count, window)
            end = start + window * int(mx.argmin(mx.mean(frames ** 2, axis=1)).item())
        bounds.append((position, end))
        position = end
    return bounds


def decode_batch(stt, memory, valid, prompt: list[int], budget: int) -> list[list[int]]:
    import mlx.core as mx

    eos = stt.config.eos_token_id
    ids = mx.array([prompt] * memory.shape[0])
    done = mx.zeros(memory.shape[0], mx.bool_)
    cache, steps = stt.make_cache(), []
    for step in range(budget):
        token = mx.argmax(stt.decode(ids, memory, valid, cache)[:, -1], axis=-1)
        done = done | (token == eos)
        mx.async_eval(token, done)
        steps.append(token)
        ids = token[:, None]
        if step % 8 == 7 and mx.all(done).item():
            break
    rows = mx.stack(steps, axis=1).tolist()
    return [row[:row.index(eos)] if eos in row else row for row in rows]


def batched_chunks(stt, waveform, bounds: list[tuple[int, int]], language: str, size: int) -> list[dict]:
    """Same chunks as `generate(word_timestamps=True)`, `size` at a time."""
    import mlx.core as mx
    import numpy as np
    from mlx_audio.stt.models.cohere_asr_v2.alignment import WordAligner, _is_chinese_or_japanese_script

    config, rate = stt.config, stt.sample_rate
    prompt = stt.prompt_tokens(language or "auto", "clean")
    budget = min(1024, config.decoder_config.get("max_position_embeddings", 4096) - len(prompt))
    dtype = stt.model["encoder"].subsampler.layers[0].weight.dtype
    aligner = WordAligner(stt._tokenizer)
    out, pending = [], []
    with ThreadPoolExecutor(max_workers=1) as pool:
        for first in range(0, len(bounds), size):
            group = bounds[first:first + size]
            features, lengths = stt._frontend([waveform[start:end] for start, end in group])
            features = features.astype(dtype)
            encoded, valid, states = stt.encode(features, lengths, timestamps=True)
            memory = stt.model["decoder"].proj(encoded)
            rows = decode_batch(stt, memory, valid, prompt, budget)
            ctc = stt.word_timestamp_head[config.word_timestamp_layer](
                states[config.word_timestamp_layer].astype(mx.float32))
            boundary_states = states[config.word_boundary_layer]
            for row, ((start, end), length, ids) in enumerate(zip(group, lengths.tolist(), rows)):
                text = stt._tokenizer.decode(ids, skip_special_tokens=True).strip()
                # One row at a time: the boundary head normalizes over the whole sequence, padding included.
                boundary = stt.word_boundary_head(
                    boundary_states[row:row + 1, :(length + 7) // 8].astype(mx.float32),
                    features[row:row + 1, :length].astype(mx.float32))
                spoken = "zh" if language in (None, "auto") and _is_chinese_or_japanese_script(text) else language
                out.append({"start": start / rate, "end": end / rate, "text": text})
                pending.append(pool.submit(aligner.align, text, spoken, np.array(ctc[row]), np.array(boundary[0]),
                                           length, start / rate))
        for chunk, words in zip(out, pending):
            chunk["words"] = words.result()
    return out


def recognize(stt, wav: str, language: str) -> list[dict]:
    """SIGMA_COHERE_BATCH chunks per pass (default 16); 1 is the upstream one-chunk loop, as is any batching failure."""
    size = int(os.environ.get("SIGMA_COHERE_BATCH") or 16)
    if size > 1:
        try:
            from mlx_audio.stt.utils import load_audio

            waveform = load_audio(wav, sr=stt.sample_rate)
            bounds = chunk_bounds(waveform, stt.sample_rate)
            if len(bounds) > 1:
                return batched_chunks(stt, waveform, bounds, language, size)
        except Exception as error:
            print(f"cohere: batched decoding failed, retrying one chunk at a time: {error!r}", file=sys.stderr)
    return stt.generate(wav, language=language, word_timestamps=True, transcript_mode="clean").segments


def transcribe(wav: str, model: str, language: str, timings: dict | None = None) -> list:
    """`timings`, when given, receives seconds spent in "load", "stt" and "diarize"."""
    marks = [time.perf_counter()]
    with timing.span("stt_load"):
        stt, vad = load("stt", model), load("vad", SPEAKER_MODEL)
    marks.append(time.perf_counter())
    with timing.span("stt"):
        words = tokens(recognize(stt, wav, language), "" if language in ("ja", "zh") else " ")
    marks.append(time.perf_counter())
    with timing.span("diarize"):
        turns = vad.generate(wav).segments
    marks.append(time.perf_counter())
    if timings is not None:
        timings.update(zip(("load", "stt", "diarize"), (end - start for start, end in zip(marks, marks[1:]))))
    with timing.span("merge"):
        return segments(words, turns)
