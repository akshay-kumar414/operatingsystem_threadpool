"""
analytics.py  —  Module 3: Analytics & Metrics Collector
Collects time-series data from the pool and provides chart-ready structures.
"""

import time
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import List, Deque


@dataclass
class TimePoint:
    timestamp: float
    active_threads: int
    idle_threads: int
    queue_depth: int
    completed_delta: int
    avg_latency_ms: float


class Analytics:
    """
    Polls the thread pool metrics at a fixed interval and stores
    time-series data for the chart widgets.
    """

    def __init__(self, pool, interval_sec: float = 0.5, history: int = 60):
        self.pool = pool
        self.interval = interval_sec
        self.history = history

        self._series: Deque[TimePoint] = deque(maxlen=history)
        self._lock = threading.Lock()
        self._last_completed = 0

        self._running = False
        self._thread: threading.Thread = None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._collect_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _collect_loop(self):
        while self._running:
            snap = self.pool.get_metrics()
            delta = snap.completed_count - self._last_completed
            self._last_completed = snap.completed_count

            pt = TimePoint(
                timestamp=time.time(),
                active_threads=snap.active_threads,
                idle_threads=snap.idle_threads,
                queue_depth=snap.queue_depth,
                completed_delta=delta,
                avg_latency_ms=snap.avg_latency_ms,
            )
            with self._lock:
                self._series.append(pt)

            time.sleep(self.interval)

    def get_series(self) -> List[TimePoint]:
        with self._lock:
            return list(self._series)

    def get_throughput_series(self):
        """Returns (relative_seconds, tasks_per_interval) lists for charting."""
        series = self.get_series()
        if not series:
            return [], []
        t0 = series[0].timestamp
        xs = [round(p.timestamp - t0, 1) for p in series]
        ys = [p.completed_delta for p in series]
        return xs, ys

    def get_thread_state_series(self):
        """Returns (relative_seconds, active_list, idle_list) for charting."""
        series = self.get_series()
        if not series:
            return [], [], []
        t0 = series[0].timestamp
        xs = [round(p.timestamp - t0, 1) for p in series]
        active = [p.active_threads for p in series]
        idle = [p.idle_threads for p in series]
        return xs, active, idle

    def get_queue_series(self):
        series = self.get_series()
        if not series:
            return [], []
        t0 = series[0].timestamp
        xs = [round(p.timestamp - t0, 1) for p in series]
        qs = [p.queue_depth for p in series]
        return xs, qs

    def get_latency_series(self):
        series = self.get_series()
        if not series:
            return [], []
        t0 = series[0].timestamp
        xs = [round(p.timestamp - t0, 1) for p in series]
        ls = [p.avg_latency_ms for p in series]
        return xs, ls