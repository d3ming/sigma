from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager

from . import timing

YTDLP_PACE = ["--sleep-requests", "2", "--sleep-interval", "10", "--max-sleep-interval", "30"]
DOWNLOAD_SECONDS = int(os.environ.get("SIGMA_DOWNLOAD_SECONDS", "900"))  # a trickling server must not hold the queue
DEFAULT_THREADS = 4  # faster-whisper CPU threads; SIGMA_WHISPER_THREADS overrides
YT_403_BACKOFF = (3, 8)
_youtube_lock = threading.Lock()
_model = None


class Budget:
    def __init__(self, minutes: float, per_episode: float | None = None):
        self.left, self.used = minutes * 60, 0.0
        self.per_episode = per_episode * 60 if per_episode else None

    def take(self) -> float:
        return min(self.left, self.per_episode or self.left)

    def spend(self, seconds: float) -> None:
        self.left -= seconds
        self.used += seconds


DEFAULT_MODELS = {"mlx": "CohereLabs/cohere-transcribe-2.0", "faster": "base.en"}
MODULES = {"mlx": "mlx_audio", "faster": "faster_whisper"}
ALIASES = {"faster-whisper": "faster", "faster_whisper": "faster", "mlx-whisper": "mlx"}
BACKEND_CHOICES = ["auto", "mlx", "faster-whisper", "faster"]
LANGUAGE_MODELS = {"mlx": "mlx-community/whisper-large-v3-turbo", "faster": "base"}
LANGUAGE_WINDOWS = 5
PREFETCH = os.environ.get("SIGMA_PREFETCH", "1") != "0"  # download the next episode while the current one transcribes


def has_module(name: str) -> bool:
    from importlib.util import find_spec

    return find_spec(name) is not None


def backend() -> str:
    """SIGMA_WHISPER_BACKEND=mlx|faster|auto. Auto: MLX on Apple silicon when mlx_audio imports, else faster-whisper."""
    choice = os.environ.get("SIGMA_WHISPER_BACKEND", "auto").strip().lower()
    choice = ALIASES.get(choice, choice)
    if choice in MODULES:
        return choice
    if sys.platform == "darwin" and platform.machine() == "arm64" and has_module(MODULES["mlx"]):
        return "mlx"
    return "faster"


def available() -> bool:
    return has_module(MODULES[backend()])


def model_name(be: str | None = None) -> str:
    be = be or backend()
    fallback = "base" if be == "faster" and language() != "en" else DEFAULT_MODELS[be]
    name = os.environ.get("SIGMA_WHISPER_MODEL") or fallback
    if language() != "en" and name.rstrip("/").endswith(".en"):
        raise ValueError(f"{name} is English-only and cannot process source language {language()}")
    return name


def language() -> str:
    return os.environ.get("SIGMA_WHISPER_LANGUAGE", "en").strip().lower()


def short_model(name: str | None = None) -> str:
    """'mlx-community/whisper-large-v3-turbo' -> 'large-v3-turbo'; 'cohere-transcribe-2.0' and 'base.en' stay."""
    base = (name or model_name()).rstrip("/").rsplit("/", 1)[-1]
    return base.removeprefix("whisper-")


def label(used: float, extra: str = "") -> str:
    """transcript_source label: backend model and audio minutes, so the source is auditable."""
    locale = f", {language()}" if language() != "en" else ""
    name = short_model()
    family = "" if name.startswith("cohere") else "whisper "
    return f"{family}{name} ({round(used / 60)} min{extra}{locale})"


def threads() -> int:
    env = os.environ.get("SIGMA_WHISPER_THREADS")
    return max(1, int(env)) if env else min(DEFAULT_THREADS, os.cpu_count() or 1)


def model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel

        _model = WhisperModel(model_name("faster"), device="cpu", compute_type="int8", cpu_threads=threads())
    return _model


def audio_seconds(path: str) -> float | None:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        return float(out)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


class WrongLanguage(Exception):
    """Most of the audio is in another language: a model told to write the expected one invents fluent text."""


