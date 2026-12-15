"""截图方案基准测试：对比 raw / PNG / exec-out / adbutils 内置几种取帧路径。

用法：
    .venv\\Scripts\\python.exe tools\\bench_shot.py            # 每种方案 6 帧
    .venv\\Scripts\\python.exe tools\\bench_shot.py -n 10      # 每种 10 帧
    .venv\\Scripts\\python.exe tools\\bench_shot.py --json     # 机器可读输出

每种方案先跑 2 帧热身（丢掉），再计时 n 帧，报告 中位 / 最小 / 最大 / p90。
同时校验所有方案解出的画面尺寸与像素是否一致，避免"快但错"。
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from bcjh.device.adb import Device
from bcjh.device.mumu import MuMu

WARMUP = 2


# ---------------------------------------------------------------------- 各方案
def shell_raw(dev: Device) -> np.ndarray:
    """当前项目默认：adb shell screencap（RGBA 裸数据）+ 主机侧解析。"""
    raw = dev.shell_bytes("screencap", timeout=30)
    img = Device._parse_raw(raw)
    if img is None:
        raise RuntimeError("raw 解析失败")
    return img


def shell_png(dev: Device) -> np.ndarray:
    """adb shell screencap -p（模拟器内 PNG 编码）+ 主机侧解码。"""
    png = dev.shell_bytes("screencap -p", timeout=30)
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("png 解码失败")
    return img


def execout_raw(dev: Device) -> np.ndarray:
    """adb exec-out screencap：不分配 pty，避免 shell 层缓冲/换行处理。"""
    out = subprocess.run(
        [str(dev.adb_path), "-s", dev.serial, "exec-out", "screencap"],
        capture_output=True,
        timeout=30,
    ).stdout
    img = Device._parse_raw(out)
    if img is None:
        raise RuntimeError("exec-out raw 解析失败")
    return img


def execout_png(dev: Device) -> np.ndarray:
    out = subprocess.run(
        [str(dev.adb_path), "-s", dev.serial, "exec-out", "screencap -p"],
        capture_output=True,
        timeout=30,
    ).stdout
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("exec-out png 解码失败")
    return img


def adbutils_builtin(dev: Device) -> np.ndarray:
    """adbutils 自带 screenshot()（内部走 screencap -p，返回 PIL Image）。"""
    shot = dev._dev.screenshot()
    return cv2.cvtColor(np.array(shot.convert("RGB")), cv2.COLOR_RGB2BGR)


METHODS = {
    "shell_raw": shell_raw,
    "shell_png": shell_png,
    "execout_raw": execout_raw,
    "execout_png": execout_png,
    "adbutils": adbutils_builtin,
}


# ---------------------------------------------------------------------- 拆分
def _raw_bytes(dev: Device) -> bytes:
    return dev.shell_bytes("screencap", timeout=30)


def _png_bytes(dev: Device) -> bytes:
    return dev.shell_bytes("screencap -p", timeout=30)


def _execout_raw_bytes(dev: Device) -> bytes:
    return subprocess.run(
        [str(dev.adb_path), "-s", dev.serial, "exec-out", "screencap"],
        capture_output=True, timeout=30,
    ).stdout


def _execout_png_bytes(dev: Device) -> bytes:
    return subprocess.run(
        [str(dev.adb_path), "-s", dev.serial, "exec-out", "screencap -p"],
        capture_output=True, timeout=30,
    ).stdout


BREAKDOWNS = {
    "shell_raw": (_raw_bytes, Device._parse_raw),
    "shell_png": (_png_bytes, lambda b: cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)),
    "execout_raw": (_execout_raw_bytes, Device._parse_raw),
    "execout_png": (_execout_png_bytes, lambda b: cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)),
}


def breakdown(dev: Device, n: int) -> list[dict]:
    """把一帧拆成 [传输] + [解析/解码] 两段，看瓶颈在哪。"""
    rows = []
    for name, (fetch, parse) in BREAKDOWNS.items():
        fetch(dev)  # 热身
        t_bytes, t_parse, size = 0.0, 0.0, 0
        for _ in range(n):
            t0 = time.perf_counter()
            data = fetch(dev)
            t1 = time.perf_counter()
            parse(data)
            t2 = time.perf_counter()
            t_bytes += t1 - t0
            t_parse += t2 - t1
            size = len(data)
        rows.append({
            "method": name,
            "transfer_ms": t_bytes / n * 1000,
            "parse_ms": t_parse / n * 1000,
            "bytes": size,
        })
    return rows



# ---------------------------------------------------------------------- 统计
def bench(fn, dev: Device, n: int) -> dict:
    for _ in range(WARMUP):
        fn(dev)

    times: list[float] = []
    img = None
    for _ in range(n):
        t0 = time.perf_counter()
        img = fn(dev)
        times.append((time.perf_counter() - t0) * 1000.0)

    times_sorted = sorted(times)
    p90 = times_sorted[min(len(times_sorted) - 1, int(round(0.9 * (len(times_sorted) - 1))))]
    return {
        "frames": n,
        "median_ms": statistics.median(times),
        "min_ms": min(times),
        "max_ms": max(times),
        "p90_ms": p90,
        "fps": 1000.0 / statistics.median(times),
        "samples": [round(t, 1) for t in times],
    }, img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--frames", type=int, default=6, help="每种方案的计时帧数")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    cfg_mumu = MuMu(
        "D:/Games/MuMuPlayer-12.0/nx_main/MuMuManager.exe",
        "D:/Games/MuMuPlayer-12.0/shell/adb.exe",
        "爆炒江湖",
        1,
    )
    serial = cfg_mumu.serial
    if not serial:
        print("✗ 模拟器未启动")
        return 2
    print(f"实例: {cfg_mumu.name}  ADB: {serial}  帧数/方案: {args.frames}\n")

    dev = Device(serial, "D:/Games/MuMuPlayer-12.0/shell/adb.exe").connect()

    results: dict[str, dict] = {}
    ref: np.ndarray | None = None
    ref_name = ""

    for name, fn in METHODS.items():
        try:
            stats, img = bench(fn, dev, args.frames)
        except Exception as e:
            print(f"{name:<13} 失败: {e}")
            results[name] = {"error": str(e)}
            continue

        if ref is None:
            ref, ref_name = img, name
            note = "参考帧"
        else:
            if img.shape != ref.shape:
                note = f"⚠ 尺寸不一致 {img.shape} vs {ref.shape}"
            else:
                diff = float(np.abs(img.astype(np.int16) - ref.astype(np.int16)).mean())
                # 游戏界面有动画，逐像素不可能完全相同；差异过大才说明取错了画面
                note = f"画面差 {diff:.1f}（动画正常）" if diff < 40 else f"⚠ 画面差 {diff:.1f}"

        results[name] = {**stats, "match": note}
        print(
            f"{name:<13} {stats['median_ms']:7.0f} ms  "
            f"(min {stats['min_ms']:6.0f}  max {stats['max_ms']:6.0f}  p90 {stats['p90_ms']:6.0f})"
            f"  {stats['fps']:5.2f} fps  {note}"
        )

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    ok = {k: v for k, v in results.items() if "median_ms" in v}
    if ok:
        best = min(ok.items(), key=lambda kv: kv[1]["median_ms"])
        print(f"\n最快: {best[0]}  中位 {best[1]['median_ms']:.0f} ms  ({best[1]['fps']:.2f} fps)")

    print("\n耗时拆分（传输 vs 解析）")
    for row in breakdown(dev, max(3, args.frames // 2)):
        total = row["transfer_ms"] + row["parse_ms"]
        print(
            f"{row['method']:<13} 传输 {row['transfer_ms']:6.0f} ms + 解析 {row['parse_ms']:5.0f} ms"
            f" = {total:6.0f} ms   数据量 {row['bytes'] / 1024:7.0f} KB"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
