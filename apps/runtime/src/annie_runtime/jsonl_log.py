"""Append-only JSONL under var/logs, one folder a day: numbers and fixed words, never dialogue."""

import json
import logging
from datetime import datetime

log = logging.getLogger(__name__)


def append_rows(folder, name, rows, *, now=datetime.now):
    """Rows written; blocking, so call it in a thread. A full disk loses the log, nothing else."""
    day = folder / f"{now():%Y%m%d}"
    try:
        day.mkdir(parents=True, exist_ok=True)
        with (day / f"{name}.jsonl").open("a", encoding="utf-8") as file:
            file.writelines(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                            for row in rows)
    except OSError as exc:
        log.warning("日志写入失败 file=%s error=%s", day / name, exc)
        return 0
    return len(rows)