def heard_languages(path: str) -> list[str]:
    """The language heard in each of LANGUAGE_WINDOWS half-minutes spread evenly over the audio."""
    import numpy as np

    seconds, clips = audio_seconds(path) or 0, []
    for n in range(LANGUAGE_WINDOWS):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(seconds * (n + 0.5) / LANGUAGE_WINDOWS), "-t", "30", "-i", path,
                              "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, timeout=300).stdout
        if raw:
            clips.append(np.frombuffer(raw, np.int16).astype(np.float32) / 32768)
    if not clips:
        return []
    if backend() == "faster":
        from faster_whisper import WhisperModel

        listener = WhisperModel(LANGUAGE_MODELS["faster"], device="cpu", compute_type="int8", cpu_threads=threads())
        return [listener.detect_language(clip)[0] for clip in clips]
    import mlx.core as mx
    from mlx_whisper.audio import N_FRAMES, log_mel_spectrogram, pad_or_trim
    from mlx_whisper.transcribe import ModelHolder

    listener = ModelHolder.get_model(LANGUAGE_MODELS["mlx"], mx.float16)
    mels = [pad_or_trim(log_mel_spectrogram(clip, n_mels=listener.dims.n_mels), N_FRAMES, axis=-2) for clip in clips]
    return [max(probs, key=probs.get) for probs in listener.detect_language(mx.stack(mels).astype(mx.float16))[1]]


def check_language(path: str) -> None:
    """Refuse audio that is mostly not in the default language. SIGMA_WHISPER_LANGUAGE states the language and skips this."""
    if "SIGMA_WHISPER_LANGUAGE" in os.environ:
        return
    with timing.span("language"):
        heard = heard_languages(path)
    if heard.count(language()) * 2 < len(heard):
        raise WrongLanguage(f"audio samples were heard as {', '.join(heard)}, not {language()}")


def segments_until(segs, limit: float) -> list[dict]:
    out = []
    for s in segs:
        if s.start >= limit:
            break
        out.append({"start": s.start, "speaker": getattr(s, "speaker", None), "text": s.text.strip()})
    return out


def trim_audio(path: str, limit: float) -> str | None:
    """Copy the first `limit` seconds of path to a temp file with ffmpeg; None if that fails (caller uses the full file)."""
    import tempfile

    fd, out = tempfile.mkstemp(suffix=".wav", prefix="pa-trim-")
    os.close(fd)
    try:
        with timing.span("ffmpeg"):
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-t", str(limit), "-ac", "1", "-ar", "16000", out],
                               capture_output=True, timeout=1800)
        if r.returncode == 0 and os.path.getsize(out) > 0:
            return out
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        os.unlink(out)
    except OSError:
        pass
    return None


def run_mlx(path: str, limit: float | None = None, *, task: str = "transcribe", converted: bool = False) -> tuple[list, float]:
    """Cohere with speaker labels, or an mlx-whisper model, on the Apple GPU. Returns (segments, audio seconds)."""
    from types import SimpleNamespace

    if sys.platform == "darwin" and "/opt/homebrew/bin" not in os.environ.get("PATH", ""):
        os.environ["PATH"] += os.pathsep + "/opt/homebrew/bin"  # ffmpeg/ffprobe for a daemonized run with a bare PATH
    name = model_name("mlx")
    use_cohere = "cohere" in name.lower() and task == "transcribe"
    duration = audio_seconds(path)
    src, trimmed = path, None
    cut = limit is not None and duration and limit < duration
    if cut or (use_cohere and not converted):
        trimmed = trim_audio(path, limit if cut else duration or 86400)  # MLX reads the whole file; cut first so the budget bounds GPU time
        src = trimmed or path
    try:
        if use_cohere:
            from . import cohere

            segs = cohere.transcribe(src, name, language())
            return segs, duration or (segs[-1].end if segs else 0.0)
        import mlx_whisper

        res = mlx_whisper.transcribe(src, path_or_hf_repo=name, language=language(), task=task,
                                     condition_on_previous_text=False)  # no carry-over: stops hallucination loops on long audio
    finally:
        if trimmed:
            try:
                os.unlink(trimmed)
            except OSError:
                pass
    segs = [SimpleNamespace(start=s["start"], end=s["end"], text=s["text"]) for s in res.get("segments", [])]
    return segs, duration or (segs[-1].end if segs else 0.0)


