"""Singleton Sync Worker draining ``stream:pending_sync`` and rebuilding RO DuckDB snapshots."""
from __future__ import annotations

import logging
import signal
import time
from typing import Any

from src.config import get_sync_interval_seconds
from src.db import drain_and_rebuild_snapshot, get_runtime

logger = logging.getLogger(__name__)
_STOP = False


def run_once() -> dict[str, Any]:
    """Execute one drain + snapshot rebuild cycle."""
    return drain_and_rebuild_snapshot()


def main() -> int:
    """Run the singleton PlatformSyncWorker loop until SIGTERM/SIGINT."""
    global _STOP
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    def _handle_sig(_signum: int, _frame: Any) -> None:
        global _STOP
        _STOP = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    interval = get_sync_interval_seconds()
    rt = get_runtime()
    logger.info("Starting Portal PlatformSyncWorker (snapshot=%s, interval=%.1fs)", rt.snapshot_path, interval)

    while not _STOP:
        try:
            res = run_once()
            if res["acked"] or res["dlq"]:
                logger.info(
                    "Sync cycle: acked=%d retried=%d dlq=%d generation=%s",
                    res["acked"],
                    res["retried"],
                    res["dlq"],
                    res["generation"],
                )
        except Exception as exc:
            logger.exception("Sync worker cycle failed: %s", exc)
        time.sleep(interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
