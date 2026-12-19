"""BCJH 模板工作台：截图 → 拖框 → 命名 → 导出。

用法：
    BCJH.exe --label                打开工作台（自动尝试截图）
    BCJH.exe --label 路径.png       直接打开一张图
    .venv\\Scripts\\python.exe tools\\studio.py --selftest   无界面自检

操作：
    截图/打开图片   左上工具条
    拖框            在画布上按住左键拖动
    选中/移动       单击框体；按住框体拖动可移动
    调整大小        选中后拖四角/四边的小方块
    改名            右侧"名称"输入框，回车生效
    删除            Delete 键，或工具栏按钮
    导出            右下"导出"按钮，写到 exports/<时间戳>/

导出内容：<序号>_<名称>.png + manifest.json + 清单.txt
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HANDLE_PX = 7      # 手柄的显示边长
HIT_TOL = 8        # 命中手柄的容差（显示像素）
MIN_BOX = 3        # 最小框边长（截图像素）
FONT = ("Microsoft YaHei UI", 9)
FONT_SM = ("Microsoft YaHei UI", 8)
VERSION = "1.3"


def _parse_pair(text: str) -> tuple[int, int] | None:
    """从 "50x110" / "(199, 279)" / "199 279" 里取两个整数。"""
    nums = re.findall(r"-?\d+", text or "")
    if len(nums) < 2:
        return None
    return int(nums[0]), int(nums[1])


@dataclass
class Box:
    idx: int
    x0: float
    y0: float
    x1: float
    y1: float
    name: str

    @property
    def norm(self) -> tuple[float, float, float, float]:
        return (min(self.x0, self.x1), min(self.y0, self.y1),
                max(self.x0, self.x1), max(self.y0, self.y1))

    @property
    def w(self) -> float:
        x0, _, x1, _ = self.norm
        return x1 - x0

    @property
    def h(self) -> float:
        _, y0, _, y1 = self.norm
        return y1 - y0


class Studio:
    def __init__(self, root: tk.Tk, root_dir: Path, templates_dir: Path):
        self.root = root
        self.root_dir = Path(root_dir)
        self.templates_dir = Path(templates_dir)

        self.img: Image.Image | None = None
        self.photo: ImageTk.PhotoImage | None = None
        self.source = ""
        self.zoom = 1.0
        self.zoom_auto = True
        self.ox = 0.0
        self.oy = 0.0
        self.boxes: list[Box] = []
        self.sel: Box | None = None
        self.serial = 0
        self.drag: dict | None = None
        self.ghost: tuple | None = None
        self.preview_photo: ImageTk.PhotoImage | None = None
        self._capturing = False
        self._capture_started = 0.0
        self._gen = 0
        self._shot_q: queue.Queue = queue.Queue()
        self._dev = None          # 复用的 ADB 连接
        self._dev_lock = threading.Lock()
        self._cfg = None
        # 预览拖拽用
        self._pv_k = 1.0
        self._pv_anchor = (0.0, 0.0)
        self._pv_orig0 = (0.0, 0.0)
        self._pv_handles: dict[str, tuple[float, float]] = {}
        self._pv_drag: dict | None = None
        # 列表内联编辑
        self._edit_entry: ttk.Entry | None = None
        self._edit_ctx: tuple[str, int] | None = None

        self._build_ui()
        self._render()
        self.root.after(100, self._poll_capture)

    # ------------------------------------------------------------------ 界面
    def _build_ui(self) -> None:
        self.root.title("BCJH 模板工作台")
        self.root.geometry("1280x860")
        self.root.minsize(980, 620)

        left = ttk.Frame(self.root)
        left.pack(side="left", fill="both", expand=True)

        bar = ttk.Frame(left)
        bar.pack(fill="x", padx=8, pady=(8, 4))
        self.shot_button = ttk.Button(bar, text="截图", command=self.take_screenshot)
        self.shot_button.pack(side="left")
        ttk.Button(bar, text="打开图片", command=self.open_image).pack(side="left", padx=4)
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
        self.canvas.bind("<Configure>", lambda e: self._on_canvas_resize())

        # ---------------- 右侧面板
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
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings",
                                 height=11, selectmode="browse")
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

        self.status_label = ttk.Label(right, text=f"v{VERSION} · 拖框建选区；双击列表可改名称/大小/起始；拖预览边框也能调范围",
                                      font=FONT_SM, foreground="#666", wraplength=360)
        self.status_label.pack(fill="x", pady=(8, 0))
        self.root.bind("<Delete>", lambda e: self.delete_sel())

    # ------------------------------------------------------------------ 状态
    def status(self, text: str) -> None:
        self.status_label.config(text=text)

    def _on_canvas_resize(self) -> None:
        if self.img is not None and self.zoom_auto:
            self.root.after_idle(self.fit)

    # ------------------------------------------------------------------ 图像
    def set_image(self, img: Image.Image, source: str) -> None:
        if self.boxes and not messagebox.askyesno(
            "换图", "换图会清空当前所有选区，继续？", parent=self.root
        ):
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
        self.status(f"{img.width}x{img.height}  {Path(source).name}")

    def _device(self):
        """复用 ADB 连接：每次点截图都重新连接太慢（首次还要 adb start-server）。"""
        from bcjh import config as config_mod
        from bcjh.device.adb import Device
        from bcjh.device.mumu import MuMu

        with self._dev_lock:
            if self._dev is not None:
                return self._dev
            if self._cfg is None:
                self._cfg = config_mod.load(self.root_dir / "config.yaml")
            cfg = self._cfg
            mumu = MuMu(cfg.manager, cfg.adb, cfg.emulator.instance.name, cfg.emulator.instance.index, adb_port=cfg.adb_port or None)
            serial = mumu.serial
            if not serial:
                raise RuntimeError("模拟器未启动或拿不到 ADB 端口（先 BCJH.exe --start）")
            self._dev = Device(serial, cfg.adb).connect(retries=2)
            return self._dev

    def _reset_device(self) -> None:
        with self._dev_lock:
            try:
                if self._dev is not None:
                    self._dev.close()
            except Exception:
                pass
            self._dev = None

    def _capture_emulator(self) -> tuple:
        """连模拟器抓一帧并存盘（纯后台操作，不碰 Tk）。

        总预算 18 秒：传输坏掉时宁可快速报错，也不要让用户盯着「正在截图…」。
        """
        import cv2

        deadline = time.time() + 18
        bgr = None
        last: Exception | None = None
        for attempt in range(2):
            try:
                bgr = self._device().screencap()
                break
            except Exception as e:
                last = e
                self._reset_device()
                if time.time() > deadline or attempt == 1:
                    break
                time.sleep(0.3)
        if bgr is None:
            raise last or RuntimeError("截图失败")

        shot_dir = self.root_dir / "logs" / "shots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        # 带毫秒，连续点两次也不会覆盖同一文件
        stamp = time.strftime("studio_%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        path = shot_dir / f"{stamp}.png"
        cv2.imwrite(str(path), bgr)
        return bgr, path

    def _start_capture(self, dialog: bool) -> None:
        """截图放后台线程；结果进队列，由主线程轮询取。

        点击永远有反应：如果上一次还在跑，直接开新的并作废旧结果（代号 gen 控制），
        不会再出现「点了没动静」。
        """
        self._gen += 1
        gen = self._gen
        self._capturing = True
        self._capture_started = time.time()
        self.shot_button.config(text="截图…")
        self.status("正在截图…")

        def work() -> None:
            try:
                bgr, path = self._capture_emulator()
                self._shot_q.put((gen, "ok", bgr, path, dialog))
            except Exception as e:
                self._shot_q.put((gen, "err", e, None, dialog))

        threading.Thread(target=work, daemon=True).start()

    def _poll_capture(self) -> None:
        """主线程轮询截图结果；顺带兜底超时，保证按钮不会永久不可用。"""
        try:
            item = self._shot_q.get_nowait()
        except queue.Empty:
            if self._capturing and time.time() - self._capture_started > 30:
                self._capturing = False
                self.shot_button.config(text="截图")
                self._gen += 1  # 作废还在跑的旧线程结果
                self.status("截图超时（30s）：ADB 可能卡住了，可再点一次「截图」")
            self.root.after(100, self._poll_capture)
            return

        gen, kind, payload, path, dialog = item
        if gen != self._gen:
            # 已有更新的一次截图在进行，旧结果直接丢
            self.root.after(100, self._poll_capture)
            return

        self._capturing = False
        self.shot_button.config(text="截图")
        if kind == "ok":
            self._capture_done(payload, path)
        else:
            self._capture_failed(payload, dialog)
        self.root.after(100, self._poll_capture)

    def _capture_done(self, bgr, path) -> None:
        import cv2

        took = time.time() - self._capture_started
        self.status_label.config(foreground="#666")
        self.set_image(Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)), str(path))
        self.status(f"已截图 {bgr.shape[1]}x{bgr.shape[0]}  {took:.1f}s → logs/shots/{Path(path).name}")

    def _capture_failed(self, err: Exception, dialog: bool) -> None:
        """失败只写在状态栏，不弹模态框。

        模态 messagebox 会把主窗口整体置灰（grab），一旦它被主窗口挡住，
        用户看到的就是「按钮全部不可用」，极难排查。
        """
        self._reset_device()
        self.status_label.config(foreground="#b00020")
        self.status(f"截图失败：{err}　—　点「截图」重试，或运行 BCJH.exe --adb-fix")

    def take_screenshot(self) -> None:
        self._start_capture(dialog=True)

    def auto_capture(self) -> None:
        """打开工作台时自动截一张，省一次点击；模拟器没开就只提示、不弹窗。"""
        if self.img is not None:
            return
        self._start_capture(dialog=False)

    def open_image(self) -> None:
        init = self.root_dir / "logs" / "shots"
        path = filedialog.askopenfilename(
            parent=self.root,
            title="打开截图",
            initialdir=str(init if init.exists() else self.root_dir),
            filetypes=[("PNG", "*.png"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            img = Image.open(path).convert("RGB")
        except Exception as e:
            messagebox.showerror("打开失败", str(e), parent=self.root)
            return
        self.set_image(img, path)

    # ------------------------------------------------------------------ 缩放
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

        # 适应窗口时把图居中，避免右侧留一条黑边；手动缩放时从左上角开始
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        self.ox = float(max(0, (cw - w) // 2)) if self.zoom_auto else 0.0
        self.oy = float(max(0, (ch - h) // 2)) if self.zoom_auto else 0.0
        if self.zoom_auto:
            # 整图都看得见，不需要滚动
            self.canvas.configure(scrollregion=(0, 0, cw, ch))
        else:
            self.canvas.configure(scrollregion=(0, 0, w, h))
        self.zoom_label.config(text=f"{self.zoom * 100:.0f}%")
        self._render()

    # ------------------------------------------------------------------ 坐标
    def _ev(self, event) -> tuple[float, float]:
        """事件坐标 → 截图像素坐标。"""
        cx = self.canvas.canvasx(event.x) - self.ox
        cy = self.canvas.canvasy(event.y) - self.oy
        return cx / self.zoom, cy / self.zoom

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(0.0, x), self.img.width), min(max(0.0, y), self.img.height))

    def _clamp_box(self, x0: float, y0: float, x1: float, y1: float):
        w, h = self.img.width, self.img.height
        return (min(max(0.0, float(x0)), w), min(max(0.0, float(y0)), h),
                min(max(0.0, float(x1)), w), min(max(0.0, float(y1)), h))

    def _handles(self, box: Box) -> dict[str, tuple[float, float]]:
        x0, y0, x1, y1 = box.norm
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return {
            "nw": (x0, y0), "n": (cx, y0), "ne": (x1, y0),
            "w": (x0, cy), "e": (x1, cy),
            "sw": (x0, y1), "s": (cx, y1), "se": (x1, y1),
        }

    def _hit_handle(self, ix: float, iy: float) -> str | None:
        if not self.sel:
            return None
        tol = HIT_TOL / self.zoom
        for name, (hx, hy) in self._handles(self.sel).items():
            if abs(ix - hx) <= tol and abs(iy - hy) <= tol:
                return name
        return None

    def _hit_box(self, ix: float, iy: float) -> Box | None:
        for box in reversed(self.boxes):  # 后建的在上层
            x0, y0, x1, y1 = box.norm
            if x0 <= ix <= x1 and y0 <= iy <= y1:
                return box
        return None

    # ------------------------------------------------------------------ 绘制
    def _render(self) -> None:
        c = self.canvas
        c.delete("all")
        if self.photo is not None:
            c.create_image(self.ox, self.oy, anchor="nw", image=self.photo)
        else:
            c.create_text(24, 24, anchor="nw", fill="#888", font=FONT,
                          text="点左上「截图」抓取模拟器画面，或「打开图片」")
            return

        ox, oy = self.ox, self.oy
        for box in self.boxes:
            x0, y0, x1, y1 = box.norm
            dx0, dy0 = ox + x0 * self.zoom, oy + y0 * self.zoom
            dx1, dy1 = ox + x1 * self.zoom, oy + y1 * self.zoom
            sel = box is self.sel
            c.create_rectangle(dx0, dy0, dx1, dy1,
                               outline="#ffd400" if sel else "#ff4d4d",
                               width=2 if sel else 1)
            c.create_text(dx0 + 2, max(8, dy0 - 8), anchor="w",
                          text=f"{box.idx} {box.name}",
                          fill="#ffd400" if sel else "#ff9a9a", font=FONT_SM)

        if self.sel is not None:
            r = HANDLE_PX / 2
            for hx, hy in self._handles(self.sel).values():
                px, py = ox + hx * self.zoom, oy + hy * self.zoom
                c.create_rectangle(px - r, py - r, px + r, py + r,
                                   fill="#ffd400", outline="#000")

        if self.ghost is not None:
            gx0, gy0, gx1, gy1 = self.ghost
            c.create_rectangle(ox + gx0 * self.zoom, oy + gy0 * self.zoom,
                               ox + gx1 * self.zoom, oy + gy1 * self.zoom,
                               outline="#4dd2ff", width=2, dash=(4, 2))

    # ------------------------------------------------------------------ 鼠标
    def on_press(self, event) -> None:
        if self.img is None:
            return
        ix, iy = self._clamp(*self._ev(event))
        self.drag = None

        handle = self._hit_handle(ix, iy)
        if handle:
            self.drag = {"mode": "resize", "h": handle, "box": self.sel,
                         "orig": self.sel.norm}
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
        else:  # resize
            box = self.drag["box"]
            ox0, oy0, ox1, oy1 = self.drag["orig"]
            x0, y0, x1, y1 = ox0, oy0, ox1, oy1
            h = self.drag["h"]
            if "n" in h:
                y0 = iy
            if "s" in h:
                y1 = iy
            if "w" in h:
                x0 = ix
            if "e" in h:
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

    # ------------------------------------------------------------------ 选择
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

    # -------------------------------------------------------------- 列表内联改
    def _begin_edit(self, event) -> None:
        """双击列表单元格 → 就地放一个输入框。序号列不可改。"""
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

    def _apply_cell_edit(self, box: "Box", idx: int, text: str, quiet: bool = False) -> bool:
        """idx: 1=名称 2=大小 3=起始。改不动就返回 False 并给出提示。"""
        x0, y0, x1, y1 = box.norm
        W, H = self.img.width, self.img.height

        if idx == 1:
            if not text:
                return False
            box.name = text
            return True

        pair = _parse_pair(text)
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
                box.idx, box.name, f"{int(x1 - x0)}x{int(y1 - y0)}",
                f"({int(x0)}, {int(y0)})",
            ))
        self.count_label.config(text=f"{len(self.boxes)} 个")
        if self.sel is not None and str(self.sel.idx) in self.tree.get_children():
            self.tree.selection_set(str(self.sel.idx))

    # ------------------------------------------------------------------ 预览
    @staticmethod
    def _rect_handles(rect) -> dict[str, tuple[float, float]]:
        x, y, w, h = rect
        cx, cy = x + w / 2, y + h / 2
        return {
            "nw": (x, y), "n": (cx, y), "ne": (x + w, y),
            "w": (x, cy), "e": (x + w, cy),
            "sw": (x, y + h), "s": (cx, y + h), "se": (x + w, y + h),
        }

    def _render_preview(self, up: Image.Image, rect, label: str) -> None:
        x, y, w, h = rect
        self.preview.delete("all")
        self.preview_photo = ImageTk.PhotoImage(up)
        self.preview.create_image(x, y, anchor="nw", image=self.preview_photo)
        self.preview.create_rectangle(x, y, x + w, y + h, outline="#ffd400", width=1)
        self._pv_handles = self._rect_handles(rect)
        r = 3
        for hx, hy in self._pv_handles.values():
            self.preview.create_rectangle(hx - r, hy - r, hx + r, hy + r,
                                          fill="#ffd400", outline="#000")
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
        # 记住当前变换：拖拽时冻结它，避免边拖边缩放导致手柄乱跑
        self._pv_k = k
        self._pv_anchor = (ox, oy)
        self._pv_orig0 = (x0, y0)
        resample = Image.NEAREST if k >= 1 else Image.LANCZOS
        self._render_preview(crop.resize((dw, dh), resample), (ox, oy, dw, dh),
                             f"{int(x1 - x0)}x{int(y1 - y0)} @ ({int(x0)},{int(y0)})")

    def _draw_preview_drag(self) -> None:
        """拖拽中用冻结的变换重画，手柄跟着鼠标走。"""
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

    def _pv_hit(self, x: float, y: float) -> str | None:
        for name, (hx, hy) in self._pv_handles.items():
            if abs(x - hx) <= 7 and abs(y - hy) <= 7:
                return name
        return None

    def _on_preview_hover(self, event) -> None:
        if self._pv_drag is not None:
            return
        cursor = {
            "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
            "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
            "nw": "size_nw_se", "se": "size_nw_se",
            "ne": "size_ne_sw", "sw": "size_ne_sw",
        }.get(self._pv_hit(event.x, event.y), "")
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

    # ------------------------------------------------------------------ 导出
    def _save(self, out: Path) -> list[dict]:
        """把每个选区裁成 <序号>_<名称>.png，返回清单行。"""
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
        return {
            "created": stamp,
            "source": self.source,
            "screen": [self.img.width, self.img.height],
            "count": len(rows),
            "boxes": rows,
        }

    def export(self) -> None:
        if self.img is None or not self.boxes:
            messagebox.showinfo("导出", "还没有框选任何区域", parent=self.root)
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out = self.root_dir / "exports" / stamp
        rows = self._save(out)
        (out / "manifest.json").write_text(
            json.dumps(self._manifest(rows, stamp), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        lines = [
            f"# 模板导出 {stamp}",
            f"源截图: {self.source}  {self.img.width}x{self.img.height}",
            f"数量: {len(rows)}",
            "",
            "序号\t名称\t大小\t起始\t文件",
        ]
        for r in rows:
            lines.append(f"{r['index']}\t{r['name']}\t{r['w']}x{r['h']}"
                         f"\t({r['x']}, {r['y']})\t{r['file']}")
        (out / "清单.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

        self.status(f"已导出 {len(rows)} 个模板 → {out}")
        self.root.clipboard_clear()
        self.root.clipboard_append(str(out))
        if messagebox.askyesno("导出完成",
                               f"已导出 {len(rows)} 个模板到：\n{out}\n\n路径已复制到剪贴板，现在打开文件夹？",
                               parent=self.root):
            try:
                os.startfile(out)  # noqa: S606
            except Exception:
                pass

    # ------------------------------------------------------------------ 自检
    def selftest(self, image_path: Path, out_dir: Path) -> int:
        """无人工交互地跑一遍：载入图 → 拖出两个框 → 移动 → 缩放 → 改名 → 导出。"""
        import types

        self.set_image(Image.open(image_path).convert("RGB"), str(image_path))
        self.root.update()
        # 固定 50% 缩放，自检结果不依赖窗口实际尺寸
        self.zoom_auto = False
        self.zoom = 0.5
        self._apply_zoom()
        self.root.update()

        def ev(x, y):
            return types.SimpleNamespace(x=int(x), y=int(y))

        # 模拟两次拖拽建框（显示坐标 = 图像坐标 * zoom）
        for (sx, sy, ex, ey) in ((199, 279, 249, 389), (526, 419, 576, 529)):
            self.on_press(ev(sx * self.zoom, sy * self.zoom))
            self.on_motion(ev((sx + ex) / 2 * self.zoom, (sy + ey) / 2 * self.zoom))
            self.on_motion(ev(ex * self.zoom, ey * self.zoom))
            self.on_release(ev(ex * self.zoom, ey * self.zoom))

        assert len(self.boxes) == 2, f"应建 2 个框，实际 {len(self.boxes)}"

        # 移动第二个框
        b2 = self.boxes[1]
        self.on_press(ev(551 * self.zoom, 474 * self.zoom))
        self.on_motion(ev(556 * self.zoom, 480 * self.zoom))
        self.on_release(ev(556 * self.zoom, 480 * self.zoom))
        assert abs(b2.norm[0] - 531) <= 1 and abs(b2.norm[1] - 425) <= 1, b2.norm

        # 拖右下角放大第一个框（先选中，才能命中手柄）
        b1 = self.boxes[0]
        self.select(b1)
        hx, hy = self._handles(b1)["se"]
        self.on_press(ev(hx * self.zoom, hy * self.zoom))
        self.on_motion(ev((hx + 6) * self.zoom, (hy + 6) * self.zoom))
        self.on_release(ev((hx + 6) * self.zoom, (hy + 6) * self.zoom))
        assert b1.w >= 55 and b1.h >= 115, b1.norm

        # 改名 + 列表刷新
        self.select(self.boxes[0])
        self.name_var.set("mingchulu")
        self.apply_name()

        # 列表内联编辑：名称 / 大小 / 起始
        b1 = self.boxes[0]
        assert self._apply_cell_edit(b1, 1, "inline_name"), "改名称失败"
        assert self._apply_cell_edit(b1, 2, "60x120"), b1.norm
        assert (int(b1.w), int(b1.h)) == (60, 120), b1.norm
        assert self._apply_cell_edit(b1, 3, "(300, 400)"), b1.norm
        assert tuple(int(v) for v in b1.norm) == (300, 400, 360, 520), b1.norm
        print("内联编辑后:", b1.name, tuple(int(v) for v in b1.norm))

        # 预览拖拽右下角放大
        self._refresh_tree()
        self.select(b1)
        self._update_preview()
        assert self._pv_handles, "预览没有手柄"
        hx, hy = self._pv_handles["se"]
        self._on_preview_press(ev(hx, hy))
        self._on_preview_motion(ev(hx + 12, hy + 12))
        self._on_preview_release(ev(hx + 12, hy + 12))
        assert b1.w > 60 and b1.h > 120, b1.norm
        print("预览拖拽后:", tuple(int(v) for v in b1.norm))

        self._refresh_tree()
        values = [self.tree.item(i, "values") for i in self.tree.get_children()]
        print("列表:", values)

        self.selftest_out = out_dir
        self.export_silent(out_dir)
        files = sorted(p.name for p in out_dir.iterdir())
        print("导出:", files)
        assert (out_dir / "manifest.json").exists()
        assert len(list(out_dir.glob("*.png"))) == 2
        print(f"框1 {b1.norm}  框2 {b2.norm}")
        return 0

    def export_silent(self, out: Path) -> None:
        rows = self._save(out)
        (out / "manifest.json").write_text(
            json.dumps(self._manifest(rows, "selftest"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def main(argv=None, root: Path | None = None, templates: Path | None = None) -> int:
    root_dir = Path(root) if root else ROOT
    tpl_dir = Path(templates) if templates else root_dir / "templates"

    args = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in args:
        idx = args.index("--selftest")
        args.pop(idx)
        shots = sorted((root_dir / "logs" / "shots").glob("*.png"), key=lambda p: p.stat().st_mtime)
        src = Path(args[0]) if args else (shots[-1] if shots else None)
        if src is None or not Path(src).exists():
            print("自检需要一张截图")
            return 2
        win = tk.Tk()
        win.geometry("1280x860+3000+3000")  # 放到屏幕外，不打扰
        studio = Studio(win, root_dir, tpl_dir)
        win.update()
        out = root_dir / ".tmp" / "studio_selftest"
        if out.exists():
            import shutil

            shutil.rmtree(out, ignore_errors=True)
        try:
            rc = studio.selftest(Path(src), out)
        finally:
            win.destroy()
        print("SELFTEST", "OK" if rc == 0 else "FAIL")
        return rc

    image = args[0] if args else None

    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    win = tk.Tk()
    studio = Studio(win, root_dir, tpl_dir)
    if image:
        p = Path(image)
        if p.exists():
            studio.set_image(Image.open(p).convert("RGB"), str(p))
    else:
        # 窗口映射出来后再抓图，避免启动时卡住界面
        win.after(200, studio.auto_capture)
    win.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
