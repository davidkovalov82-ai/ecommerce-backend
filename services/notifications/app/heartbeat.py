"""Помощник за liveness/readiness heartbeat на фоновите процеси."""

import os
import tempfile
import time
from pathlib import Path

DEFAULT_CONSUMER_HEARTBEAT_PATH = "/tmp/notifications_consumer_heartbeat"
DEFAULT_WORKER_HEARTBEAT_PATH = "/tmp/notifications_worker_heartbeat"


def write_heartbeat(path: str | Path) -> None:
    """Атомарно записва текущия Unix timestamp във heartbeat файла."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".hb_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{time.time():.6f}")
        os.replace(tmp_name, target)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def is_heartbeat_fresh(path: str | Path, max_age_seconds: float) -> bool:
    """Проверява дали heartbeat файлът съществува и е по-нов от max_age_seconds."""
    try:
        raw = Path(path).read_text(encoding="utf-8").strip()
        ts = float(raw)
    except (OSError, ValueError):
        return False
    return (time.time() - ts) <= max_age_seconds
