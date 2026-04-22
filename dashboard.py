"""
dashboard.py  —  Module 1: GUI Dashboard
Tkinter-based real-time dashboard. Polls the thread pool every 500ms
and redraws all widgets. No threading logic lives here.
"""

import tkinter as tk
from tkinter import ttk, font as tkfont
import threading
import time
import random
import math

from thread_pool import ThreadPool, RejectionPolicy
from Analytics import Analytics

# ── Colour palette ──────────────────────────────────────────────────────────
BG         = "#0f1117"
BG2        = "#1a1d27"
BG3        = "#252836"
BORDER     = "#2e3248"
TEXT       = "#e8eaf6"
TEXT2      = "#8b90b0"
TEXT3      = "#5c6080"
GREEN      = "#3ecf8e"
GREEN_DIM  = "#1a5c3e"
AMBER      = "#f59e0b"
AMBER_DIM  = "#5c3d06"
RED        = "#ef4444"
RED_DIM    = "#5c1a1a"
BLUE       = "#60a5fa"
BLUE_DIM   = "#1a3a5c"
PURPLE     = "#a78bfa"

POLL_MS    = 500


class MetricCard(tk.Frame):
    def __init__(self, parent, label, value="0", sub="", **kwargs):
        super().__init__(parent, bg=BG2, **kwargs)
        self.configure(padx=16, pady=12)
        tk.Label(self, text=label, bg=BG2, fg=TEXT2,
                 font=("Helvetica", 10)).pack(anchor="w")
        self.val_label = tk.Label(self, text=value, bg=BG2, fg=TEXT,
                                  font=("Helvetica", 26, "bold"))
        self.val_label.pack(anchor="w")
        self.sub_label = tk.Label(self, text=sub, bg=BG2, fg=TEXT3,
                                  font=("Helvetica", 9))
        self.sub_label.pack(anchor="w")

    def update(self, value, sub=None):
        self.val_label.config(text=str(value))
        if sub is not None:
            self.sub_label.config(text=sub)


