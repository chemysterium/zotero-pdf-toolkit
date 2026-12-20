"""Progress messages shared by the batch and the GUI subprocess reader."""

import json

PREFIX = "\x1eprogress "


def emit_progress(done: int, total: int, label: str = "") -> None:
    print(PREFIX + json.dumps([done, total, label], ensure_ascii=False), flush=True)


def read_progress(line: str) -> tuple[int, int, str] | None:
    if not line.startswith(PREFIX):
        return None
    try:
        done, total, label = json.loads(line[len(PREFIX):])
    except (ValueError, TypeError):
        return None
    if type(done) is int and type(total) is int and 0 <= done <= total and isinstance(label, str):
        return done, total, label
    return None
