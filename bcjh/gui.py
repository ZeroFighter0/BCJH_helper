"""轻量级图形操作界面（Tkinter，低内存、秒开）。"""
from __future__ import annotations

import contextlib
import ctypes
import io
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from .config import Config
from .device.mumu import detect_running_mumus
from .flow.scheduler import (
    TIME_FMT,
    load_emulator_settings,
    load_restart_settings,
    load_schedule,
    save_emulator_settings,
    save_restart_settings,
    update_next_run,
)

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
        self._auto_detect_emulator_on_startup()

    def _auto_detect_emulator_on_startup(self) -> None:
        """初次启动控制台（或未记录有效模拟器路径/端口）时，后台自动检测当前运行的模拟器并写入 user.yaml。"""
        sched_path = self.cfg.root / "config" / "user.yaml"
        emu = load_emulator_settings(sched_path)
        mgr_str = str(emu.get("emulator_manager") or "")
        adb_port = int(emu.get("adb_port") or 0)
        if adb_port > 0 and mgr_str and Path(mgr_str).exists():
            return

        def _detect() -> None:
            instances = detect_running_mumus()
            if len(instances) == 1:
                info = instances[0]
                save_emulator_settings(
                    sched_path,
                    manager=str(info.get("manager") or ""),
                    adb=str(info.get("adb") or ""),
                    adb_port=int(info.get("adb_port") or 0),
                )
                self._log_q.put((
                    "INFO",
                    f"已自动检测到模拟器: 端口={info.get('adb_port')}, "
                    f"MuMuManager={info.get('manager')}, ADB={info.get('adb')}（已写入 config/user.yaml）",
                ))
            elif len(instances) > 1:
                # 多个模拟器同时运行时仅记录路径，不自动选定端口，提示用户自行填入
                first = instances[0]
                save_emulator_settings(
                    sched_path,
                    manager=str(first.get("manager") or ""),
                    adb=str(first.get("adb") or ""),
                )
                desc = "、".join(
                    f"{x.get('instance_name') or x.get('instance_index')}(端口 {x.get('adb_port')})"
                    for x in instances
                )
                self._log_q.put((
                    "WARNING",
                    f"检测到多个正在运行的模拟器：{desc}，请在「重启设置 ▾」中自行填入目标 ADB 端口号",
                ))
            else:
                self._log_q.put((
                    "WARNING",
                    "未自动检测到正在运行的 MuMu 模拟器；可先启动模拟器后在「重启设置 ▾」中点击「自动检测」或手动填写 ADB 端口",
                ))

        threading.Thread(target=_detect, daemon=True).start()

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
        self._add_btn(grp_feat, "重启设置 ▾", self._open_restart_settings, lock_task=False)
        self._add_btn(grp_feat, "开业 ▾", self._open_open_settings, lock_task=False)
        self._add_btn(grp_feat, "探索", lambda: self._start_engine("harvest_home", False, True, "探索"))
        self._add_btn(grp_feat, "每日奖励", lambda: self._start_engine("daily_reward_home", False, True, "每日奖励"))
        self._add_btn(grp_feat, "每周奖励", lambda: self._start_engine("weekly_reward_home", False, True, "每周奖励"))

        grp_test = ttk.LabelFrame(left, text="测试脚本", padding=8)
        grp_test.pack(fill=tk.X, pady=(0, 8))
        self._add_btn(grp_test, "Test 1（重启设置）", lambda: self._start_engine("restart_setup", True, False, "Test 1 · 重启设置"))

        grp_ctrl = ttk.LabelFrame(left, text="控制与工具", padding=8)
        grp_ctrl.pack(fill=tk.X)
        self.btn_stop = ttk.Button(grp_ctrl, text="⏹ 停止当前任务", command=self._stop_engine, state=tk.DISABLED)
        self.btn_stop.pack(fill=tk.X, pady=3)
        self._add_btn(grp_ctrl, "环境自检", lambda: self._run_utility("环境自检", self._check_fn))
        self._add_btn(grp_ctrl, "模板工作台", self._open_studio, lock_task=False)
        self._add_btn(grp_ctrl, "更新", lambda: self._run_utility("检查更新", self._check_and_pull_update))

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
        self.tree = ttk.Treeview(grp_sched, columns=cols, show="headings", height=5)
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
        self.tree.insert("", tk.END, iid="daily_reward", values=("每日奖励 (daily_reward)", "未运行", "-", "-"))
        self.tree.insert("", tk.END, iid="weekly_reward", values=("每周奖励 (weekly_reward)", "未运行", "-", "-"))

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
                    ("daily_reward", "每日奖励 (daily_reward)"),
                    ("weekly_reward", "每周奖励 (weekly_reward)"),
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
                    elif key == "daily_reward" and cur_state.startswith("daily_reward_"):
                        st_str = "执行中"
                    elif key == "weekly_reward" and cur_state.startswith("weekly_reward_"):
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
    def _open_restart_settings(self) -> None:
        """弹出「重启设置」二次菜单，用于修改重启间隔、重启提前间隔与 ADB 端口号。"""
        sched_path = self.cfg.root / "config" / "user.yaml"
        interval_min, lead_min = load_restart_settings(sched_path)
        emu_cfg = load_emulator_settings(sched_path)
        cur_port = int(emu_cfg.get("adb_port") or 0)

        win = tk.Toplevel(self.root)
        win.title("重启设置")
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()

        frm = ttk.Frame(win, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)

        def _fmt_num(v: float) -> str:
            return str(int(v)) if v == int(v) else f"{v:g}"

        var_interval = tk.StringVar(value=_fmt_num(interval_min))
        var_lead = tk.StringVar(value=_fmt_num(lead_min))
        var_port = tk.StringVar(value=str(cur_port) if cur_port > 0 else "")
        detected_paths: dict[str, str] = {}

        ttk.Label(frm, text="重启间隔（分钟）：").grid(row=0, column=0, sticky="w", pady=6)
        ent_interval = ttk.Entry(frm, textvariable=var_interval, width=16)
        ent_interval.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=6)
        ttk.Label(frm, text="超过该间隔自动休眠关模拟器", foreground="#666666").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        ttk.Label(frm, text="重启提前间隔（分钟）：").grid(row=2, column=0, sticky="w", pady=6)
        ent_lead = ttk.Entry(frm, textvariable=var_lead, width=16)
        ent_lead.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=6)
        ttk.Label(frm, text="在下次任务前多少分钟唤醒重启", foreground="#666666").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        ttk.Label(frm, text="ADB 端口号：").grid(row=4, column=0, sticky="w", pady=6)
        port_row = ttk.Frame(frm)
        port_row.grid(row=4, column=1, sticky="ew", padx=(8, 0), pady=6)
        ent_port = ttk.Entry(port_row, textvariable=var_port, width=10)
        ent_port.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def _detect_port() -> None:
            instances = detect_running_mumus()
            if not instances:
                messagebox.showwarning("自动检测", "未检测到正在运行的 MuMu 模拟器，请先启动模拟器。", parent=win)
                return
            if len(instances) > 1:
                detected_paths["manager"] = str(instances[0].get("manager") or "")
                detected_paths["adb"] = str(instances[0].get("adb") or "")
                desc = "\n".join(
                    f"- {x.get('instance_name') or x.get('instance_index')}：端口 {x.get('adb_port')}"
                    for x in instances
                )
                self._log_q.put(("WARNING", f"检测到多个正在运行的模拟器，请自行填入目标 ADB 端口号：\n{desc}"))
                messagebox.showwarning(
                    "检测到多个模拟器",
                    f"检测到多个正在运行的模拟器，请自行填入目标 ADB 端口号：\n\n{desc}",
                    parent=win,
                )
                return
            info = instances[0]
            p = int(info.get("adb_port") or 0)
            if p > 0:
                var_port.set(str(p))
            detected_paths["manager"] = str(info.get("manager") or "")
            detected_paths["adb"] = str(info.get("adb") or "")
            messagebox.showinfo(
                "自动检测成功",
                f"检测到模拟器实例：{info.get('instance_name') or info.get('instance_index')}\nADB 端口：{p}",
                parent=win,
            )

        ttk.Button(port_row, text="自动检测", width=8, command=_detect_port).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(frm, text="留空或 0 表示自动获取，保存后写入 user.yaml", foreground="#666666").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )

        def _save() -> bool:
            try:
                iv = float(var_interval.get().strip())
                ld = float(var_lead.get().strip())
            except ValueError:
                messagebox.showerror("输入错误", "请输入有效的数字（单位：分钟）", parent=win)
                return False
            if iv < 0 or ld < 0:
                messagebox.showerror("输入错误", "间隔时间不能为负数", parent=win)
                return False
            if ld > iv and iv > 0:
                messagebox.showerror("输入错误", "重启提前间隔不能大于重启间隔", parent=win)
                return False

            port_str = var_port.get().strip()
            if not port_str:
                port_val = 0
            else:
                try:
                    port_val = int(port_str)
                except ValueError:
                    messagebox.showerror("输入错误", "ADB 端口号必须为整数（如 16384）", parent=win)
                    return False
                if not (0 <= port_val <= 65535):
                    messagebox.showerror("输入错误", "ADB 端口号必须在 0 ~ 65535 之间", parent=win)
                    return False

            save_restart_settings(sched_path, iv, ld)
            save_emulator_settings(
                sched_path,
                manager=detected_paths.get("manager"),
                adb=detected_paths.get("adb"),
                adb_port=port_val,
            )
            port_desc = str(port_val) if port_val > 0 else "自动"
            self._log_q.put((
                "INFO",
                f"重启设置已更新: 重启间隔={_fmt_num(iv)}分钟, 提前间隔={_fmt_num(ld)}分钟, ADB端口={port_desc}",
            ))
            win.destroy()
            return True

        def _run_now() -> None:
            if not _save():
                return
            self._start_engine("restart_setup", False, False, "重启设置")

        btns = ttk.Frame(frm)
        btns.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Button(btns, text="保存设置", command=_save).pack(side=tk.LEFT, padx=(0, 6))
        btn_run = ttk.Button(btns, text="立即执行一次", command=_run_now)
        if self._worker and self._worker.is_alive():
            btn_run.configure(state=tk.DISABLED)
        btn_run.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="取消", command=win.destroy).pack(side=tk.RIGHT)

        self._center_dialog(win)
        ent_interval.focus_set()

    def _center_dialog(self, win: tk.Toplevel) -> None:
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _open_open_settings(self) -> None:
        """弹出「开业」二次菜单，支持将下次开业时间重置为当前时间或立即执行。"""
        sched_path = self.cfg.root / "config" / "user.yaml"
        cur_next = load_schedule(sched_path)["open"]

        win = tk.Toplevel(self.root)
        win.title("开业设置")
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()

        frm = ttk.Frame(win, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text=f"当前下次开业时间：{cur_next.strftime(TIME_FMT)}").pack(anchor="w", pady=(0, 10))

        def _reset_now() -> None:
            dt = update_next_run(sched_path, "open", 0)
            self._log_q.put(("INFO", f"已将「开业」下次执行时间重置为当前时间: {dt.strftime(TIME_FMT)}"))
            win.destroy()

        def _run_once() -> None:
            win.destroy()
            self._start_engine("home", False, True, "开业")

        btns = ttk.Frame(frm)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="立即开业", command=_reset_now).pack(side=tk.LEFT, padx=(0, 6))
        btn_run = ttk.Button(btns, text="立即执行一次", command=_run_once)
        if self._worker and self._worker.is_alive():
            btn_run.configure(state=tk.DISABLED)
        btn_run.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="取消", command=win.destroy).pack(side=tk.RIGHT)

        self._center_dialog(win)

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

    def _check_and_pull_update(self, cfg: Config) -> None:
        """从 GitHub 远程检测更新并拉取最新代码（在后台线程中运行）。"""
        git_exe = shutil.which("git")
        if not git_exe:
            print("更新失败：未检测到 git，请先安装 Git 并加入 PATH。")
            self.root.after(0, lambda: messagebox.showerror("更新失败", "未检测到 git，请先安装 Git 并加入 PATH。"))
            return

        repo_dir = cfg.root
        if not (repo_dir / ".git").exists():
            print(f"更新失败：{repo_dir} 不是 Git 仓库。")
            self.root.after(0, lambda: messagebox.showerror("更新失败", f"当前目录不是 Git 仓库：\n{repo_dir}"))
            return

        flags = 0x08000000 if os.name == "nt" else 0

        def _git(*args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [git_exe, *args],
                cwd=str(repo_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=flags,
            )

        print("正在连接 GitHub 检查更新 (git fetch origin)…")
        r_fetch = _git("fetch", "origin", timeout=45.0)
        if r_fetch.returncode != 0:
            err = (r_fetch.stderr or r_fetch.stdout).strip() or "git fetch 失败"
            print(f"检查更新失败：{err}")
            self.root.after(0, lambda m=err: messagebox.showerror("检查更新失败", m))
            return

        r_branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        branch = r_branch.stdout.strip() if r_branch.returncode == 0 and r_branch.stdout.strip() else "main"
        upstream = f"origin/{branch}"

        r_cnt = _git("rev-list", "--count", f"HEAD..{upstream}")
        if r_cnt.returncode != 0:
            err = (r_cnt.stderr or r_cnt.stdout).strip() or f"未找到远程分支 {upstream}"
            print(f"检查更新失败：{err}")
            self.root.after(0, lambda m=err: messagebox.showerror("检查更新失败", m))
            return

        behind = int((r_cnt.stdout or "0").strip() or "0")
        r_head = _git("log", "-1", "--oneline", "HEAD")
        head_info = r_head.stdout.strip() if r_head.returncode == 0 else ""

        if behind == 0:
            print(f"当前已是最新版本 ({branch}: {head_info})")
            self.root.after(0, lambda: messagebox.showinfo("检查更新", f"当前已是最新版本！\n({branch}: {head_info})"))
            return

        r_log = _git("log", "--oneline", f"HEAD..{upstream}")
        changes = r_log.stdout.strip()
        print(f"发现 {behind} 个新提交：\n{changes}")

        r_pull = _git("pull", "--ff-only", "origin", branch, timeout=60.0)
        stashed = False
        if r_pull.returncode != 0:
            err_pull = (r_pull.stderr or r_pull.stdout).strip()
            if "local changes" in err_pull.lower() or "overwritten by merge" in err_pull.lower():
                print("检测到本地已跟踪文件存在修改，暂存后再拉取更新…")
                r_stash = _git("stash", "push", "-m", "bcjh-auto-update")
                if r_stash.returncode == 0 and "no local changes" not in (r_stash.stdout or "").lower():
                    stashed = True
                r_pull = _git("pull", "--ff-only", "origin", branch, timeout=60.0)

        if r_pull.returncode != 0:
            if stashed:
                _git("stash", "pop")
            err = (r_pull.stderr or r_pull.stdout).strip() or "git pull 失败"
            print(f"拉取更新失败：{err}")
            self.root.after(0, lambda m=err: messagebox.showerror("拉取更新失败", m))
            return

        if stashed:
            r_pop = _git("stash", "pop")
            if r_pop.returncode != 0:
                print(f"警告：已拉取更新，但恢复本地修改时出现冲突：\n{r_pop.stderr or r_pop.stdout}")
                self.root.after(
                    0,
                    lambda: messagebox.showwarning(
                        "更新完成（存在冲突）",
                        f"已拉取 {behind} 个新提交，但恢复本地修改时存在冲突，请检查日志并重启控制台。",
                    ),
                )
                return

        print(f"更新完成！已从 {upstream} 拉取 {behind} 个提交，请重启控制台以使新代码生效。")
        self.root.after(
            0,
            lambda: messagebox.showinfo(
                "更新完成",
                f"已成功从 GitHub 拉取 {behind} 个新提交！\n请关闭并重新打开控制台以生效。",
            ),
        )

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
