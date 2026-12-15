"""OCR 封装：懒加载 RapidOCR，只识别调用方给的小区域。"""
from __future__ import annotations

import logging
import re

import cv2
import numpy as np


def parse_time_seconds(text: str) -> int | None:
    """将游戏时间文本统一转换为秒数。

    支持示例：
        "3分19秒" / "03分19秒" -> 199
        "00分57秒" -> 57
        "1小时4分" / "1时4分20秒" -> 3840 / 3860
        "45秒" -> 45
        "03:15" / "01:04:20" -> 195 / 3860
    """
    if not text:
        return None
    s = (
        text.strip()
        .replace(" ", "")
        .replace("O", "0")
        .replace("o", "0")
        .replace("：", ":")
    )

    m = re.search(
        r"(?:(\d+)天)?(?:(\d+)(?:小时|时))?(?:(\d+)分)?(?:(\d+)秒)?",
        s,
    )
    if m and any(m.groups()):
        days, hours, mins, secs = (int(g) if g else 0 for g in m.groups())
        total = days * 86400 + hours * 3600 + mins * 60 + secs
        # 游戏中「xx时xx分」略去了秒数，默认补加 60s（例如 01时15分 -> 4560秒）
        if m.group(2) is not None and m.group(4) is None and (total > 0 or "0" in s):
            total += 60
        if total > 0 or "0" in s:
            return total

    parts = re.findall(r"\d+", s)
    if ":" in s and 2 <= len(parts) <= 3:
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        return nums[0] * 3600 + nums[1] * 60 + nums[2]

    return None


class Ocr:
    def __init__(self, enabled: bool = False, single_line: bool = True):
        self.enabled = bool(enabled)
        self.single_line = bool(single_line)
        self.log = logging.getLogger("bcjh.ocr")
        self._engine = None
        self._failed: str | None = None

    # ------------------------------------------------------------------ 状态
    def available(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, "ocr.enabled = false"
        if self._engine is not None:
            return True, "ready"
        try:
            import onnxruntime
            import rapidocr

            return True, f"rapidocr {getattr(rapidocr, '__version__', '?')} / onnxruntime {onnxruntime.__version__}"
        except Exception as e:
            return False, f"未安装或不可用: {e}"

    def _load(self):
        if self._engine is not None:
            return self._engine
        if self._failed:
            raise RuntimeError(self._failed)
        try:
            from rapidocr import RapidOCR

            self.log.info("加载 OCR 模型（首次较慢）")
            self._engine = RapidOCR()
        except Exception as e:
            self._failed = str(e)
            raise RuntimeError(f"OCR 加载失败: {e}") from e
        return self._engine

    # ------------------------------------------------------------------ 识别
    @staticmethod
    def _prep_upscale(img: np.ndarray, scale: int = 2) -> np.ndarray:
        """放大并加留白，提升小字识别率。"""
        up = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        return cv2.copyMakeBorder(up, 10, 10, 14, 14, cv2.BORDER_REPLICATE)

    @staticmethod
    def _prep_high_contrast(img: np.ndarray, scale: int = 2) -> np.ndarray:
        """提取彩色/白色亮字（取 RGB 最大通道并反色成黑底白字→白底黑字），应对彩色字体变色。"""
        max_ch = np.max(img, axis=2) if img.ndim == 3 else img
        up = cv2.resize(max_ch, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        _, binary = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        padded = cv2.copyMakeBorder(binary, 12, 12, 16, 16, cv2.BORDER_CONSTANT, value=255)
        return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)

    def _run(self, img: np.ndarray, single: bool) -> str:
        engine = self._load()
        try:
            if single:
                res = engine(img, use_det=False, use_cls=False, use_rec=True)
            else:
                res = engine(img)
        except TypeError:
            res = engine(img)
        return self._extract(res)

    def read(self, img: np.ndarray, single_line: bool | None = None) -> str:
        """img: BGR ndarray（建议先裁成单行小图）。"""
        if not self.enabled or img is None or img.size == 0:
            return ""
        single = self.single_line if single_line is None else single_line
        try:
            self._load()
        except RuntimeError as e:
            self.log.error("%s", e)
            return ""

        try:
            text = self._run(self._prep_upscale(img), single)
            if text:
                return text
            return self._run(self._prep_high_contrast(img), single)
        except Exception as e:
            self.log.warning("OCR 识别失败: %s", e)
            return ""

    def read_time(self, img: np.ndarray) -> tuple[str, int | None]:
        """识别时间文本并转为秒数，返回 (OCR原始文本, 秒数|None)。"""
        if not self.enabled or img is None or img.size == 0:
            return "", None
        text = self.read(img, single_line=True)
        secs = parse_time_seconds(text)
        if secs is None:
            try:
                alt = self._run(self._prep_high_contrast(img), True)
                alt_secs = parse_time_seconds(alt)
                if alt_secs is not None:
                    return alt, alt_secs
            except Exception:
                pass
        return text, secs

    @staticmethod
    def _extract(res) -> str:
        txts = getattr(res, "txts", None)
        if txts is None and isinstance(res, (tuple, list)) and res:
            txts = res[0]
        if not txts:
            return ""
        if isinstance(txts, str):
            return txts
        return " ".join(str(t) for t in txts).strip()

    def read_int(self, img: np.ndarray, default: int | None = None) -> int | None:
        text = self.read(img, single_line=True)
        m = re.search(r"-?\d+", text.replace(" ", ""))
        return int(m.group()) if m else default
