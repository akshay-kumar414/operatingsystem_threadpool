"""
tests.py  —  Unit & Integration Tests
Run with: python tests.py
"""

import unittest
import time
import threading
from thread_pool import ThreadPool, RejectionPolicy, ThreadState


class TestThreadPoolBasic(unittest.TestCase):

    def setUp(self):
        self.pool = ThreadPool(core_size=4, max_size=8, queue_capacity=10)

    def tearDown(self):
        self.pool.shutdown(wait=False)
        time.sleep(0.2)

    def test_submit_and_complete(self):
        results = []
        lock = threading.Lock()

        def task():
            time.sleep(0.05)
            with lock:
                results.append(1)

        for _ in range(10):
            self.pool.submit("test-task", task)

        time.sleep(1.5)
        self.assertEqual(len(results), 10)

    def test_metrics_active_count(self):
        barrier = threading.Barrier(5)

        def slow():
            barrier.wait(timeout=3)
            time.sleep(0.2)

        for _ in range(4):
            self.pool.submit("slow", slow)

        time.sleep(0.05)
        snap = self.pool.get_metrics()
        self.assertGreater(snap.active_threads, 0)

    def test_resize_increases_workers(self):
        initial = self.pool.core_size
        self.pool.resize(initial + 2)
        time.sleep(0.1)
        snap = self.pool.get_metrics()
        self.assertEqual(snap.total_threads, initial + 2)

    def test_pause_and_resume(self):
        self.pool.pause()
        snap = self.pool.get_metrics()
        self.assertEqual(snap.pool_state, "paused")
        self.pool.resume()
        snap = self.pool.get_metrics()
        self.assertEqual(snap.pool_state, "running")

    def test_shutdown_stops_pool(self):
        self.pool.shutdown(wait=True)
        snap = self.pool.get_metrics()
        self.assertEqual(snap.pool_state, "shutdown")

    def test_submit_after_shutdown_rejected(self):
        self.pool.shutdown(wait=False)
        time.sleep(0.1)
        result = self.pool.submit("late-task", lambda: None)
        self.assertIsNone(result)

    def test_completed_count_increments(self):
        for _ in range(5):
            self.pool.submit("count-task", lambda: time.sleep(0.05))
        time.sleep(1.0)
        snap = self.pool.get_metrics()
        self.assertEqual(snap.completed_count, 5)

    def test_rejection_discard_policy(self):
        pool = ThreadPool(core_size=1, max_size=1, queue_capacity=2,
                          rejection_policy=RejectionPolicy.DISCARD)
        # Fill queue beyond capacity
        for _ in range(10):
            pool.submit("fill", lambda: time.sleep(2))
        snap = pool.get_metrics()
        self.assertLessEqual(snap.queue_depth, 3)
        pool.shutdown(wait=False)

    def test_task_result_recorded(self):
        self.pool.submit("result-test", lambda: 42)
        time.sleep(0.3)
        results = self.pool.get_results()
        self.assertTrue(any(r.task_name == "result-test" for r in results))

    def test_concurrent_submits_thread_safe(self):
        errors = []

        def submitter():
            try:
                for _ in range(10):
                    self.pool.submit("concurrent", lambda: time.sleep(0.01))
                    time.sleep(0.01)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=submitter) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0,
                         f"Thread safety errors: {errors}")


class TestAnalytics(unittest.TestCase):
    def test_analytics_collects_data(self):
        from Analytics import Analytics
        pool = ThreadPool(core_size=2, max_size=4, queue_capacity=10)
        analytics = Analytics(pool, interval_sec=0.1)
        analytics.start()

        for _ in range(5):
            pool.submit("analytic-task", lambda: time.sleep(0.05))

        time.sleep(0.8)
        series = analytics.get_series()
        self.assertGreater(len(series), 0)

        analytics.stop()
        pool.shutdown(wait=False)


if __name__ == "__main__":
    print("=" * 60)
    print("Thread Pool Framework — Test Suite")
    print("=" * 60)
    unittest.main(verbosity=2)