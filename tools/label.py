"""模板标注工具：框选按钮 → 保存为 templates/<名字>.png；单击取坐标。

用法：
    BCJH.exe --label              打开最新截图
    BCJH.exe --label 路径.png      打开指定截图
"""
from __future__ import annotations

import argparse
import ctypes
import sys
from pathlib import Path

import tkinter as tk
from tkinter import messagebox, simpledialog

from PIL import Image, ImageTk

MAX_W, MAX_H = 760, 840


class Labeler:
    def __init__(self, root: tk.Tk, image: Path, out_dir: Path):
        self.root = root
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.files: list[Path] = []
        self.path: Path | None = None
        self.scale = 1.0
        self.photo = None
        self.rect_id = None
        self.p1 = (0, 0)
        self.box: tuple[int, int, int, int] | None = None

        self._build_ui()
        self.load(image)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.root.title("BCJH 模板标注")
        self.canvas = tk.Canvas(self.root, bg="#1e1e1e", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        bar = tk.Frame(self.root)
        bar.pack(fill="x")
        for text, cmd in (
            ("保存模板 (Enter)", self.save),
            ("复制中心坐标", self.copy_center),
            ("上一张 (←)", lambda: self.step(-1)),
            ("下一张 (→)", lambda: self.step(1)),
            ("清除 (Esc)", self.clear),
        ):
            tk.Button(bar, text=text, command=cmd).pack(side="left", padx=3, pady=5)

        self.status = tk.Label(self.root, anchor="w", fg="#333")
        self.status.pack(fill="x", padx=6, pady=(0, 6))

        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.root.bind("<Return>", lambda e: self.save())
        self.root.bind("<Escape>", lambda e: self.clear())
        self.root.bind("<Left>", lambda e: self.step(-1))
        self.root.bind("<Right>", lambda e: self.step(1))

    def load(self, path: Path) -> None:
        self.path = Path(path)
        self.img = Image.open(self.path).convert("RGB")
        self.ow, self.oh = self.img.size
        self.scale = min(1.0, MAX_W / self.ow, MAX_H / self.oh)
        dw, dh = max(1, int(self.ow * self.scale)), max(1, int(self.oh * self.scale))
        self.photo = ImageTk.PhotoImage(self.img.resize((dw, dh), Image.LANCZOS))

        self.canvas.config(width=dw, height=dh)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.root.geometry(f"{dw + 24}x{dh + 96}")

        self.rect_id = None
        self.box = None
        self.files = sorted(self.path.parent.glob("*.png"), key=lambda p: p.stat().st_mtime)
        self.show(f"{self.path.name}  {self.ow}x{self.oh}   缩放 {self.scale:.2f}")

    # ------------------------------------------------------------------ 交互
    def show(self, text: str) -> None:
        self.status.config(text=text)

    def _to_orig(self, x: float, y: float) -> tuple[int, int]:
        return (
            max(0, min(self.ow, int(x / self.scale))),
            max(0, min(self.oh, int(y / self.scale))),
        )

    def on_press(self, event) -> None:
        self.p1 = (event.x, event.y)
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#00d0ff", width=2
        )

    def on_drag(self, event) -> None:
        if self.rect_id:
            self.canvas.coords(self.rect_id, self.p1[0], self.p1[1], event.x, event.y)

    def on_release(self, event) -> None:
        x0, y0 = self._to_orig(*self.p1)
        x1, y1 = self._to_orig(event.x, event.y)
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))

        if x1 - x0 < 4 or y1 - y0 < 4:
            self.box = None
            self.show(f"取点坐标: ({x0}, {y0})   —— 已复制，可直接写进流程")
            self._clipboard(f"{x0},{y0}")
            return

        self.box = (x0, y0, x1, y1)
        self.show(
            f"选区 {x1-x0}x{y1-y0}  左上({x0},{y0}) 右下({x1},{y1})  "
            f"中心({(x0+x1)//2},{(y0+y1)//2})"
        )

    # ------------------------------------------------------------------ 动作
    def clear(self) -> None:
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = None
        self.box = None
        self.show("已清除")

    def _clipboard(self, text: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception:
            pass

    def copy_center(self) -> None:
        if not self.box:
            messagebox.showinfo("提示", "先拖一个框", parent=self.root)
            return
        x0, y0, x1, y1 = self.box
        text = f"{(x0+x1)//2},{(y0+y1)//2}"
        self._clipboard(text)
        self.show(f"已复制中心坐标 {text}")

    def save(self) -> None:
        if not self.box:
            messagebox.showinfo("提示", "先拖一个框选中按钮", parent=self.root)
            return
        name = simpledialog.askstring(
            "保存模板", "模板名（英文/数字，不含 .png）", parent=self.root
        )
        if not name:
            return
        name = name.strip().replace(".png", "")
        if not name:
            return
        path = self.out / f"{name}.png"
        self.img.crop(self.box).save(path)
        x0, y0, x1, y1 = self.box
        center = ((x0 + x1) // 2, (y0 + y1) // 2)
        self._clipboard(f"{center[0]},{center[1]}")
        self.show(f"已保存 {path.name}  {x1-x0}x{y1-y0}  中心{center}  （坐标已复制）")

    def step(self, delta: int) -> None:
        if not self.files or self.path not in self.files:
            return
        i = (self.files.index(self.path) + delta) % len(self.files)
        self.load(self.files[i])


def main(argv=None, root: Path | None = None, templates: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description="模板标注")
    ap.add_argument("image", nargs="?")
    args = ap.parse_args(argv or [])

    root_dir = Path(root) if root else Path(__file__).resolve().parent.parent
    out_dir = Path(templates) if templates else root_dir / "templates"

    if args.image:
        path = Path(args.image)
    else:
        shots = sorted((root_dir / "logs" / "shots").glob("*.png"), key=lambda p: p.stat().st_mtime)
        if not shots:
            print("还没有截图，先运行: BCJH.exe --shot")
            return 2
        path = shots[-1]

    if not path.exists():
        print(f"图片不存在: {path}")
        return 2

    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    win = tk.Tk()
    Labeler(win, path, out_dir)
    win.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