def run_faster(path: str, *, task: str = "transcribe") -> tuple[list, float]:
    segs, info = model().transcribe(path, language=language(), task=task, beam_size=1, vad_filter=True)
    return segs, info.duration


@contextmanager
def _locked(what: str):
    from . import heavy

    with timing.span("lock_wait"):
        fd = heavy.take(what)
    try:
        yield
    finally:
        heavy.release(fd)


def transcribe_file(path: str, budget: Budget, converted: bool = False) -> tuple[list[dict] | None, float, float]:
    """Whisper a downloaded file under Sigma's whisper lock, held for this file only so other Sigma runs get in between.
    Returns (segments, seconds transcribed, media seconds): fewer seconds than the media means the budget cut it short."""
    limit = budget.take()
    with _locked(f"sigma whisper ({round(limit / 60)} min budget)"):
        check_language(path)
        if backend() == "mlx":
            segs, duration = run_mlx(path, limit, converted=True) if converted else run_mlx(path, limit)
        else:
            segs, duration = run_faster(path)
        out = segments_until(segs, limit)
    used = min(limit, duration)
    budget.spend(used)
    return out or None, used, duration


def translate_file(path: str) -> tuple[list[dict], float]:
    name = short_model()
    if "turbo" in name or "cohere" in name or name.endswith(".en"):
        raise ValueError("English translation requires a multilingual non-turbo Whisper model")
    with _locked("sigma whisper English translation"):
        segs, duration = run_mlx(path, task="translate") if backend() == "mlx" else run_faster(path, task="translate")
        return segments_until(segs, duration), duration


def complete(used: float, media: float | None) -> bool:
    return media is not None and used >= media


RETRIES = int(os.environ.get("SIGMA_DOWNLOAD_RETRIES", "3"))  # extra attempts after the first
BACKOFF = float(os.environ.get("SIGMA_DOWNLOAD_BACKOFF", "10"))  # seconds; doubles each attempt


class DownloadError(Exception):
    """Download failed after retries; .attempts and .errors describe each try."""

    def __init__(self, msg: str, attempts: int, errors: list[str], transient: bool):
        super().__init__(msg)
        self.attempts, self.errors, self.transient = attempts, errors, transient


def describe(exc: Exception) -> str:
    code = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} {code}" if code else type(exc).__name__


def transient(exc: Exception) -> bool:
    """Retry 5xx, 429, timeouts and connection drops; never 4xx like 404/403."""
    import requests

    code = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(exc, requests.HTTPError):
        return code is not None and (code >= 500 or code == 429)
    return isinstance(exc, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                            TimeoutError, ConnectionError))


def download(audio_url: str, dest, retries: int | None = None, backoff: float | None = None, sleep=None, get=None) -> int:
    """Stream audio_url into the open file dest with retry+exponential backoff. Returns attempts used."""
    import time

    import requests

    from .ingest import UA

    retries = RETRIES if retries is None else retries
    backoff = BACKOFF if backoff is None else backoff
    sleep, get = sleep or time.sleep, get or requests.get
    errors = []
    with timing.span("download"):
        for attempt in range(1, retries + 2):
            dest.seek(0), dest.truncate()
            deadline = time.monotonic() + DOWNLOAD_SECONDS
            try:
                with get(audio_url, stream=True, timeout=60, headers=UA) as r:
                    r.raise_for_status()
                    for chunk in r.iter_content(1 << 20):
                        dest.write(chunk)
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"download over {DOWNLOAD_SECONDS}s")
                dest.flush()
                return attempt
            except Exception as exc:
                errors.append(describe(exc))
                if not transient(exc) or attempt > retries:
                    raise DownloadError(errors[-1], attempt, errors, transient(exc)) from exc
                sleep(backoff * 2 ** (attempt - 1))
    raise AssertionError("unreachable")


