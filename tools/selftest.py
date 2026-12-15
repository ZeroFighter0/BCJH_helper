"""离线自检：不连模拟器，验证配置、找图、画面哈希、状态注册、OCR。

    python tools/selftest.py          # 不含 OCR
    python tools/selftest.py --ocr    # 含 OCR（首次会下载模型）
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from bcjh import config
from bcjh.vision.matcher import Frame, Matcher, TemplateMissing, hamming, signature

OK, FAIL = "  [OK]  ", "  [FAIL]"


def check(cond: bool, msg: str) -> bool:
    print((OK if cond else FAIL) + " " + msg)
    return cond


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", action="store_true")
    args = ap.parse_args()

    passed = 0
    total = 0

    # ---------------------------------------------------------- 配置
    print("配置")
    cfg = config.load(ROOT / "config.yaml")
    total += 1
    passed += check(cfg.emulator.instance.name == "爆炒江湖", f"实例名 = {cfg.emulator.instance.name}")
    total += 1
    passed += check(Path(cfg.manager).exists(), "MuMuManager 路径存在")

    # ---------------------------------------------------------- 找图
    print("找图")
    tdir = ROOT / ".tmp" / f"selftest_{os.getpid()}"
    shutil.rmtree(tdir, ignore_errors=True)
    tdir.mkdir(parents=True, exist_ok=True)
    try:
        screen = np.full((1280, 720, 3), 40, np.uint8)
        rect = np.full((50, 80, 3), (30, 200, 255), np.uint8)
        cv2.putText(rect, "GO", (8, 38), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2)
        screen[600:650, 300:380] = rect
        tpl = rect.copy()
        cv2.imwrite(str(tdir / "btn.png"), tpl)

        m = Matcher(tdir)
        frame = Frame(screen)
        hit = m.find(frame, "btn")
        total += 1
        passed += check(hit is not None and abs(hit.x - 340) <= 2 and abs(hit.y - 625) <= 2,
                        f"全屏命中 ({hit.x}, {hit.y}, {hit.score:.3f})" if hit else "全屏未命中")
        total += 1
        passed += check(m.find(frame, "btn", roi=(0, 0, 200, 200)) is None, "ROI 外不命中")
        total += 1
        try:
            m.find(frame, "not_exist")
            passed += check(False, "缺失模板应报错")
        except TemplateMissing:
            passed += check(True, "缺失模板抛 TemplateMissing")
        total += 1

        # 热加载
        cv2.imwrite(str(tdir / "btn2.png"), tpl)
        m.refresh()
        passed += check("btn2" in m.names(), "新增模板热加载")
    finally:
        shutil.rmtree(tdir, ignore_errors=True)

    # ---------------------------------------------------------- 哈希
    print("画面哈希")
    a = Frame(np.full((1280, 720, 3), 10, np.uint8))
    b = a.bgr.copy()
    cv2.rectangle(b, (100, 100), (200, 200), (255, 255, 255), -1)
    sa, sb = signature(a), signature(Frame(b))
    total += 1
    passed += check(sa != sb, f"不同画面哈希不同 (距离 {hamming(sa, sb)})")
    total += 1
    passed += check(hamming(sa, sa) == 0, "同画面距离为 0")

    # ---------------------------------------------------------- 状态注册
    print("状态机")
    from bcjh.flow import states

    total += 1
    passed += check("unknown" in states.STATES, f"已注册状态: {sorted(states.STATES)}")

    # ---------------------------------------------------------- OCR
    if args.ocr:
        print("OCR")
        from bcjh.vision.ocr import Ocr

        ocr = Ocr(enabled=True)
        ok, info = ocr.available()
        total += 1
        passed += check(ok, f"OCR 可用: {info}")
        if ok:
            canvas = np.full((80, 360, 3), 255, np.uint8)
            font = "C:/Windows/Fonts/msyh.ttc"
            from PIL import Image, ImageDraw, ImageFont

            im = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(im)
            draw.text((10, 10), "体力 12345", font=ImageFont.truetype(font, 48), fill=(0, 0, 0))
            crop = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
            text = ocr.read(crop)
            num = ocr.read_int(crop)
            total += 1
            passed += check(num == 12345, f"识别 = {text!r} / 数字 {num}")

    print(f"\n{passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
