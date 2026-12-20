"""Read system-wide CPU utilization on the local computer."""

import psutil


def cpu_usage() -> float | None:
    try:
        return psutil.cpu_percent(interval=None)
    except (OSError, psutil.Error):
        return None
