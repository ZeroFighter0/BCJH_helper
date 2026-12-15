"""状态机上下文：把常用动作收在一起，写流程时只关心"看到什么、点什么"。"""
from __future__ import annotations

import logging
import time

from ..config import Config
from ..device.adb import Device
from ..device.mumu import MuMu
from ..vision.matcher import Frame, Match, Matcher, TemplateMissing
from ..vision.ocr import Ocr


class Ctx:
    def __init__(
        self,
        cfg: Config,
        dev: Device,
        mumu: MuMu,
        matcher: Matcher,
        ocr: Ocr,
        log: logging.Logger,
    ):
        self.cfg = cfg
        self.dev = dev
        self.mumu = mumu
        self.matcher = matcher
        self.ocr = ocr
        self.log = log
        self.screen: Frame | None = None
        self.state = "unknown"
        self.idle = False
        self.acted = False
        self.engine = None  # 由 Engine 注入，用于 restart_game 等
        self.test_mode = False  # 是否为 test 专用模式（完成后自动退出）
        self.theme_checked = False  # 本次启动是否已确认处于默认主题
        self.theme_switched = False  # 本次启动是否已执行过默认主题切换
        self.data: dict[str, object] = {}
        self._missing_warned: set[str] = set()

    # ------------------------------------------------------------------ 画面
    @property
    def frame(self) -> Frame:
        if self.screen is None:
            raise RuntimeError("当前没有画面，请先 capture()")
        return self.screen

    def capture(self) -> Frame:
        if self.engine is not None:
            self.screen = self.engine.capture()
        return self.frame

    # ------------------------------------------------------------------ 查找
    def find(self, name: str, roi=None, threshold=None) -> Match | None:
        return self.matcher.find(self.frame, name, roi, threshold)

    def find_any(self, names, roi=None, threshold=None) -> Match | None:
        return self.matcher.find_any(self.frame, names, roi, threshold)

    # ------------------------------------------------------------------ 动作
    def tap(self, x: int, y: int, jitter: int | None = None) -> None:
        self.acted = True
        j = self.cfg.loop.click_jitter if jitter is None else jitter
        self.dev.tap(x, y, jitter=j)

    def tap_match(self, m: Match, jitter: int | None = None) -> None:
        self.tap(m.x, m.y, jitter)

    def tap_template(self, name: str, roi=None, threshold=None, jitter: int | None = None) -> bool:
        try:
            m = self.find(name, roi, threshold)
        except TemplateMissing as e:
            if name not in self._missing_warned:
                self._missing_warned.add(name)
                self.log.warning("%s（把它放进 templates/ 即可启用）", e)
            return False
        if m is None:
            return False
        self.log.debug("点击 %s (%.2f) -> %s,%s", name, m.score, m.x, m.y)
        self.tap_match(m, jitter)
        return True

    def text(self, roi=None) -> str:
        crop = self.frame.crop(roi)
        return self.ocr.read(crop)

    def time_seconds(self, roi=None) -> tuple[str, int | None]:
        crop = self.frame.crop(roi)
        return self.ocr.read_time(crop)

    def number(self, roi=None, default: int | None = None) -> int | None:
        crop = self.frame.crop(roi)
        return self.ocr.read_int(crop, default)

    # ------------------------------------------------------------------ 节奏
    def sleep(self, seconds: float) -> None:
        sec = max(0.0, seconds)
        if self.engine is not None and hasattr(self.engine, "wait_stop"):
            self.engine.wait_stop(sec)
        else:
            time.sleep(sec)

    def idle_for(self, seconds: float) -> None:
        """标记本次空闲：主循环会把轮询间隔拉长。"""
        self.idle = True
        self.sleep(seconds)
