"""
thread_pool.py  —  Module 2: Thread Pool Engine
Core concurrency logic: worker threads, blocking queue, lifecycle management.
No GUI code lives here.
"""

import threading
import queue
import time
import uuid
from enum import Enum
from dataclasses import dataclass, field
from typing import Callable, Optional, List
from collections import deque


class ThreadState(Enum):
    IDLE = "idle"
    ACTIVE = "active"
    BLOCKED = "blocked"
    TERMINATED = "terminated"


class RejectionPolicy(Enum):
    DISCARD = "discard"
    CALLER_RUNS = "caller_runs"
    BLOCK = "block"


@dataclass
class Task:
    name: str
    func: Callable
    priority: int = 1          # 0=high, 1=normal, 2=low
    task_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    submitted_at: float = field(default_factory=time.time)

    def __lt__(self, other):
        return self.priority < other.priority


@dataclass
class TaskResult:
    task_id: str
    task_name: str
    success: bool
    result: object
    error: Optional[Exception]
    duration_ms: float
    thread_id: int
    completed_at: float = field(default_factory=time.time)


class MetricsSnapshot:
    def __init__(self):
        self.active_threads = 0
        self.idle_threads = 0
        self.blocked_threads = 0
        self.total_threads = 0
        self.queue_depth = 0
        self.queue_capacity = 0
        self.completed_count = 0
        self.failed_count = 0
        self.avg_latency_ms = 0.0
        self.pool_state = "stopped"
        self.thread_details: List[dict] = []
        self.recent_events: List[str] = []


class WorkerThread(threading.Thread):
    """A single reusable worker in the pool."""

    def __init__(self, thread_id: int, task_queue: queue.PriorityQueue,
                 pool_ref, result_callback: Callable):
        super().__init__(daemon=True)
        self.thread_id = thread_id
        self.task_queue = task_queue
        self.pool_ref = pool_ref
        self.result_callback = result_callback

        self.state = ThreadState.IDLE
        self.current_task: Optional[Task] = None
        self.current_task_progress: float = 0.0
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()

    def run(self):
        while not self._stop_event.is_set():
            try:
                # Block waiting for a task (timeout lets us check stop_event)
                _, task = self.task_queue.get(timeout=0.3)
            except queue.Empty:
                with self._state_lock:
                    if not self._stop_event.is_set():
                        self.state = ThreadState.IDLE
                        self.current_task = None
                        self.current_task_progress = 0.0
                continue

            if task is None:  # Poison pill shutdown signal
                self.task_queue.task_done()
                break

            with self._state_lock:
                self.state = ThreadState.ACTIVE
                self.current_task = task
                self.current_task_progress = 0.0

            self.pool_ref._log_event(
                f"Thread-{self.thread_id:02d} picked up '{task.name}'"
            )

            start = time.time()
            error = None
            result = None
            try:
                result = task.func()
            except Exception as e:
                error = e
            finally:
                duration_ms = (time.time() - start) * 1000
                self.task_queue.task_done()
                with self._state_lock:
                    self.state = ThreadState.IDLE
                    self.current_task = None
                    self.current_task_progress = 0.0

                task_result = TaskResult(
                    task_id=task.task_id,
                    task_name=task.name,
                    success=(error is None),
                    result=result,
                    error=error,
                    duration_ms=round(duration_ms, 2),
                    thread_id=self.thread_id,
                )
                self.result_callback(task_result)

        with self._state_lock:
            self.state = ThreadState.TERMINATED

    def stop(self):
        self._stop_event.set()

    def get_state_snapshot(self) -> dict:
        with self._state_lock:
            return {
                "thread_id": self.thread_id,
                "state": self.state.value,
                "task_name": self.current_task.name if self.current_task else "—",
                "task_id": self.current_task.task_id if self.current_task else None,
                "progress": round(self.current_task_progress, 1),
            }


