"""BCJH Studio · 独立的模板工作台

只依赖 adb 命令行 + Pillow：不读主项目的 config.yaml，不经过 MuMuManager，
自己连设备、自己截图，所有产物都落在本目录下。

目录：
    Studio/
      Studio.exe      打包后的程序（build.ps1 生成）
      studio.py       源码
      config.json     配置（adb 路径 / 设备 / 端口 / 目录）
      shots/          截图
      exports/        导出的模板（含 manifest.json）
      logs/           诊断日志

命令行：
    Studio.exe                     打开界面（自动截一张）
    Studio.exe 图片.png            直接打开一张图
    Studio.exe --selftest          无界面自检
    Studio.exe --diag              命令行诊断（输出 adb 情况）
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

APP_NAME = "BCJH Studio"
VERSION = "2.0"

HANDLE_PX = 7
HIT_TOL = 8
MIN_BOX = 3
FONT = ("Microsoft YaHei UI", 9)
FONT_SM = ("Microsoft YaHei UI", 8)
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------- 路径与配置
def base_dir() -> Path:
    """exe 打包后取 exe 所在目录；源码运行时取本文件目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = base_dir()


def load_config() -> dict:
    path = BASE / "config.json"
    default = {
        "adb": "",
        "serial": "",
        "ports": [16384, 16416, 5555],
        "timeout": 8,
        "out_dir": "shots",
        "export_dir": "exports",
    }
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            default.update({k: v for k, v in data.items() if k in default})
        except Exception:
            pass
    return default


