"""轻量级图形操作界面（Tkinter，低内存、秒开）。"""
from __future__ import annotations

import contextlib
import ctypes
import io
import logging
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from .config import Config
from .flow.scheduler import TIME_FMT, load_schedule

MAX_LOG_LINES = 1500


class _QueueLogHandler(logging.Handler):
    def __init__(self, q: queue.Queue[tuple[str, str]]):
        super().__init__()
        self.q = q

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.q.put((record.levelname, msg))
        except Exception:
            pass


class App:
    def __init__(self, cfg: Config, acquire_fn, release_fn, build_fn, check_fn, start_fn, stop_fn):
        self.cfg = cfg
        self._acquire = acquire_fn
        self._release = release_fn
        self._build = build_fn
        self._check_fn = check_fn
        self._start_fn = start_fn
        self._stop_fn = stop_fn

        self._log_q: queue.Queue[tuple[str, str]] = queue.Queue()
        self._engine = None
        self._worker: threading.Thread | None = None
        self._running_label = ""
        self._running_start_state = ""
        self._closing = False

        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BCJH.Console.App")
            except Exception:
                pass

        self.root = tk.Tk()
        self.root.title("爆炒江湖 · 自动化控制台")
        self.root.geometry("900x580")
        self.root.minsize(780, 500)
        self._apply_icon()

        self._setup_style()
        self._build_ui()
        self._attach_logger()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_logs()
        self._refresh_queue()

    # ------------------------------------------------------------------ UI
    def _apply_icon(self) -> None:
        """加载自定义窗口和任务栏图标（优先 icon.ico / assets/icon.ico，其次 icon.png）。"""
        candidates = (
            self.cfg.root / "icon.ico",
            self.cfg.root / "assets" / "icon.ico",
            self.cfg.root / "icon.png",
            self.cfg.root / "assets" / "icon.png",
        )
        for p in candidates:
            if not p.exists():
                continue
            try:
                if p.suffix.lower() == ".ico":
                    self.root.iconbitmap(default=str(p))
                else:
                    img = tk.PhotoImage(file=str(p))
                    self._icon_img = img
                    self.root.iconphoto(True, img)
                return
            except Exception:
                pass

    def _setup_style(self) -> None:
        style = ttk.Style(self.root)
        for theme in ("vista", "clam", "default"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure(".", font=("Microsoft YaHei UI", 9))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Status.TLabel", font=("Microsoft YaHei UI", 9))
        style.configure("Treeview", rowheight=26, font=("Microsoft YaHei UI", 9))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=8)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=0, minsize=210)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # ---- 左侧菜单 ----
        left = ttk.Frame(main, padding=(0, 0, 8, 0))
        left.grid(row=0, column=0, sticky="ns")

        self._task_buttons: list[ttk.Button] = []

        grp_feat = ttk.LabelFrame(left, text="已有功能", padding=8)
        grp_feat.pack(fill=tk.X, pady=(0, 8))
        self.btn_scheduler = ttk.Button(grp_feat, text="▶ 启动调度器", command=self._toggle_scheduler)
        self.btn_scheduler.pack(fill=tk.X, pady=3)
        self._add_btn(grp_feat, "重启设置", lambda: self._start_engine("restart_setup", False, False, "重启设置"))
        self._add_btn(grp_feat, "开业", lambda: self._start_engine("home", False, True, "开业"))
        self._add_btn(grp_feat, "探索", lambda: self._start_engine("harvest_home", False, True, "探索"))

        grp_test = ttk.LabelFrame(left, text="测试脚本", padding=8)
        grp_test.pack(fill=tk.X, pady=(0, 8))
        self._add_btn(grp_test, "Test 1（重启设置）", lambda: self._start_engine("restart_setup", True, False, "Test 1 · 重启设置"))

        grp_ctrl = ttk.LabelFrame(left, text="控制与工具", padding=8)
        grp_ctrl.pack(fill=tk.X)
        self.btn_stop = ttk.Button(grp_ctrl, text="⏹ 停止当前任务", command=self._stop_engine, state=tk.DISABLED)
        self.btn_stop.pack(fill=tk.X, pady=3)
        self._add_btn(grp_ctrl, "环境自检", lambda: self._run_utility("环境自检", self._check_fn))
        self._add_btn(grp_ctrl, "模板工作台", self._open_studio, lock_task=False)

        row_emu = ttk.Frame(grp_ctrl)
        row_emu.pack(fill=tk.X, pady=(4, 0))
        b1 = ttk.Button(row_emu, text="启动模拟器", command=lambda: self._run_utility("启动模拟器", self._start_fn))
        b2 = ttk.Button(row_emu, text="关闭模拟器", command=lambda: self._run_utility("关闭模拟器", self._stop_fn))
        b1.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        b2.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._task_buttons.extend([b1, b2])

        # ---- 右侧：上调度器队列 + 下日志 ----
        right = ttk.Frame(main)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(0, weight=0)
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        grp_sched = ttk.LabelFrame(right, text="调度器队列（config/user.yaml）", padding=6)
        grp_sched.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        cols = ("task", "status", "next_time", "remain")
        self.tree = ttk.Treeview(grp_sched, columns=cols, show="headings", height=4)
        self.tree.heading("task", text="任务")
        self.tree.heading("status", text="状态")
        self.tree.heading("next_time", text="下次执行时间")
        self.tree.heading("remain", text="剩余时间")
        self.tree.column("task", width=120, anchor="w")
        self.tree.column("status", width=90, anchor="center")
        self.tree.column("next_time", width=170, anchor="center")
        self.tree.column("remain", width=120, anchor="center")
        self.tree.pack(fill=tk.X, expand=True)

        self.tree.insert("", tk.END, iid="restart", values=("重启设置 (restart)", "未运行", "-", "-"))
        self.tree.insert("", tk.END, iid="open", values=("开业 (open)", "未运行", "-", "-"))
        self.tree.insert("", tk.END, iid="explore", values=("探索 (explore)", "未运行", "-", "-"))

        grp_log = ttk.LabelFrame(right, text="运行日志", padding=6)
        grp_log.grid(row=1, column=0, sticky="nsew")
        grp_log.rowconfigure(0, weight=1)
        grp_log.columnconfigure(0, weight=1)

        self.txt_log = tk.Text(
            grp_log,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 9),
            bg="#1e1e1e",
            fg="#d4d4d4",
            insertbackground="#d4d4d4",
            relief=tk.FLAT,
            padx=6,
            pady=6,
        )
        sb = ttk.Scrollbar(grp_log, orient=tk.VERTICAL, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=sb.set)
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        self.txt_log.tag_config("INFO", foreground="#d4d4d4")
        self.txt_log.tag_config("WARNING", foreground="#cca700")
        self.txt_log.tag_config("ERROR", foreground="#f44747")

        log_bar = ttk.Frame(grp_log)
        log_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.lbl_status = ttk.Label(log_bar, text="状态: 空闲", style="Status.TLabel")
        self.lbl_status.pack(side=tk.LEFT)
        ttk.Button(log_bar, text="清空日志", command=self._clear_log).pack(side=tk.RIGHT)

    def _add_btn(self, parent, text: str, cmd, lock_task: bool = True) -> ttk.Button:
        btn = ttk.Button(parent, text=text, command=cmd)
        btn.pack(fill=tk.X, pady=3)
        if lock_task:
            self._task_buttons.append(btn)
        return btn

    # ------------------------------------------------------------------ 日志
    def _attach_logger(self) -> None:
        from .log import setup

        logger = setup(self.cfg)
        handler = _QueueLogHandler(self._log_q)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s | %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        self._logger = logger

    def _append_log(self, level: str, msg: str) -> None:
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, msg + "\n", level if level in ("INFO", "WARNING", "ERROR") else "INFO")
        lines = int(self.txt_log.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            self.txt_log.delete("1.0", f"{lines - MAX_LOG_LINES}.0")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.delete("1.0", tk.END)
        self.txt_log.configure(state=tk.DISABLED)

    def _poll_logs(self) -> None:
        if self._closing:
            return
        for _ in range(50):
            try:
                level, msg = self._log_q.get_nowait()
            except queue.Empty:
                break
            self._append_log(level, msg)
        self.root.after(150, self._poll_logs)

    # ------------------------------------------------------------------ 队列刷新
    def _refresh_queue(self) -> None:
        if self._closing:
            return
        sched_path = self.cfg.root / "config" / "user.yaml"
        try:
            sched = load_schedule(sched_path)
            now = datetime.now()
            cur_state = self._engine.state if self._engine is not None else ""
            ordered = sorted(
                (
                    ("restart", "重启设置 (restart)"),
                    ("open", "开业 (open)"),
                    ("explore", "探索 (explore)"),
                ),
                key=lambda item: sched[item[0]],
            )
            for idx, (key, label) in enumerate(ordered):
                dt = sched[key]
                diff = (dt - now).total_seconds()
                if diff <= 0:
                    remain_str = "已到期 / 就绪"
                else:
                    sec = int(diff)
                    h, rem = divmod(sec, 3600)
                    m, s = divmod(rem, 60)
                    remain_str = f"{h:02d}:{m:02d}:{s:02d}"

                if self._worker and self._worker.is_alive():
                    if key == "restart" and cur_state.startswith(("restart_", "avatar_", "theme_")):
                        st_str = "执行中"
                    elif key == "open" and cur_state.startswith(("home", "open_")):
                        st_str = "执行中"
                    elif key == "explore" and cur_state.startswith("harvest_"):
                        st_str = "执行中"
                    else:
                        st_str = "等待中"
                else:
                    st_str = "未运行"

                self.tree.move(key, "", idx)
                self.tree.item(key, values=(label, st_str, dt.strftime(TIME_FMT), remain_str))
        except Exception:
            pass

        if self._worker and self._worker.is_alive():
            st = self._engine.state if self._engine is not None else "-"
            self.lbl_status.configure(text=f"状态: 运行中 [{self._running_label}] ({st})")
        else:
            self.lbl_status.configure(text="状态: 空闲")

        self.root.after(1000, self._refresh_queue)

    # ------------------------------------------------------------------ 任务控制
    def _toggle_scheduler(self) -> None:
        if self._worker and self._worker.is_alive() and self._running_start_state == "scheduler":
            self._stop_engine()
        else:
            self._start_engine("scheduler", True, False, "调度器")

    def _set_running(self, running: bool) -> None:
        state_btn = tk.DISABLED if running else tk.NORMAL
        for b in self._task_buttons:
            b.configure(state=state_btn)
        if running and self._running_start_state == "scheduler":
            self.btn_scheduler.configure(text="⏹ 停止调度器", state=tk.NORMAL)
        elif running:
            self.btn_scheduler.configure(text="▶ 启动调度器", state=tk.DISABLED)
        else:
            self._running_start_state = ""
            self.btn_scheduler.configure(text="▶ 启动调度器", state=tk.NORMAL)
        self.btn_stop.configure(state=tk.NORMAL if running else tk.DISABLED)

    def _start_engine(self, start_state: str, test_mode: bool, stop_on_error: bool, label: str) -> None:
        if self._worker and self._worker.is_alive():
            return
        if not self._acquire():
            self._log_q.put(("ERROR", "已经有一个实例在运行，无法重复启动"))
            return

        self._running_label = label
        self._running_start_state = start_state
        self._set_running(True)
        self._log_q.put(("INFO", f"=== 启动 {label} ==="))

        def _worker():
            from .flow import Engine

            eng = None
            try:
                mumu, matcher, ocr = self._build(self.cfg)
                eng = Engine(
                    self.cfg, mumu, matcher, ocr, self._logger,
                    start_state=start_state, test_mode=test_mode, stop_on_error=stop_on_error,
                )
                self._engine = eng
                eng.run()
            except Exception as e:
                self._logger.error("运行失败: %s", e)
            finally:
                if eng is not None:
                    eng.stop()
                self._engine = None
                self._release()
                if not self._closing:
                    self.root.after(0, lambda: self._set_running(False))
                    self._log_q.put(("INFO", f"=== {label} 已停止 ==="))

        self._worker = threading.Thread(target=_worker, daemon=True)
        self._worker.start()

    def _stop_engine(self) -> None:
        if self._engine is not None:
            self._log_q.put(("WARNING", "正在停止当前任务…"))
            self._engine.stop()

    def _run_utility(self, label: str, fn) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._running_label = label
        self._set_running(True)

        def _worker():
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    fn(self.cfg)
            except Exception as e:
                buf.write(f"\n执行异常: {e}\n")
            finally:
                for line in buf.getvalue().splitlines():
                    self._log_q.put(("INFO", line))
                if not self._closing:
                    self.root.after(0, lambda: self._set_running(False))

        self._worker = threading.Thread(target=_worker, daemon=True)
        self._worker.start()

    def _open_studio(self) -> None:
        studio_exe = self.cfg.root / "Studio" / "Studio.exe"
        if studio_exe.exists():
            subprocess.Popen([str(studio_exe)], cwd=str(studio_exe.parent))
            self._log_q.put(("INFO", f"已启动模板工作台: {studio_exe}"))
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = pyw if pyw.exists() else Path(sys.executable)
            subprocess.Popen([str(exe), str(self.cfg.root / "tools" / "studio.py")], cwd=str(self.cfg.root))
            self._log_q.put(("INFO", "已启动集成模板工作台"))

    def _on_close(self) -> None:
        self._closing = True
        if self._engine is not None:
            self._engine.stop()
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0