class ThreadPool:
    """
    Thread Pool Engine
    ------------------
    Manages a fixed-to-dynamic pool of WorkerThreads consuming from a
    priority BlockingQueue. Thread-safe for concurrent submit() calls.
    """

    def __init__(self,
                 core_size: int = 4,
                 max_size: int = 8,
                 queue_capacity: int = 20,
                 rejection_policy: RejectionPolicy = RejectionPolicy.BLOCK):

        self.core_size = core_size
        self.max_size = max_size
        self.queue_capacity = queue_capacity
        self.rejection_policy = rejection_policy

        self._task_queue: queue.PriorityQueue = queue.PriorityQueue(
            maxsize=queue_capacity
        )
        self._workers: List[WorkerThread] = []
        self._pool_lock = threading.RLock()
        self._results: deque = deque(maxlen=500)
        self._results_lock = threading.Lock()
        self._event_log: deque = deque(maxlen=200)
        self._event_lock = threading.Lock()

        self._completed_count = 0
        self._failed_count = 0
        self._latency_samples: deque = deque(maxlen=50)

        self._state = "stopped"    # stopped | running | paused | shutdown
        self._paused = False
        self._pause_event = threading.Event()
        self._pause_event.set()    # Not paused by default

        self._start_workers(core_size)
        self._state = "running"
        self._log_event(
            f"Pool started — {core_size} core threads, queue cap {queue_capacity}"
        )

    # ------------------------------------------------------------------ #
    #  Public API                                                          #
    # ------------------------------------------------------------------ #

    def submit(self, name: str, func: Callable, priority: int = 1) -> Optional[str]:
        """Submit a task. Returns task_id or None if rejected."""
        with self._pool_lock:
            if self._state not in ("running", "paused"):
                self._log_event(f"Rejected '{name}' — pool is {self._state}", "WARN")
                return None

        task = Task(name=name, func=func, priority=priority)

        if self.rejection_policy == RejectionPolicy.BLOCK:
            try:
                self._task_queue.put((priority, task), block=True, timeout=5)
            except queue.Full:
                self._log_event(f"Rejected '{name}' — queue full after timeout", "ERR")
                return None
        elif self.rejection_policy == RejectionPolicy.DISCARD:
            try:
                self._task_queue.put_nowait((priority, task))
            except queue.Full:
                self._log_event(f"Discarded '{name}' — queue full", "WARN")
                return None
        elif self.rejection_policy == RejectionPolicy.CALLER_RUNS:
            try:
                self._task_queue.put_nowait((priority, task))
            except queue.Full:
                self._log_event(f"Caller-runs '{name}'", "WARN")
                func()
                return task.task_id

        self._log_event(f"Submitted '{name}' [pri={priority}] → queue")
        return task.task_id

    def resize(self, new_size: int):
        """Dynamically add or remove worker threads."""
        new_size = max(1, min(new_size, self.max_size))
        with self._pool_lock:
            current = len(self._workers)
            if new_size > current:
                self._start_workers(new_size - current)
                self._log_event(
                    f"Pool resized: {current} → {new_size} threads"
                )
            elif new_size < current:
                to_remove = current - new_size
                for _ in range(to_remove):
                    self._task_queue.put((99, None))  # Poison pills
                self._log_event(
                    f"Pool shrinking: {current} → {new_size} threads"
                )
                self._workers = [w for w in self._workers if w.is_alive()]
            self.core_size = new_size

    def pause(self):
        """Pause accepting new tasks (workers finish current tasks)."""
        with self._pool_lock:
            if self._state == "running":
                self._state = "paused"
                self._paused = True
                self._pause_event.clear()
                self._log_event("Pool paused — finishing active tasks", "WARN")

    def resume(self):
        """Resume a paused pool."""
        with self._pool_lock:
            if self._state == "paused":
                self._state = "running"
                self._paused = False
                self._pause_event.set()
                self._log_event("Pool resumed")

    def shutdown(self, wait: bool = True):
        """Graceful shutdown — drain queue then terminate all threads."""
        with self._pool_lock:
            if self._state == "shutdown":
                return
            self._state = "shutdown"
            self._log_event("Graceful shutdown initiated — draining queue...", "WARN")

        if wait:
            self._task_queue.join()

        for _ in self._workers:
            self._task_queue.put((99, None))  # One poison pill per worker

        for worker in self._workers:
            worker.stop()
            if wait:
                worker.join(timeout=3)

        self._log_event("All threads terminated. Pool stopped.", "ERR")

    def get_metrics(self) -> MetricsSnapshot:
        """Return a thread-safe snapshot for the GUI to render."""
        snap = MetricsSnapshot()
        snap.queue_depth = self._task_queue.qsize()
        snap.queue_capacity = self.queue_capacity
        snap.pool_state = self._state

        with self._results_lock:
            snap.completed_count = self._completed_count
            snap.failed_count = self._failed_count
            if self._latency_samples:
                snap.avg_latency_ms = round(
                    sum(self._latency_samples) / len(self._latency_samples), 1
                )

        with self._pool_lock:
            snap.thread_details = [w.get_state_snapshot() for w in self._workers]

        snap.active_threads = sum(
            1 for t in snap.thread_details if t["state"] == "active"
        )
        snap.idle_threads = sum(
            1 for t in snap.thread_details if t["state"] == "idle"
        )
        snap.blocked_threads = sum(
            1 for t in snap.thread_details if t["state"] == "blocked"
        )
        snap.total_threads = len(snap.thread_details)

        with self._event_lock:
            snap.recent_events = list(self._event_log)[-20:]

        return snap

    def get_results(self) -> List[TaskResult]:
        with self._results_lock:
            return list(self._results)

    # ------------------------------------------------------------------ #
    #  Internal helpers                                                    #
    # ------------------------------------------------------------------ #

    def _start_workers(self, count: int):
        for _ in range(count):
            tid = len(self._workers)
            worker = WorkerThread(
                thread_id=tid,
                task_queue=self._task_queue,
                pool_ref=self,
                result_callback=self._on_task_done,
            )
            self._workers.append(worker)
            worker.start()

    def _on_task_done(self, result: TaskResult):
        with self._results_lock:
            self._results.appendleft(result)
            if result.success:
                self._completed_count += 1
                self._latency_samples.append(result.duration_ms)
            else:
                self._failed_count += 1

        status = "OK" if result.success else "ERR"
        self._log_event(
            f"Thread-{result.thread_id:02d} completed '{result.task_name}' "
            f"in {result.duration_ms:.0f}ms [{status}]",
            status
        )

    def _log_event(self, message: str, level: str = "INFO"):
        ts = time.strftime("%H:%M:%S")
        entry = f"[{ts}] [{level}] {message}"
        with self._event_lock:
            self._event_log.append(entry)