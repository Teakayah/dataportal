"""Singleton Sync Worker draining ``portal:stream:pending_sync`` and rebuilding RO DuckDB snapshots."""
from __future__ import annotations

import argparse
import logging
import signal
import time
from typing import Any

from platform_core.config import ConfigError

from src.config import get_sync_interval_seconds
from src.db import drain_and_rebuild_snapshot, get_runtime

logger = logging.getLogger(__name__)
_STOP = False


def run_once(*, force_snapshot: bool = True) -> dict[str, Any]:
    """Execute one drain + snapshot rebuild cycle."""
    return drain_and_rebuild_snapshot(force_snapshot=force_snapshot)


def main(argv: list[str] | None = None) -> int:
    """Run the singleton PlatformSyncWorker loop until SIGTERM/SIGINT."""
    global _STOP
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Drain and publish one snapshot, then exit.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    def _handle_sig(_signum: int, _frame: Any) -> None:
        global _STOP
        _STOP = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    interval = get_sync_interval_seconds()
    rt = get_runtime()
    logger.info("Starting Portal PlatformSyncWorker (snapshot=%s, interval=%.1fs)", rt.snapshot_path, interval)

    refresh_at = 0.0
    while not _STOP:
        try:
            res = run_once(force_snapshot=args.once or time.monotonic() >= refresh_at)
            if res["generation"] is not None:
                refresh_at = time.monotonic() + 300
            if res["acked"] or res["dlq"]:
                logger.info(
                    "Sync cycle: acked=%d retried=%d dlq=%d generation=%s",
                    res["acked"],
                    res["retried"],
                    res["dlq"],
                    res["generation"],
                )
        except ConfigError as exc:
            logger.error("%s", exc)
            return 1
        except Exception as exc:
            refresh_at = 0.0
            logger.error("Sync worker cycle failed (%s).", type(exc).__name__)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
