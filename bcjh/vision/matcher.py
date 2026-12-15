"""模板匹配：只在 ROI 内做灰度匹配，模板改动自动热加载。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import cv2
import numpy as np

ROI = tuple[int, int, int, int]  # x0, y0, x1, y1


class TemplateMissing(KeyError):
    pass


@dataclass
class Match:
    name: str
    x: int
    y: int
    score: float


class Frame:
    """一帧画面，灰度图懒计算并缓存（同一帧匹配多个模板只转一次）。"""

    __slots__ = ("bgr", "_gray")

    def __init__(self, bgr: np.ndarray):
        self.bgr = bgr
        self._gray: np.ndarray | None = None

    @property
    def gray(self) -> np.ndarray:
        if self._gray is None:
            self._gray = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2GRAY)
        return self._gray

    @property
    def width(self) -> int:
        return int(self.bgr.shape[1])

    @property
    def height(self) -> int:
        return int(self.bgr.shape[0])

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def crop(self, roi: ROI | None = None) -> np.ndarray:
        if roi is None:
            return self.bgr
        x0, y0, x1, y1 = roi
        return self.bgr[y0:y1, x0:x1]


class Matcher:
    def __init__(self, template_dir: str | Path, default_threshold: float = 0.86):
        self.dir = Path(template_dir)
        self.default_threshold = default_threshold
        self.log = logging.getLogger("bcjh.matcher")
        self._cache: dict[str, np.ndarray] = {}
        self._sig: tuple | None = None
        self._warned: set[str] = set()
        self._degenerate: set[str] = set()
        self.matched_any: bool = False

    # ------------------------------------------------------------------ 模板管理
    def _dir_sig(self) -> tuple:
        try:
            files = [p for p in self.dir.glob("*.png")]
            return (len(files), max((p.stat().st_mtime for p in files), default=0.0))
        except OSError:
            return (0, 0.0)

    def refresh(self, force: bool = False) -> None:
        sig = self._dir_sig()
        if force or sig != self._sig:
            self._cache.clear()
            self._warned.clear()
            self._degenerate.clear()
            self._sig = sig

    def names(self) -> list[str]:
        self.refresh()
        return sorted(p.stem for p in self.dir.glob("*.png"))

    def _load(self, name: str) -> np.ndarray:
        tpl = self._cache.get(name)
        if tpl is not None:
            return tpl
        path = self.dir / f"{name}.png"
        if not path.exists():
            raise TemplateMissing(f"模板不存在: {path}")
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise TemplateMissing(f"模板读取失败: {path}")
        if float(img.std()) < 1.0:
            self._degenerate.add(name)
            self.log.warning("模板几乎纯色，已禁用匹配: %s（请重新框选带图标/文字的区域）", path.name)
        self._cache[name] = img
        return img

    # ------------------------------------------------------------------ 匹配
    @staticmethod
    def _clamp(roi: ROI | None, frame: Frame) -> ROI:
        if roi is None:
            return 0, 0, frame.width, frame.height
        x0, y0, x1, y1 = roi
        x0 = max(0, min(int(x0), frame.width))
        y0 = max(0, min(int(y0), frame.height))
        x1 = max(x0, min(int(x1), frame.width))
        y1 = max(y0, min(int(y1), frame.height))
        return x0, y0, x1, y1

    def find(
        self,
        frame: Frame,
        name: str,
        roi: ROI | None = None,
        threshold: float | None = None,
    ) -> Match | None:
        tpl = self._load(name)
        if name in self._degenerate:
            return None
        th = self.default_threshold if threshold is None else threshold
        x0, y0, x1, y1 = self._clamp(roi, frame)
        sub = frame.gray[y0:y1, x0:x1]
        if sub.shape[0] < tpl.shape[0] or sub.shape[1] < tpl.shape[1]:
            return None

        res = cv2.matchTemplate(sub, tpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if not np.isfinite(score) or score < th:
            return None
        h, w = tpl.shape[:2]
        self.matched_any = True
        return Match(name, x0 + loc[0] + w // 2, y0 + loc[1] + h // 2, float(score))

    def find_all(
        self,
        frame: Frame,
        name: str,
        roi: ROI | None = None,
        threshold: float | None = None,
        min_dist: int = 30,
    ) -> list[Match]:
        """在 ROI 内查找同一模板的所有不重叠命中（按从上到下、从左到右排序）。"""
        tpl = self._load(name)
        if name in self._degenerate:
            return []
        th = self.default_threshold if threshold is None else threshold
        x0, y0, x1, y1 = self._clamp(roi, frame)
        sub = frame.gray[y0:y1, x0:x1]
        if sub.shape[0] < tpl.shape[0] or sub.shape[1] < tpl.shape[1]:
            return []

        res = cv2.matchTemplate(sub, tpl, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= th)
        if ys.size == 0:
            return []

        h, w = tpl.shape[:2]
        cand = sorted(
            ((float(res[y, x]), x0 + int(x) + w // 2, y0 + int(y) + h // 2) for y, x in zip(ys, xs)),
            reverse=True,
        )
        kept: list[Match] = []
        for score, cx, cy in cand:
            if all(abs(cx - m.x) > min_dist or abs(cy - m.y) > min_dist for m in kept):
                kept.append(Match(name, cx, cy, score))
        kept.sort(key=lambda m: (m.y, m.x))
        return kept

    def find_any(
        self,
        frame: Frame,
        names: Iterable[str],
        roi: ROI | None = None,
        threshold: float | None = None,
        ignore_missing: bool = True,
    ) -> Match | None:
        best: Match | None = None
        for name in names:
            try:
                m = self.find(frame, name, roi, threshold)
            except TemplateMissing:
                if ignore_missing:
                    continue
                raise
            if m and (best is None or m.score > best.score):
                best = m
        return best

    def exists(self, frame: Frame, name: str, roi: ROI | None = None, threshold: float | None = None) -> bool:
        return self.find(frame, name, roi, threshold) is not None

    def explain(self, frame: Frame, names: Sequence[str] | None = None) -> list[Match]:
        """调试用：列出所有模板的命中情况（含低分），按分数排序。"""
        out: list[Match] = []
        for name in names or self.names():
            try:
                m = self.find(frame, name, threshold=0.0)
            except TemplateMissing:
                continue
            if m:
                out.append(m)
        return sorted(out, key=lambda m: -m.score)


def signature(frame: Frame, size: int = 16) -> int:
    """感知哈希，用来判断"画面是否变了"。"""
    small = cv2.resize(frame.gray, (size, size), interpolation=cv2.INTER_AREA)
    bits = np.packbits(small > small.mean())
    return int.from_bytes(bits.tobytes(), "big")


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()
