"""Read recent entries from a Claude Code session transcript (JSONL)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path


def recent_entries(transcript_path: object, max_bytes: int) -> Iterator[dict]:
    """Parsed entries from the last ``max_bytes`` of the transcript, newest first.

    Yields nothing when the path is missing or unreadable. Lines that are not JSON objects,
    including the partial first line of the tail, are skipped.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        return
    try:
        with Path(transcript_path).open("rb") as transcript:
            transcript.seek(0, os.SEEK_END)
            transcript.seek(max(0, transcript.tell() - max_bytes))
            lines = transcript.read().splitlines()
    except (OSError, ValueError):
        # ValueError: a path with an embedded NUL byte.
        return
    for line in reversed(lines):
        try:
            entry = json.loads(line.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict):
            yield entry