def save_config(cfg: dict) -> None:
    try:
        (BASE / "config.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def find_adb(cfg: dict) -> str | None:
    """按 配置 → 常见安装位置 → PATH 的顺序找 adb.exe。"""
    configured = str(cfg.get("adb") or "").strip()
    if configured and Path(configured).exists():
        return configured

    candidates = [
        r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"C:\Program Files\Netease\MuMuPlayer-12.0\nx_main\adb.exe",
        r"D:\Games\MuMuPlayer-12.0\shell\adb.exe",
        r"C:\Program Files\MuMuPlayer-12.0\shell\adb.exe",
    ]
    for c in candidates:
        if Path(c).exists():
            return c

    found = shutil.which("adb")
    if found:
        return found

    # 有限深度扫描常见安装根目录，避免全盘搜索
    for root in (r"C:\Program Files\Netease", r"C:\Program Files", r"D:\Games"):
        p = Path(root)
        if not p.exists():
            continue
        try:
            for sub in p.iterdir():
                if not sub.is_dir():
                    continue
                for rel in ("shell/adb.exe", "nx_main/adb.exe"):
                    cand = sub / rel
                    if cand.exists():
                        return str(cand)
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- ADB 封装
class AdbError(RuntimeError):
    pass


class Adb:
    def __init__(self, exe: str | None, serial: str = "", ports=None, timeout: float = 8.0):
        self.exe = exe
        self.serial = (serial or "").strip()
        self.ports = [int(p) for p in (ports or [])]
        self.timeout = float(timeout or 8)
        self.log: list[str] = []

    # ---------------------------------------------------------------- 基础
    def _run(self, args: list[str], timeout: float | None = None) -> tuple[int, bytes, bytes]:
        if not self.exe:
            raise AdbError("找不到 adb.exe，请在 config.json 里填 adb 路径")
        cmd = [self.exe, *args]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=timeout or self.timeout,
                creationflags=CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            raise AdbError(f"adb 超时（{timeout or self.timeout:.0f}s）：{' '.join(args)}") from None
        except OSError as e:
            raise AdbError(f"adb 启动失败：{e}") from None
        return proc.returncode, proc.stdout or b"", proc.stderr or b""

    @staticmethod
    def _text(data: bytes) -> str:
        return data.decode("utf-8", "replace").strip()

    # ---------------------------------------------------------------- 服务与设备
    def start_server(self) -> str:
        rc, out, err = self._run(["start-server"], timeout=20)
        text = self._text(out + err)
        self.log.append(f"start-server rc={rc} {text}")
        return text

    def devices(self) -> list[tuple[str, str]]:
        try:
            rc, out, err = self._run(["devices"])
        except AdbError as e:
            self.log.append(f"devices 失败 {e}")
            return []
        rows = []
        for line in self._text(out).splitlines():
            line = line.strip()
            if not line or line.lower().startswith("list of devices"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                rows.append((parts[0], parts[1]))
        return rows

    def state_of(self, serial: str) -> str:
        try:
            rc, out, err = self._run(["-s", serial, "get-state"], timeout=5)
        except AdbError as e:
            return str(e)
        text = self._text(out) or self._text(err)
        if "daemon not running" in text:
            time.sleep(0.6)
            try:
                rc, out, err = self._run(["-s", serial, "get-state"], timeout=5)
                text = self._text(out) or self._text(err)
            except AdbError:
                return "timeout"
        if "10061" in text or "积极拒绝" in text or "actively refused" in text.lower():
            return "daemon-down"
        return text or "unknown"

    def connect(self, serial: str) -> bool:
        try:
            rc, out, err = self._run(["connect", serial], timeout=8)
        except AdbError:
            return False
        text = self._text(out)
        self.log.append(f"connect {serial} -> {text}")
        return "connected" in text.lower() and "cannot" not in text.lower()

    def ensure(self) -> str:
        """确保有一个可用设备，返回它的 serial。"""
        if self.serial and self.state_of(self.serial) == "device":
            return self.serial

        # 服务没起来（10061 / 全无设备）先拉起
        if not self.devices():
            self.start_server()

        if self.serial:
            self.connect(self.serial)
            if self.state_of(self.serial) == "device":
                return self.serial

        live = [s for s, st in self.devices() if st == "device"]
        # 优先真实回环端口，其次 emulator-xxxx
        live.sort(key=lambda s: (not s.startswith("127.0.0.1:"), s))
        if live:
            self.serial = live[0]
            return self.serial

        for port in self.ports:
            serial = f"127.0.0.1:{port}"
            if self.connect(serial) and self.state_of(serial) == "device":
                self.serial = serial
                return serial
        raise AdbError("没有可用设备：模拟器没启动？试试在 MuMu 里开机，或改 config.json 的 ports")

    # ---------------------------------------------------------------- 截图
    @staticmethod
    def _parse_raw(data: bytes) -> Image.Image | None:
        if len(data) < 12:
            return None
        w = int.from_bytes(data[0:4], "little")
        h = int.from_bytes(data[4:8], "little")
        if not (0 < w <= 4096 and 0 < h <= 4096):
            return None
        for off in (16, 12):
            size = off + w * h * 4
            if len(data) >= size:
                try:
                    return Image.frombytes("RGBA", (w, h), data[off:size]).convert("RGB")
                except Exception:
                    continue
        return None

    def capture(self) -> Image.Image:
        serial = self.ensure()
        t0 = time.perf_counter()

        # 1) exec-out 裸数据：不分配 pty，最快
        try:
            rc, out, err = self._run(["-s", serial, "exec-out", "screencap"], timeout=self.timeout)
            if rc == 0:
                img = self._parse_raw(out)
                if img is not None:
                    self.log.append(f"截图 raw {time.perf_counter()-t0:.2f}s {img.width}x{img.height}")
                    return img
        except AdbError as e:
            self.log.append(f"raw 失败: {e}")

        # 2) PNG 兜底
        try:
            rc, out, err = self._run(["-s", serial, "exec-out", "screencap -p"], timeout=self.timeout)
            if rc == 0 and out[:8] == b"\x89PNG\r\n\x1a\n":
                img = Image.open(__import__("io").BytesIO(out)).convert("RGB")
                self.log.append(f"截图 png {time.perf_counter()-t0:.2f}s {img.width}x{img.height}")
                return img
            self.log.append(f"png 失败 rc={rc} {self._text(err)[:120]}")
        except Exception as e:
            self.log.append(f"png 异常: {e}")

        st = self.state_of(serial)
        raise AdbError(f"截图失败（设备 {serial}，state={st}）")


# ---------------------------------------------------------------- 工具函数
def parse_pair(text: str) -> tuple[int, int] | None:
    nums = re.findall(r"-?\d+", text or "")
    if len(nums) < 2:
        return None
    return int(nums[0]), int(nums[1])


class Box:
    __slots__ = ("idx", "x0", "y0", "x1", "y1", "name")

    def __init__(self, idx, x0, y0, x1, y1, name):
        self.idx = idx
        self.x0, self.y0, self.x1, self.y1 = float(x0), float(y0), float(x1), float(y1)
        self.name = name

    @property
    def norm(self):
        return (min(self.x0, self.x1), min(self.y0, self.y1),
                max(self.x0, self.x1), max(self.y0, self.y1))

    @property
    def w(self):
        x0, _, x1, _ = self.norm
        return x1 - x0

    @property
    def h(self):
        _, y0, _, y1 = self.norm
        return y1 - y0


# ---------------------------------------------------------------- 主界面
class Studio:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.out_dir = (BASE / self.cfg["out_dir"]).resolve()
        self.export_dir = (BASE / self.cfg["export_dir"]).resolve()
        for d in (self.out_dir, self.export_dir, BASE / "logs"):
            d.mkdir(parents=True, exist_ok=True)

        self.img: Image.Image | None = None
        self.photo: ImageTk.PhotoImage | None = None
        self.source = ""
        self.zoom = 1.0
        self.zoom_auto = True
        self.boxes: list[Box] = []
        self.sel: Box | None = None
        self.serial = 0
        self.drag: dict | None = None
        self.ghost: tuple | None = None
        self.preview_photo: ImageTk.PhotoImage | None = None
        self._edit_entry: ttk.Entry | None = None
        self._edit_ctx: tuple[str, int] | None = None

        self._pv_k = 1.0
        self._pv_anchor = (0.0, 0.0)
        self._pv_orig0 = (0.0, 0.0)
        self._pv_handles: dict[str, tuple[float, float]] = {}
        self._pv_drag: dict | None = None

        self._capturing = False
        self._capture_started = 0.0
        self._gen = 0
        self._q: queue.Queue = queue.Queue()
        self._dev_lock = threading.Lock()
        self._adb: Adb | None = None

        self._build_ui()
        self._render()
        self.root.report_callback_exception = self._tk_error
        self.root.after(100, self._poll)

    def _tk_error(self, exc_type, exc, tb) -> None:
        """界面回调里的异常：写日志 + 状态栏红字，绝不弹模态框。"""
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        _write_crash("Tk 回调异常:\n" + text)
        try:
            self.status(f"内部错误：{exc}（详见 logs/crash.log）", "#b00020")
        except Exception:
            pass

    # ---------------------------------------------------------------- 界面
    def _build_ui(self) -> None:
        self.root.title(f"{APP_NAME} v{VERSION}")
        self.root.geometry("1280x860")
        self.root.minsize(980, 620)

        left = ttk.Frame(self.root)
        left.pack(side="left", fill="both", expand=True)

        bar = ttk.Frame(left)
        bar.pack(fill="x", padx=8, pady=(8, 4))
        self.shot_button = ttk.Button(bar, text="截图", command=self.take_screenshot)
        self.shot_button.pack(side="left")
        ttk.Button(bar, text="打开图片", command=self.open_image).pack(side="left", padx=4)
        ttk.Button(bar, text="诊断", command=self.diagnose).pack(side="left", padx=(8, 0))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(bar, text="适应窗口", command=self.fit).pack(side="left")
        ttk.Button(bar, text="－", width=3, command=lambda: self.zoom_by(1 / 1.25)).pack(side="left", padx=2)
        ttk.Button(bar, text="＋", width=3, command=lambda: self.zoom_by(1.25)).pack(side="left")
        self.zoom_label = ttk.Label(bar, text="—", font=FONT_SM)
        self.zoom_label.pack(side="left", padx=8)

        wrap = ttk.Frame(left)
        wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.canvas = tk.Canvas(wrap, bg="#1b1b1b", highlightthickness=0)
        hbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview)
        vbar = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=hbar.set, yscrollcommand=vbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Configure>", lambda e: self._on_resize())

        right = ttk.Frame(self.root, width=392)
        right.pack(side="right", fill="y", padx=(0, 8), pady=8)
        right.pack_propagate(False)

        head = ttk.Frame(right)
        head.pack(fill="x")
        ttk.Label(head, text="选区列表", font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        self.count_label = ttk.Label(head, text="0 个", font=FONT_SM, foreground="#666")
        self.count_label.pack(side="right")

        tree_wrap = ttk.Frame(right)
        tree_wrap.pack(fill="both", expand=False, pady=(4, 6))
        cols = ("idx", "name", "size", "pos")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=11, selectmode="browse")
        for col, title, width, anchor in (
            ("idx", "序号", 42, "center"),
            ("name", "名称", 116, "w"),
            ("size", "大小", 66, "center"),
            ("pos", "起始", 92, "center"),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor=anchor, stretch=False)
        tsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        tsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._begin_edit)

        edit = ttk.Frame(right)
        edit.pack(fill="x", pady=(0, 6))
        ttk.Label(edit, text="名称", font=FONT).pack(side="left")
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(edit, textvariable=self.name_var, font=FONT)
        self.name_entry.pack(side="left", fill="x", expand=True, padx=6)
        self.name_entry.bind("<Return>", self.apply_name)
        ttk.Button(edit, text="应用", width=6, command=self.apply_name).pack(side="left")

        ttk.Label(right, text="预览", font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        self.preview = tk.Canvas(right, bg="#141414", height=250, highlightthickness=1,
                                 highlightbackground="#444")
        self.preview.pack(fill="x", pady=(4, 8))
        self.preview.bind("<Configure>", lambda e: self._update_preview())
        self.preview.bind("<ButtonPress-1>", self._on_preview_press)
        self.preview.bind("<B1-Motion>", self._on_preview_motion)
        self.preview.bind("<ButtonRelease-1>", self._on_preview_release)
        self.preview.bind("<Motion>", self._on_preview_hover)

        btns = ttk.Frame(right)
        btns.pack(fill="x")
        ttk.Button(btns, text="删除选中", command=self.delete_sel).pack(side="left")
        ttk.Button(btns, text="清空", command=self.clear_all).pack(side="left", padx=4)
        ttk.Button(btns, text="导出", command=self.export).pack(side="right")

        self.status_label = ttk.Label(
            right, text=f"v{VERSION} · 拖框建选区；双击列表可改名称/大小/起始；拖预览边框也能调范围",
            font=FONT_SM, foreground="#666", wraplength=360,
        )
        self.status_label.pack(fill="x", pady=(8, 0))
        self.root.bind("<Delete>", lambda e: self.delete_sel())

    # ---------------------------------------------------------------- 状态
    def status(self, text: str, color: str = "#666") -> None:
        self.status_label.config(text=text, foreground=color)

    def _on_resize(self) -> None:
        if self.img is not None and self.zoom_auto:
            self.root.after_idle(self.fit)

    # ---------------------------------------------------------------- ADB
    def _adb_client(self) -> Adb:
        with self._dev_lock:
            if self._adb is None:
                exe = find_adb(self.cfg)
                if not exe:
                    raise AdbError("找不到 adb.exe：请把 MuMu 的 shell\\adb.exe 路径填到 config.json 的 adb 字段")
                self._adb = Adb(exe, self.cfg.get("serial", ""), self.cfg.get("ports"),
                                float(self.cfg.get("timeout", 8)))
            return self._adb

    def _capture_screen(self) -> tuple[Image.Image, Path]:
        adb = self._adb_client()
        adb.log.clear()
        img = adb.capture()
        stamp = time.strftime("shot_%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        path = self.out_dir / f"{stamp}.png"
        img.save(path)
        return img, path

    def take_screenshot(self) -> None:
        self._start_capture(dialog=True)

    def auto_capture(self) -> None:
        if self.img is None:
            self._start_capture(dialog=False)

    def _start_capture(self, dialog: bool) -> None:
        self._gen += 1
        gen = self._gen
        self._capturing = True
        self._capture_started = time.time()
        self.shot_button.config(text="截图…")
        self.status("正在截图…")

        def work() -> None:
            try:
                img, path = self._capture_screen()
                self._q.put((gen, "ok", img, path, dialog))
            except Exception as e:
                self._q.put((gen, "err", e, None, dialog))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        try:
            gen, kind, payload, path, dialog = self._q.get_nowait()
        except queue.Empty:
            if self._capturing and time.time() - self._capture_started > 25:
                self._capturing = False
                self._gen += 1
                self.shot_button.config(text="截图")
                self.status("截图超时（25s）：点「诊断」看 adb 状态", "#b00020")
            self.root.after(100, self._poll)
            return

        if gen != self._gen:
            self.root.after(100, self._poll)
            return

        self._capturing = False
        self.shot_button.config(text="截图")
        if kind == "ok":
            took = time.time() - self._capture_started
            self.set_image(payload, str(path))
            self.status(f"已截图 {payload.width}x{payload.height}  {took:.1f}s → {path.relative_to(BASE)}")
        else:
            self._adb = None  # 下次重连
            self.status(f"截图失败：{payload}　—　点「截图」重试，或点「诊断」", "#b00020")
        self.root.after(100, self._poll)

    def diagnose(self) -> None:
        """把 adb 现场写到 logs/adb_diag.txt，并弹窗告诉路径。"""
        lines = [f"{APP_NAME} v{VERSION}  诊断  {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
        exe = find_adb(self.cfg)
        lines.append(f"adb        : {exe or '未找到'}")
        if exe:
            try:
                rc, out, err = Adb(exe)._run(["version"], timeout=10)
                lines.append(f"version    : {(out or err).decode('utf-8', 'replace').strip()}")
            except Exception as e:
                lines.append(f"version    : 失败 {e}")
            adb = Adb(exe, self.cfg.get("serial", ""), self.cfg.get("ports"),
                      float(self.cfg.get("timeout", 8)))
            lines.append(f"配置 serial : {self.cfg.get('serial') or '(自动)'}")
            lines.append(f"端口候选    : {self.cfg.get('ports')}")
            lines.append("")
            lines.append("--- 主动重连 ---")
            try:
                adb.start_server()
                for port in adb.ports:
                    adb.connect(f"127.0.0.1:{port}")
                lines.append(f"devices    : {adb.devices()}")
                serial = adb.ensure()
                lines.append(f"选中设备   : {serial}")
                lines.append(f"状态       : {adb.state_of(serial)}")
                t0 = time.time()
                img = adb.capture()
                lines.append(f"试截图     : {img.width}x{img.height}  {(time.time()-t0)*1000:.0f} ms")
            except Exception as e:
                lines.append(f"失败       : {e}")
            lines.append("")
            lines.append("--- adb 调用日志 ---")
            lines.extend(adb.log[-40:])

        path = BASE / "logs" / "adb_diag.txt"
        path.write_text("\n".join(lines), encoding="utf-8")
        messagebox.showinfo("诊断完成", f"结果已写入：\n{path}\n\n" + "\n".join(lines[:12]),
                            parent=self.root)

    # ---------------------------------------------------------------- 图像
    def set_image(self, img: Image.Image, source: str) -> None:
        if self.boxes and not messagebox.askyesno("换图", "换图会清空当前所有选区，继续？", parent=self.root):
            return
        self.img = img
        self.source = source
        self.boxes = []
        self.sel = None
        self.serial = 0
        self.zoom_auto = True
        self.name_var.set("")
        self._refresh_tree()
        self.fit()

    def open_image(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root, title="打开截图", initialdir=str(self.out_dir),
            filetypes=[("PNG", "*.png"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            img = Image.open(path).convert("RGB")
        except Exception as e:
            self.status(f"打开失败：{e}", "#b00020")
            return
        self.set_image(img, path)
        self.status(f"已打开 {Path(path).name}  {img.width}x{img.height}")

    # ---------------------------------------------------------------- 缩放
    def fit(self) -> None:
        if self.img is None or not self.root.winfo_exists():
            return
        cw = self.canvas.winfo_width() - 2
        ch = self.canvas.winfo_height() - 2
        if cw < 20 or ch < 20:
            self.root.after(60, self.fit)
            return
        self.zoom_auto = True
        self.zoom = min(cw / self.img.width, ch / self.img.height)
        self._apply_zoom()

    def zoom_by(self, factor: float) -> None:
        if self.img is None:
            return
        self.zoom_auto = False
        self.zoom = max(0.2, min(3.0, self.zoom * factor))
        self._apply_zoom()

    def _apply_zoom(self) -> None:
        if self.img is None:
            return
        w = max(1, int(self.img.width * self.zoom))
        h = max(1, int(self.img.height * self.zoom))
        resample = Image.NEAREST if self.zoom >= 1 else Image.LANCZOS
        self.photo = ImageTk.PhotoImage(self.img.resize((w, h), resample))
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        self.ox = float(max(0, (cw - w) // 2)) if self.zoom_auto else 0.0
        self.oy = float(max(0, (ch - h) // 2)) if self.zoom_auto else 0.0
        if self.zoom_auto:
            self.canvas.configure(scrollregion=(0, 0, cw, ch))
        else:
            self.canvas.configure(scrollregion=(0, 0, w, h))
        self.zoom_label.config(text=f"{self.zoom * 100:.0f}%")
        self._render()

    # ---------------------------------------------------------------- 坐标
    def _ev(self, event) -> tuple[float, float]:
        return ((self.canvas.canvasx(event.x) - self.ox) / self.zoom,
                (self.canvas.canvasy(event.y) - self.oy) / self.zoom)

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(0.0, x), self.img.width), min(max(0.0, y), self.img.height))

    def _clamp_box(self, x0, y0, x1, y1):
        w, h = self.img.width, self.img.height
        return (min(max(0.0, float(x0)), w), min(max(0.0, float(y0)), h),
                min(max(0.0, float(x1)), w), min(max(0.0, float(y1)), h))

    def _handles(self, box: Box):
        x0, y0, x1, y1 = box.norm
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return {"nw": (x0, y0), "n": (cx, y0), "ne": (x1, y0),
                "w": (x0, cy), "e": (x1, cy),
                "sw": (x0, y1), "s": (cx, y1), "se": (x1, y1)}

    def _hit_handle(self, ix, iy):
        if not self.sel:
            return None
        tol = HIT_TOL / self.zoom
        for name, (hx, hy) in self._handles(self.sel).items():
            if abs(ix - hx) <= tol and abs(iy - hy) <= tol:
                return name
        return None

    def _hit_box(self, ix, iy):
        for box in reversed(self.boxes):
            x0, y0, x1, y1 = box.norm
            if x0 <= ix <= x1 and y0 <= iy <= y1:
                return box
        return None

    # ---------------------------------------------------------------- 绘制
    def _render(self) -> None:
        c = self.canvas
        c.delete("all")
        if self.photo is not None:
            c.create_image(self.ox, self.oy, anchor="nw", image=self.photo)
        else:
            c.create_text(24, 24, anchor="nw", fill="#888", font=FONT,
                          text="点「截图」抓取模拟器画面，或「打开图片」")
            return

        ox, oy = self.ox, self.oy
        for box in self.boxes:
            x0, y0, x1, y1 = box.norm
            dx0, dy0 = ox + x0 * self.zoom, oy + y0 * self.zoom
            dx1, dy1 = ox + x1 * self.zoom, oy + y1 * self.zoom
            sel = box is self.sel
            c.create_rectangle(dx0, dy0, dx1, dy1,
                               outline="#ffd400" if sel else "#ff4d4d", width=2 if sel else 1)
            c.create_text(dx0 + 2, max(8, dy0 - 8), anchor="w", text=f"{box.idx} {box.name}",
                          fill="#ffd400" if sel else "#ff9a9a", font=FONT_SM)
        if self.sel is not None:
            r = HANDLE_PX / 2
            for hx, hy in self._handles(self.sel).values():
                px, py = ox + hx * self.zoom, oy + hy * self.zoom
                c.create_rectangle(px - r, py - r, px + r, py + r, fill="#ffd400", outline="#000")
        if self.ghost is not None:
            gx0, gy0, gx1, gy1 = self.ghost
            c.create_rectangle(ox + gx0 * self.zoom, oy + gy0 * self.zoom,
                               ox + gx1 * self.zoom, oy + gy1 * self.zoom,
                               outline="#4dd2ff", width=2, dash=(4, 2))

    # ---------------------------------------------------------------- 鼠标
    def on_press(self, event) -> None:
        if self.img is None:
            return
        ix, iy = self._clamp(*self._ev(event))
        self.drag = None
        handle = self._hit_handle(ix, iy)
        if handle:
            self.drag = {"mode": "resize", "h": handle, "box": self.sel, "orig": self.sel.norm}
            return
        box = self._hit_box(ix, iy)
        if box is not None:
            self.select(box)
            x0, y0, _, _ = box.norm
            self.drag = {"mode": "move", "box": box, "dx": ix - x0, "dy": iy - y0,
                         "w": box.w, "h": box.h}
            return
        self.sel = None
        for iid in self.tree.selection():
            self.tree.selection_remove(iid)
        self._update_preview()
        self.drag = {"mode": "new", "x0": ix, "y0": iy}
        self.ghost = (ix, iy, ix, iy)
        self._render()

    def on_motion(self, event) -> None:
        if self.img is None or self.drag is None:
            return
        ix, iy = self._clamp(*self._ev(event))
        mode = self.drag["mode"]
        if mode == "new":
            self.ghost = (self.drag["x0"], self.drag["y0"], ix, iy)
        elif mode == "move":
            box = self.drag["box"]
            w, h = self.drag["w"], self.drag["h"]
            nx = min(max(0.0, ix - self.drag["dx"]), self.img.width - w)
            ny = min(max(0.0, iy - self.drag["dy"]), self.img.height - h)
            box.x0, box.y0, box.x1, box.y1 = nx, ny, nx + w, ny + h
        else:
            box = self.drag["box"]
            ox0, oy0, ox1, oy1 = self.drag["orig"]
            x0, y0, x1, y1 = ox0, oy0, ox1, oy1
            hh = self.drag["h"]
            if "n" in hh:
                y0 = iy
            if "s" in hh:
                y1 = iy
            if "w" in hh:
                x0 = ix
            if "e" in hh:
                x1 = ix
            box.x0, box.y0, box.x1, box.y1 = x0, y0, x1, y1
        self._render()

    def on_release(self, event) -> None:
        if self.img is None or self.drag is None:
            return
        mode = self.drag["mode"]
        if mode == "new":
            gx0, gy0, gx1, gy1 = self.ghost or (0, 0, 0, 0)
            self.serial += 1
            box = Box(self.serial, gx0, gy0, gx1, gy1, f"bcjh{self.serial}")
            self.ghost = None
            if box.w < MIN_BOX or box.h < MIN_BOX:
                self.serial -= 1
                self.drag = None
                self.status("框太小，已忽略")
                self._render()
                return
            self.boxes.append(box)
            self._refresh_tree()
            self.select(box)
        elif mode in ("move", "resize"):
            box = self.drag["box"]
            x0, y0, x1, y1 = box.norm
            if x1 - x0 < MIN_BOX or y1 - y0 < MIN_BOX:
                x0, y0, x1, y1 = self.drag["orig"]
            box.x0, box.y0, box.x1, box.y1 = x0, y0, x1, y1
            self._refresh_tree()
            self._update_preview()
        self.drag = None
        self._render()

    # ---------------------------------------------------------------- 选择与编辑
    def select(self, box: Box) -> None:
        self.sel = box
        self.name_var.set(box.name)
        if str(box.idx) in self.tree.get_children():
            self.tree.selection_set(str(box.idx))
            self.tree.see(str(box.idx))
        self._render()
        self._update_preview()

    def _on_tree_select(self, _event=None) -> None:
        ids = self.tree.selection()
        if not ids:
            return
        for box in self.boxes:
            if str(box.idx) == ids[0] and box is not self.sel:
                self.sel = box
                self.name_var.set(box.name)
                self._render()
                self._update_preview()
                break

    def apply_name(self, _event=None) -> None:
        if self.sel is None:
            self.status("先选中一个框再改名")
            return
        name = self.name_var.get().strip()
        if not name:
            return
        self.sel.name = name
        self._refresh_tree()
        self._render()
        self._update_preview()
        self.status(f"已改名: {name}")

    def _begin_edit(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not col or not iid:
            return
        idx = int(col[1:]) - 1
        if idx == 0:
            self.status("序号不能改；双击名称 / 大小 / 起始可编辑")
            return
        bbox = self.tree.bbox(iid, col)
        if not bbox:
            return
        x, y, w, h = bbox
        self._close_edit()
        ent = ttk.Entry(self.tree, font=FONT)
        ent.insert(0, str(self.tree.set(iid, self.tree["columns"][idx])))
        ent.select_range(0, "end")
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        ent.bind("<Return>", lambda e: self._commit_edit())
        ent.bind("<FocusOut>", lambda e: self._commit_edit())
        ent.bind("<Escape>", lambda e: self._close_edit())
        self._edit_entry = ent
        self._edit_ctx = (iid, idx)

    def _close_edit(self) -> None:
        if self._edit_entry is not None:
            self._edit_entry.destroy()
        self._edit_entry = None
        self._edit_ctx = None

    def _commit_edit(self) -> None:
        ent, ctx = self._edit_entry, self._edit_ctx
        if ent is None or ctx is None:
            return
        text = ent.get().strip()
        iid, idx = ctx
        self._close_edit()
        box = next((b for b in self.boxes if str(b.idx) == iid), None)
        if box is None:
            return
        if self._apply_cell_edit(box, idx, text):
            self._refresh_tree()
            self.select(box)
            self.status(f"{box.name} → {int(box.w)}x{int(box.h)} @ "
                        f"({int(box.norm[0])}, {int(box.norm[1])})")

    def _apply_cell_edit(self, box: Box, idx: int, text: str, quiet: bool = False) -> bool:
        x0, y0, x1, y1 = box.norm
        W, H = self.img.width, self.img.height
        if idx == 1:
            if not text:
                return False
            box.name = text
            return True
        pair = parse_pair(text)
        if pair is None:
            if not quiet:
                self.status("大小写 50x110，起始写 (199, 279)")
            return False
        if idx == 2:
            w = max(MIN_BOX, min(int(pair[0]), W))
            h = max(MIN_BOX, min(int(pair[1]), H))
            box.x0, box.y0 = x0, y0
            box.x1, box.y1 = min(W, x0 + w), min(H, y0 + h)
            return True
        nw, nh = x1 - x0, y1 - y0
        nx = max(0, min(int(pair[0]), W - nw))
        ny = max(0, min(int(pair[1]), H - nh))
        box.x0, box.y0 = nx, ny
        box.x1, box.y1 = nx + nw, ny + nh
        return True

    def delete_sel(self) -> None:
        if self.sel is None:
            return
        self.boxes.remove(self.sel)
        self.sel = None
        self._refresh_tree()
        self._update_preview()
        self._render()

    def clear_all(self) -> None:
        if not self.boxes:
            return
        if not messagebox.askyesno("清空", f"删除全部 {len(self.boxes)} 个选区？", parent=self.root):
            return
        self.boxes = []
        self.sel = None
        self._refresh_tree()
        self._update_preview()
        self._render()

    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for box in self.boxes:
            x0, y0, x1, y1 = box.norm
            self.tree.insert("", "end", iid=str(box.idx), values=(
                box.idx, box.name, f"{int(x1 - x0)}x{int(y1 - y0)}", f"({int(x0)}, {int(y0)})"))
        self.count_label.config(text=f"{len(self.boxes)} 个")
        if self.sel is not None and str(self.sel.idx) in self.tree.get_children():
            self.tree.selection_set(str(self.sel.idx))

    # ---------------------------------------------------------------- 预览
    @staticmethod
    def _rect_handles(rect):
        x, y, w, h = rect
        cx, cy = x + w / 2, y + h / 2
        return {"nw": (x, y), "n": (cx, y), "ne": (x + w, y),
                "w": (x, cy), "e": (x + w, cy),
                "sw": (x, y + h), "s": (cx, y + h), "se": (x + w, y + h)}

    def _render_preview(self, up: Image.Image, rect, label: str) -> None:
        x, y, w, h = rect
        self.preview.delete("all")
        self.preview_photo = ImageTk.PhotoImage(up)
        self.preview.create_image(x, y, anchor="nw", image=self.preview_photo)
        self.preview.create_rectangle(x, y, x + w, y + h, outline="#ffd400", width=1)
        self._pv_handles = self._rect_handles(rect)
        r = 3
        for hx, hy in self._pv_handles.values():
            self.preview.create_rectangle(hx - r, hy - r, hx + r, hy + r, fill="#ffd400", outline="#000")
        self.preview.create_text(6, 6, anchor="nw", text=label, fill="#8ab4d8", font=FONT_SM)

    def _update_preview(self) -> None:
        if self.img is None or self.sel is None:
            self.preview.delete("all")
            self.preview_photo = None
            self._pv_handles = {}
            return
        x0, y0, x1, y1 = self.sel.norm
        crop = self.img.crop((int(x0), int(y0), max(int(x0) + 1, int(x1)), max(int(y0) + 1, int(y1))))
        w, h = crop.size
        self.preview.update_idletasks()
        cw = max(80, self.preview.winfo_width())
        ch = max(60, self.preview.winfo_height())
        pad = 14
        k = min((cw - 2 * pad) / w, (ch - 2 * pad) / h)
        k = max(0.2, min(6.0, k))
        dw, dh = max(4, int(w * k)), max(4, int(h * k))
        ox, oy = (cw - dw) / 2, (ch - dh) / 2
        self._pv_k = k
        self._pv_anchor = (ox, oy)
        self._pv_orig0 = (x0, y0)
        resample = Image.NEAREST if k >= 1 else Image.LANCZOS
        self._render_preview(crop.resize((dw, dh), resample), (ox, oy, dw, dh),
                             f"{int(x1 - x0)}x{int(y1 - y0)} @ ({int(x0)},{int(y0)})")

    def _draw_preview_drag(self) -> None:
        if self.img is None or self.sel is None:
            return
        k = self._pv_k
        ax, ay = self._pv_anchor
        gx, gy = self._pv_orig0
        x0, y0, x1, y1 = self.sel.norm
        sx0, sy0 = ax + (x0 - gx) * k, ay + (y0 - gy) * k
        dw, dh = max(2, int((x1 - x0) * k)), max(2, int((y1 - y0) * k))
        crop = self.img.crop((int(x0), int(y0), max(int(x0) + 1, int(x1)), max(int(y0) + 1, int(y1))))
        resample = Image.NEAREST if k >= 1 else Image.LANCZOS
        self._render_preview(crop.resize((dw, dh), resample), (sx0, sy0, dw, dh),
                             f"{int(x1 - x0)}x{int(y1 - y0)} @ ({int(x0)},{int(y0)})")

    def _pv_hit(self, x, y):
        for name, (hx, hy) in self._pv_handles.items():
            if abs(x - hx) <= 7 and abs(y - hy) <= 7:
                return name
        return None

    def _on_preview_hover(self, event) -> None:
        if self._pv_drag is not None:
            return
        cursor = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
                  "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
                  "nw": "size_nw_se", "se": "size_nw_se",
                  "ne": "size_ne_sw", "sw": "size_ne_sw"}.get(self._pv_hit(event.x, event.y), "")
        self.preview.config(cursor=cursor)

    def _on_preview_press(self, event) -> None:
        if self.img is None or self.sel is None:
            return
        h = self._pv_hit(event.x, event.y)
        if h is None:
            return
        self._pv_drag = {"h": h, "orig": self.sel.norm, "press": (event.x, event.y)}

    def _on_preview_motion(self, event) -> None:
        if self._pv_drag is None or self.sel is None:
            return
        dx = (event.x - self._pv_drag["press"][0]) / self._pv_k
        dy = (event.y - self._pv_drag["press"][1]) / self._pv_k
        x0, y0, x1, y1 = self._pv_drag["orig"]
        h = self._pv_drag["h"]
        if "n" in h:
            y0 += dy
        if "s" in h:
            y1 += dy
        if "w" in h:
            x0 += dx
        if "e" in h:
            x1 += dx
        x0, y0, x1, y1 = self._clamp_box(x0, y0, x1, y1)
        self.sel.x0, self.sel.y0, self.sel.x1, self.sel.y1 = x0, y0, x1, y1
        self._render()
        self._draw_preview_drag()

    def _on_preview_release(self, event) -> None:
        if self._pv_drag is None:
            return
        orig = self._pv_drag["orig"]
        self._pv_drag = None
        box = self.sel
        if box is not None and (box.w < MIN_BOX or box.h < MIN_BOX):
            box.x0, box.y0, box.x1, box.y1 = orig
        self._refresh_tree()
        self._update_preview()
        self._render()

    # ---------------------------------------------------------------- 导出
    def _save(self, out: Path) -> list[dict]:
        out.mkdir(parents=True, exist_ok=True)
        rows = []
        for box in self.boxes:
            x0, y0, x1, y1 = (int(round(v)) for v in box.norm)
            safe = re.sub(r'[\\/:*?"<>|\s]+', "_", box.name).strip("_") or f"bcjh{box.idx}"
            fname = f"{box.idx:02d}_{safe}.png"
            self.img.crop((x0, y0, x1, y1)).save(out / fname)
            rows.append({"index": box.idx, "name": box.name, "file": fname,
                         "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0})
        return rows

    def _manifest(self, rows: list[dict], stamp: str) -> dict:
        return {"created": stamp, "source": self.source,
                "screen": [self.img.width, self.img.height],
                "count": len(rows), "boxes": rows}

    def export(self) -> None:
        if self.img is None or not self.boxes:
            messagebox.showinfo("导出", "还没有框选任何区域", parent=self.root)
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out = self.export_dir / stamp
        rows = self._save(out)
        (out / "manifest.json").write_text(
            json.dumps(self._manifest(rows, stamp), ensure_ascii=False, indent=2), encoding="utf-8")

        lines = [f"# 模板导出 {stamp}", f"源截图: {self.source}  {self.img.width}x{self.img.height}",
                 f"数量: {len(rows)}", "", "序号\t名称\t大小\t起始\t文件"]
        for r in rows:
            lines.append(f"{r['index']}\t{r['name']}\t{r['w']}x{r['h']}\t({r['x']}, {r['y']})\t{r['file']}")
        (out / "清单.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

        self.status(f"已导出 {len(rows)} 个模板 → {out.relative_to(BASE)}")
        self.root.clipboard_clear()
        self.root.clipboard_append(str(out))
        if messagebox.askyesno("导出完成",
                               f"已导出 {len(rows)} 个模板到：\n{out}\n\n路径已复制到剪贴板，现在打开文件夹？",
                               parent=self.root):
            try:
                os.startfile(out)
            except Exception:
                pass

    # ---------------------------------------------------------------- 自检
    def selftest(self, image_path: Path | None, out_dir: Path) -> int:
        import types

        if image_path and Path(image_path).exists():
            self.set_image(Image.open(image_path).convert("RGB"), str(image_path))
        else:
            synth = Image.new("RGB", (720, 1280), (40, 40, 46))
            for i in range(0, 720, 40):
                synth.paste((200, 180, 40), (i, 300, i + 20, 420))
            self.set_image(synth, "synthetic")
        self.root.update()
        self.zoom_auto = False
        self.zoom = 0.5
        self._apply_zoom()
        self.root.update()

        def ev(x, y):
            return types.SimpleNamespace(x=int(x), y=int(y))

        for (sx, sy, ex, ey) in ((100, 300, 160, 420), (200, 300, 260, 420)):
            self.on_press(ev(sx * self.zoom, sy * self.zoom))
            self.on_motion(ev((sx + ex) / 2 * self.zoom, (sy + ey) / 2 * self.zoom))
            self.on_motion(ev(ex * self.zoom, ey * self.zoom))
            self.on_release(ev(ex * self.zoom, ey * self.zoom))
        assert len(self.boxes) == 2, f"应建 2 个框，实际 {len(self.boxes)}"

        b1 = self.boxes[0]
        assert self._apply_cell_edit(b1, 1, "selftest_1")
        assert self._apply_cell_edit(b1, 2, "60x120")
        assert (int(b1.w), int(b1.h)) == (60, 120), b1.norm
        assert self._apply_cell_edit(b1, 3, "(300, 400)")
        assert tuple(int(v) for v in b1.norm) == (300, 400, 360, 520), b1.norm

        self._refresh_tree()
        self.select(b1)
        self._update_preview()
        assert self._pv_handles, "预览没有手柄"
        hx, hy = self._pv_handles["se"]
        self._on_preview_press(ev(hx, hy))
        self._on_preview_motion(ev(hx + 12, hy + 12))
        self._on_preview_release(ev(hx + 12, hy + 12))
        assert b1.w > 60, b1.norm

        rows = self._save(out_dir)
        (out_dir / "manifest.json").write_text(
            json.dumps(self._manifest(rows, "selftest"), ensure_ascii=False, indent=2), encoding="utf-8")
        files = sorted(p.name for p in out_dir.iterdir())
        print("列表:", [self.tree.item(i, "values") for i in self.tree.get_children()])
        print("导出:", files)
        assert len(list(out_dir.glob("*.png"))) == 2
        print(f"框1 {tuple(int(v) for v in b1.norm)}")
        return 0


# ---------------------------------------------------------------- 入口
def _write_crash(text: str) -> Path | None:
    try:
        d = BASE / "logs"
        d.mkdir(parents=True, exist_ok=True)
        path = d / "crash.log"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n{text}\n")
        return path
    except Exception:
        return None


def run_diag() -> int:
    cfg = load_config()
    exe = find_adb(cfg)
    lines = [f"{APP_NAME} v{VERSION} 命令行诊断 {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"adb: {exe}"]
    code = 0
    if not exe:
        lines.append("未找到 adb.exe，请在 config.json 里填路径")
        code = 2
    else:
        adb = Adb(exe, cfg.get("serial", ""), cfg.get("ports"), float(cfg.get("timeout", 8)))
        try:
            lines.append(f"devices(前): {adb.devices()}")
            adb.start_server()
            for port in adb.ports:
                adb.connect(f"127.0.0.1:{port}")
            lines.append(f"devices(后): {adb.devices()}")
            serial = adb.ensure()
            lines.append(f"serial: {serial}  state: {adb.state_of(serial)}")
            t0 = time.time()
            img = adb.capture()
            lines.append(f"截图: {img.width}x{img.height}  {(time.time()-t0)*1000:.0f} ms")
        except Exception as e:
            lines.append(f"失败: {e}")
            code = 1
        lines.append("--- 日志 ---")
        lines.extend(adb.log[-20:])

    text = "\n".join(lines)
    print(text)
    try:
        d = BASE / "logs"
        d.mkdir(parents=True, exist_ok=True)
        (d / "adb_diag.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass
    return code


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=f"{APP_NAME} v{VERSION}")
    ap.add_argument("image", nargs="?")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--diag", action="store_true")
    ns = ap.parse_args(args)

    if ns.diag:
        return run_diag()
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    if ns.selftest:
        win = tk.Tk()
        win.geometry("1280x860+3000+3000")
        st = Studio(win)
        win.update()
        out = BASE / "logs" / "selftest_export"
        shutil.rmtree(out, ignore_errors=True)
        try:
            rc = st.selftest(Path(ns.image) if ns.image else None, out)
        finally:
            win.destroy()
        print("SELFTEST", "OK" if rc == 0 else "FAIL")
        return rc

    win = tk.Tk()
    st = Studio(win)
    if ns.image and Path(ns.image).exists():
        st.set_image(Image.open(ns.image).convert("RGB"), ns.image)
    else:
        win.after(200, st.auto_capture)
    win.mainloop()
    return 0


if __name__ == "__main__":
    def _hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        path = _write_crash(text)
        try:
            ctypes.windll.user32.MessageBoxW(
                None,
                text[-1200:] + (f"\n\n已写入 {path}" if path else ""),
                "BCJH Studio 出错", 0x10,
            )
        except Exception:
            pass

    sys.excepthook = _hook
    try:
        code = main()
    except SystemExit:
        raise
    except BaseException:
        _hook(*sys.exc_info())
        code = 1
    sys.exit(code)
