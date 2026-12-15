"""通用弹窗处理：公告、更新提示、断线重连等，优先于业务状态。"""
from __future__ import annotations

import time

from ..config import Config
from ..vision.matcher import Matcher


class PopupHandler:
    def __init__(self, cfg: Config, matcher: Matcher):
        self.names = [str(n) for n in cfg.popup.close_templates]
        self.cooldown = float(cfg.popup.cooldown)
        self.matcher = matcher
        self._last = 0.0

    def handle(self, ctx) -> bool:
        if time.time() - self._last < self.cooldown:
            return False
        m = self.matcher.find_any(ctx.frame, self.names, threshold=0.88)
        if m is None:
            return False
        ctx.log.info("处理弹窗: %s (%.2f)", m.name, m.score)
        ctx.tap_match(m, jitter=2)
        self._last = time.time()
        ctx.sleep(0.6)
        return True
