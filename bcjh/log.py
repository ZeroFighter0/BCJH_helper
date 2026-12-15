"""日志：控制台 + 按天切分文件。"""
from __future__ import annotations

import logging
import sys
from logging.handlers import TimedRotatingFileHandler

from .config import Config

_FMT = "%(asctime)s %(levelname)-7s %(name)s | %(message)s"
_DATEFMT = "%H:%M:%S"


def setup(cfg: Config) -> logging.Logger:
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)

    # Windows 控制台默认 GBK，中文/特殊符号会炸，统一成 utf-8
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for h in list(root.handlers):
        root.removeHandler(h)

    level = getattr(logging, str(cfg.log.level).upper(), logging.INFO)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(logging.Formatter(_FMT, _DATEFMT))
    root.addHandler(console)

    file_handler = TimedRotatingFileHandler(
        cfg.logs_dir / "app.log",
        when="midnight",
        backupCount=int(cfg.log.keep_days),
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s"))
    root.addHandler(file_handler)

    # 第三方库降噪
    logging.getLogger("adbutils").setLevel(logging.WARNING)

    return logging.getLogger("bcjh")