class ThreadRow(tk.Frame):
    STATE_COLORS = {
        "active": GREEN,
        "idle": TEXT3,
        "blocked": AMBER,
        "terminated": RED,
    }

    def __init__(self, parent, thread_id):
        super().__init__(parent, bg=BG2)
        self.configure(pady=4, padx=12)
        self.thread_id = thread_id

        # Dot
        self.dot = tk.Canvas(self, width=10, height=10, bg=BG2,
                              highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self._dot_item = self.dot.create_oval(1, 1, 9, 9, fill=TEXT3,
                                              outline="")

        # Thread ID
        tk.Label(self, text=f"T-{thread_id:02d}", bg=BG2, fg=TEXT2,
                 font=("Courier", 10), width=5, anchor="w").pack(side="left")

        # State label
        self.state_label = tk.Label(self, text="idle", bg=BG2, fg=TEXT3,
                                    font=("Helvetica", 10), width=8,
                                    anchor="w")
        self.state_label.pack(side="left")

        # Progress bar canvas
        self.bar_canvas = tk.Canvas(self, width=120, height=6, bg=BG3,
                                    highlightthickness=0)
        self.bar_canvas.pack(side="left", padx=8)
        self._bar = self.bar_canvas.create_rectangle(0, 0, 0, 6,
                                                     fill=GREEN, outline="")

        # Task name
        self.task_label = tk.Label(self, text="—", bg=BG2, fg=TEXT3,
                                   font=("Helvetica", 9), anchor="w",
                                   width=18)
        self.task_label.pack(side="left")

    def update(self, state: str, task_name: str, progress: float):
        color = self.STATE_COLORS.get(state, TEXT3)
        self.dot.itemconfig(self._dot_item, fill=color)
        self.state_label.config(text=state, fg=color)
        bar_w = int(120 * min(progress / 100.0, 1.0))
        self.bar_canvas.coords(self._bar, 0, 0, bar_w, 6)
        self.bar_canvas.itemconfig(self._bar, fill=color)
        short = task_name[:18] if task_name else "—"
        self.task_label.config(text=short, fg=TEXT2 if task_name != "—" else TEXT3)


class MiniChart(tk.Canvas):
    """Sparkline-style canvas chart."""

    def __init__(self, parent, height=60, color=GREEN, label="", **kwargs):
        super().__init__(parent, height=height, bg=BG3,
                         highlightthickness=0, **kwargs)
        self.color = color
        self.label = label
        self._data = []
        self.bind("<Configure>", lambda e: self._redraw())

    def update_data(self, data):
        self._data = list(data)
        self._redraw()

    def _redraw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 4 or not self._data:
            return

        # Label
        if self.label:
            self.create_text(6, 4, text=self.label, anchor="nw",
                             fill=TEXT3, font=("Helvetica", 8))

        data = self._data[-w:]
        if not data:
            return
        mn, mx = min(data), max(data)
        span = mx - mn if mx != mn else 1
        pad = 14

        def y(v):
            return h - pad - int((v - mn) / span * (h - pad - 6))

        pts = []
        for i, v in enumerate(data):
            x = int(i / max(len(data) - 1, 1) * (w - 2)) + 1
            pts.append((x, y(v)))

        # Fill polygon
        poly = [1, h] + [c for p in pts for c in p] + [pts[-1][0], h]
        self.create_polygon(poly, fill=self.color, outline="", stipple="gray50")

        # Line
        if len(pts) >= 2:
            flat = [c for p in pts for c in p]
            self.create_line(flat, fill=self.color, width=1.5,
                             smooth=True)

        # Current value
        last = self._data[-1]
        self.create_text(w - 4, 4, text=f"{last:.0f}",
                         anchor="ne", fill=self.color,
                         font=("Helvetica", 9, "bold"))


class Dashboard(tk.Tk):
    def __init__(self, pool: ThreadPool, analytics: Analytics):
        super().__init__()
        self.pool = pool
        self.analytics = analytics
        self._thread_rows: dict[int, ThreadRow] = {}
        self._pool_running = True

        self.title("Thread Pool Dashboard")
        self.configure(bg=BG)
        self.geometry("920x780")
        self.resizable(True, True)

        self._build_ui()
        self._poll()

    # ── UI construction ────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_topbar()
        main = tk.Frame(self, bg=BG)
        main.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        self._build_metrics_row(main)
        mid = tk.Frame(main, bg=BG)
        mid.pack(fill="both", expand=True, pady=(10, 0))
        mid.columnconfigure(0, weight=2)
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)

        self._build_thread_monitor(mid)
        self._build_controls(mid)
        self._build_charts_row(main)
        self._build_log(main)

    def _build_topbar(self):
        bar = tk.Frame(self, bg=BG2, pady=10, padx=16)
        bar.pack(fill="x", padx=14, pady=(14, 10))
        tk.Label(bar, text="Thread Pool Dashboard", bg=BG2, fg=TEXT,
                 font=("Helvetica", 14, "bold")).pack(side="left")
        self.status_badge = tk.Label(bar, text=" Running ", bg=GREEN_DIM,
                                     fg=GREEN, font=("Helvetica", 10, "bold"),
                                     padx=8, pady=2)
        self.status_badge.pack(side="right")

    def _build_metrics_row(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(0, 10))
        for i in range(4):
            row.columnconfigure(i, weight=1)

        self.m_active = MetricCard(row, "Active threads", "0", "of 0 pool size")
        self.m_active.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.m_done = MetricCard(row, "Tasks completed", "0", "this session")
        self.m_done.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self.m_queue = MetricCard(row, "Queue depth", "0", "of 0 capacity")
        self.m_queue.grid(row=0, column=2, sticky="ew", padx=(0, 8))
        self.m_lat = MetricCard(row, "Avg latency", "0 ms", "per task")
        self.m_lat.grid(row=0, column=3, sticky="ew")

    def _build_thread_monitor(self, parent):
        frame = tk.Frame(parent, bg=BG2, padx=0, pady=0)
        frame.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr = tk.Frame(frame, bg=BG2, padx=12, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Thread monitor", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 11, "bold")).pack(side="left")

        sep = tk.Frame(frame, bg=BORDER, height=1)
        sep.pack(fill="x")

        self.thread_frame = tk.Frame(frame, bg=BG2)
        self.thread_frame.pack(fill="both", expand=True, padx=0, pady=4)

    def _build_controls(self, parent):
        frame = tk.Frame(parent, bg=BG2)
        frame.grid(row=0, column=1, sticky="nsew")

        hdr = tk.Frame(frame, bg=BG2, padx=12, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Submit task", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 11, "bold")).pack(side="left")
        tk.Frame(frame, bg=BORDER, height=1).pack(fill="x")

        body = tk.Frame(frame, bg=BG2, padx=12, pady=10)
        body.pack(fill="both", expand=True)

        # Task name
        tk.Label(body, text="Task name", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(anchor="w")
        self.task_name_var = tk.StringVar(value="")
        tk.Entry(body, textvariable=self.task_name_var, bg=BG3, fg=TEXT,
                 insertbackground=TEXT, relief="flat",
                 font=("Helvetica", 11)).pack(fill="x", pady=(2, 8))

        # Priority
        tk.Label(body, text="Priority", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(anchor="w")
        self.priority_var = tk.StringVar(value="Normal")
        pri_frame = tk.Frame(body, bg=BG2)
        pri_frame.pack(fill="x", pady=(2, 8))
        for p in ("High", "Normal", "Low"):
            tk.Radiobutton(pri_frame, text=p, variable=self.priority_var,
                           value=p, bg=BG2, fg=TEXT2,
                           selectcolor=BG3,
                           activebackground=BG2,
                           font=("Helvetica", 9)).pack(side="left", padx=(0, 8))

        # Duration slider
        tk.Label(body, text="Simulated duration", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(anchor="w")
        self.dur_var = tk.IntVar(value=1000)
        dur_row = tk.Frame(body, bg=BG2)
        dur_row.pack(fill="x", pady=(2, 8))
        tk.Scale(dur_row, from_=200, to=5000, resolution=100,
                 orient="horizontal", variable=self.dur_var,
                 bg=BG2, fg=TEXT2, troughcolor=BG3,
                 highlightthickness=0, showvalue=False,
                 length=140).pack(side="left")
        self.dur_label = tk.Label(dur_row, textvariable=self.dur_var,
                                  bg=BG2, fg=TEXT, font=("Helvetica", 9))
        self.dur_label.pack(side="left", padx=(4, 0))
        tk.Label(dur_row, text="ms", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(side="left")

        # Pool size slider
        tk.Label(body, text="Pool size", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(anchor="w")
        self.pool_size_var = tk.IntVar(value=self.pool.core_size)
        ps_row = tk.Frame(body, bg=BG2)
        ps_row.pack(fill="x", pady=(2, 8))
        tk.Scale(ps_row, from_=1, to=16, resolution=1,
                 orient="horizontal", variable=self.pool_size_var,
                 bg=BG2, fg=TEXT2, troughcolor=BG3,
                 highlightthickness=0, showvalue=False,
                 length=140,
                 command=lambda v: self.pool.resize(int(float(v)))).pack(side="left")
        tk.Label(ps_row, textvariable=self.pool_size_var, bg=BG2, fg=TEXT,
                 font=("Helvetica", 9)).pack(side="left", padx=(4, 0))
        tk.Label(ps_row, text="threads", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 9)).pack(side="left")

        # Buttons
        btn_style = dict(bg=BG3, fg=TEXT, relief="flat",
                         font=("Helvetica", 10), cursor="hand2",
                         padx=8, pady=5)
        tk.Button(body, text="Submit task ↗", command=self._submit_task,
                  **btn_style).pack(fill="x", pady=(4, 4))

        ctrl_row = tk.Frame(body, bg=BG2)
        ctrl_row.pack(fill="x")
        self.pause_btn = tk.Button(ctrl_row, text="Pause",
                                   command=self._toggle_pause, **btn_style)
        self.pause_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Button(ctrl_row, text="Shutdown", fg=RED, bg=BG3, relief="flat",
                  font=("Helvetica", 10), cursor="hand2",
                  command=self._shutdown,
                  padx=8, pady=5).pack(side="left", fill="x", expand=True)

        # Batch stress test
        tk.Button(body, text="Stress test (50 tasks)", bg=BLUE_DIM, fg=BLUE,
                  relief="flat", font=("Helvetica", 10), cursor="hand2",
                  command=self._stress_test,
                  padx=8, pady=5).pack(fill="x", pady=(4, 0))

    def _build_charts_row(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        for i in range(4):
            row.columnconfigure(i, weight=1)

        self.chart_throughput = MiniChart(row, color=GREEN, label="throughput (tasks/s)")
        self.chart_throughput.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.chart_active = MiniChart(row, color=BLUE, label="active threads")
        self.chart_active.grid(row=0, column=1, sticky="ew", padx=(0, 6))
        self.chart_queue = MiniChart(row, color=AMBER, label="queue depth")
        self.chart_queue.grid(row=0, column=2, sticky="ew", padx=(0, 6))
        self.chart_latency = MiniChart(row, color=PURPLE, label="latency (ms)")
        self.chart_latency.grid(row=0, column=3, sticky="ew")

    def _build_log(self, parent):
        frame = tk.Frame(parent, bg=BG2)
        frame.pack(fill="both", expand=True, pady=(10, 0))

        hdr = tk.Frame(frame, bg=BG2, padx=12, pady=8)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Event log", bg=BG2, fg=TEXT2,
                 font=("Helvetica", 11, "bold")).pack(side="left")
        tk.Frame(frame, bg=BORDER, height=1).pack(fill="x")

        self.log_text = tk.Text(frame, bg=BG2, fg=TEXT2, relief="flat",
                                font=("Courier", 9), height=8,
                                state="disabled", wrap="none",
                                padx=12, pady=6,
                                insertbackground=TEXT)
        scrollbar = tk.Scrollbar(frame, orient="vertical",
                                 command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.log_text.tag_config("OK",   foreground=GREEN)
        self.log_text.tag_config("ERR",  foreground=RED)
        self.log_text.tag_config("WARN", foreground=AMBER)
        self.log_text.tag_config("INFO", foreground=BLUE)

    # ── Polling & refresh ──────────────────────────────────────────────────

    def _poll(self):
        snap = self.pool.get_metrics()
        self._refresh_metrics(snap)
        self._refresh_threads(snap)
        self._refresh_charts()
        self._refresh_log(snap)
        self._refresh_status(snap)
        self.after(POLL_MS, self._poll)

    def _refresh_metrics(self, snap):
        self.m_active.update(snap.active_threads,
                             f"of {snap.total_threads} pool size")
        self.m_done.update(snap.completed_count)
        self.m_queue.update(snap.queue_depth,
                            f"of {snap.queue_capacity} capacity")
        self.m_lat.update(f"{snap.avg_latency_ms:.0f} ms")

    def _refresh_threads(self, snap):
        existing_ids = set(self._thread_rows.keys())
        new_ids = {t["thread_id"] for t in snap.thread_details}

        for tid in existing_ids - new_ids:
            self._thread_rows[tid].destroy()
            del self._thread_rows[tid]

        for detail in snap.thread_details:
            tid = detail["thread_id"]
            if tid not in self._thread_rows:
                row = ThreadRow(self.thread_frame, tid)
                row.pack(fill="x", pady=1)
                self._thread_rows[tid] = row
            self._thread_rows[tid].update(
                detail["state"], detail["task_name"], detail["progress"]
            )

    def _refresh_charts(self):
        series = self.analytics.get_series()
        if not series:
            return
        self.chart_throughput.update_data([p.completed_delta for p in series])
        self.chart_active.update_data([p.active_threads for p in series])
        self.chart_queue.update_data([p.queue_depth for p in series])
        self.chart_latency.update_data([p.avg_latency_ms for p in series])

    def _refresh_log(self, snap):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        for line in snap.recent_events:
            tag = "INFO"
            if "[OK]" in line or "[ERR]" == line[line.find("[", 10):line.find("[", 10)+5]:
                tag = "OK"
            if "[ERR]" in line:
                tag = "ERR"
            elif "[WARN]" in line:
                tag = "WARN"
            elif "[INFO]" in line:
                tag = "INFO"
            self.log_text.insert("end", line + "\n", tag)
        self.log_text.config(state="disabled")

    def _refresh_status(self, snap):
        state = snap.pool_state
        configs = {
            "running":  (" Running ",  GREEN_DIM, GREEN),
            "paused":   (" Paused ",   AMBER_DIM, AMBER),
            "shutdown": (" Stopped ",  RED_DIM,   RED),
            "stopped":  (" Stopped ",  RED_DIM,   RED),
        }
        text, bg, fg = configs.get(state, (" Unknown ", BG3, TEXT2))
        self.status_badge.config(text=text, bg=bg, fg=fg)

    # ── Actions ────────────────────────────────────────────────────────────

    def _submit_task(self):
        name = self.task_name_var.get().strip()
        if not name:
            import random
            name = random.choice([
                "compute", "fetch", "process", "io-write",
                "render", "sort", "parse", "hash", "encode"
            ]) + f"-{random.randint(100,999)}"

        pri_map = {"High": 0, "Normal": 1, "Low": 2}
        priority = pri_map[self.priority_var.get()]
        duration_ms = self.dur_var.get()

        def task_func():
            time.sleep(duration_ms / 1000.0)
            return f"result of {name}"

        self.pool.submit(name, task_func, priority)
        self.task_name_var.set("")

    def _stress_test(self):
        def run():
            for i in range(50):
                dur = random.randint(300, 2000)
                def make_task(n=i, d=dur):
                    def t():
                        time.sleep(d / 1000.0)
                        return f"stress-{n}"
                    return t
                self.pool.submit(f"stress-{i:03d}", make_task(), priority=1)
                time.sleep(0.05)
        threading.Thread(target=run, daemon=True).start()

    def _toggle_pause(self):
        snap = self.pool.get_metrics()
        if snap.pool_state == "running":
            self.pool.pause()
            self.pause_btn.config(text="Resume")
        else:
            self.pool.resume()
            self.pause_btn.config(text="Pause")

    def _shutdown(self):
        self.pool.shutdown(wait=False)


# ── Entry point ─────────────────────────────────────────────────────────────

def main():
    pool = ThreadPool(
        core_size=4,
        max_size=16,
        queue_capacity=20,
        rejection_policy=RejectionPolicy.BLOCK,
    )
    analytics = Analytics(pool, interval_sec=0.5)
    analytics.start()

    app = Dashboard(pool, analytics)
    app.mainloop()

    analytics.stop()
    pool.shutdown(wait=False)


if __name__ == "__main__":
    main()