class Prefetch:
    """Download an episode's audio, from its enclosure or its YouTube video, in a background thread, and for MLX convert it
    to 16 kHz WAV there too. result() joins and re-raises the download's own error, so a failed prefetch is handled exactly
    like a failed inline download."""

    def __init__(self, audio_url: str | None = None, video_id: str | None = None):
        import threading

        self.url, self.video_id, self.error, self.path, self.converted = audio_url, video_id, None, None, False
        self.dir = tempfile.mkdtemp(prefix="pa-prefetch-")
        self.spans = timing.Collector()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        with timing.use(self.spans):
            self._fetch()

    def _fetch(self) -> None:
        try:
            if self.url:
                path = os.path.join(self.dir, "a.audio")
                with open(path, "wb") as f:
                    download(self.url, f)
            else:
                path = download_youtube(self.video_id, self.dir)
            if backend() == "mlx" and (wav := trim_audio(path, audio_seconds(path) or 86400)):
                os.unlink(path)
                path = shutil.move(wav, os.path.join(self.dir, "a.wav"))
                self.converted = True
            self.path = path
        except BaseException as exc:  # surfaced by result(), in the transcribe loop's own error handling
            self.error = exc

    def result(self) -> str:
        self._thread.join()
        if self.error:
            raise self.error
        return self.path

    def cleanup(self) -> None:
        self._thread.join()  # or the thread could write its file after the folder is gone
        shutil.rmtree(self.dir, ignore_errors=True)


def transcribe_prefetched(pf: Prefetch, budget: Budget | None) -> tuple[list[dict] | None, float, float | None]:
    try:
        with timing.span("download_wait"):
            path = pf.result()
        if not budget or budget.take() < 60:
            return None, 0.0, None
        return transcribe_file(path, budget, converted=True) if pf.converted else transcribe_file(path, budget)
    finally:
        pf.cleanup()
        if spans := timing.current():
            for name, seconds in pf.spans.sums.items():
                spans.add(name, seconds)


def transcribe(audio_url: str | None, budget: Budget | None) -> tuple[list[dict] | None, float, float | None]:
    if not audio_url or not budget or budget.take() < 60:
        return None, 0.0, None
    with tempfile.NamedTemporaryFile(suffix=".audio") as f:
        download(audio_url, f)
        return transcribe_file(f.name, budget)


def ytdlp_audio_cmd(video_id: str, out: str) -> list[str]:
    return [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "-f", "bestaudio", *YTDLP_PACE, "-o", out,
            f"https://www.youtube.com/watch?v={video_id}"]


class YouTubeBlocked(Exception):
    """YouTube asked this IP to prove it is not a bot."""


def download_youtube(video_id: str, folder: str) -> str:
    """Download a video's audio into folder. One yt-dlp at a time, so its pacing holds; a 403 is often passing."""
    cmd = ytdlp_audio_cmd(video_id, os.path.join(folder, "a.%(ext)s"))
    with _youtube_lock, timing.span("download"):
        for wait in (*YT_403_BACKOFF, None):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if not r.returncode:
                return glob.glob(os.path.join(folder, "a.*"))[0]
            sys.stderr.write(r.stderr)
            if "not a bot" in r.stderr:
                raise YouTubeBlocked(f"YouTube bot check on {video_id}")
            if wait is None or not ("403" in r.stderr or "Forbidden" in r.stderr):
                raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
            time.sleep(wait)


def transcribe_youtube(video_id: str, budget: Budget | None) -> tuple[list[dict] | None, float, float | None]:
    if not budget or budget.take() < 60 or not available():
        return None, 0.0, None
    with tempfile.TemporaryDirectory() as d:
        return transcribe_file(download_youtube(video_id, d), budget)
