import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

MIN_SCORE = 4
EDITOR_FIELDS = ("key_insights", "dense_summary", "context", "overview", "editor_source", "topics", "references", "youtube_clock")


@contextmanager
def publication_writer(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)
