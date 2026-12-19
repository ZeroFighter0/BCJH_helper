#!/usr/bin/env python
"""爆炒江湖自动化 · 统一入口

直接双击 BCJH.exe 会打开图形操作界面；带参数时按命令行参数执行。

    BCJH.exe                 图形操作界面（也可 --gui 强制显示）
    BCJH.exe --menu          旧版控制台交互菜单
    BCJH.exe --check         环境 / 实例 / 分辨率自检
    BCJH.exe --shot          截一张图到 logs/shots（做模板用）
    BCJH.exe --label         打开模板工作台（截图/多框/导出）
    BCJH.exe --start         启动模拟器
    BCJH.exe --stop          关闭模拟器
    BCJH.exe --probe         截图并列出所有模板命中分数（调阈值用）
    BCJH.exe --test          运行 test 专用脚本（重启设置）
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bcjh import config as config_mod
from bcjh.config import Config
from bcjh.device.adb import Device, DeviceError
from bcjh.device.mumu import MuMu, MuMuError
from bcjh.vision.matcher import Matcher
from bcjh.vision.ocr import Ocr

_MUTEX = None


# ---------------------------------------------------------------------- 工具
def acquire_single_instance(name: str = r"Global\BCJH_Bot") -> bool:
    global _MUTEX
    if sys.platform != "win32":
        return True
    if _MUTEX is not None:
        return True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _MUTEX = handle
    return True


def release_single_instance() -> None:
    global _MUTEX
    if _MUTEX is not None and sys.platform == "win32":
        try:
            ctypes.windll.kernel32.CloseHandle(_MUTEX)
        except Exception:
            pass
        _MUTEX = None


def build(cfg: Config):
    mumu = MuMu(
        cfg.manager,
        cfg.adb,
        cfg.emulator.instance.name,
        cfg.emulator.instance.index,
        adb_port=cfg.adb_port or None,
    )
    matcher = Matcher(cfg.templates_dir)
    ocr = Ocr(bool(cfg.ocr.enabled))
    return mumu, matcher, ocr


def connect(cfg: Config, mumu: MuMu) -> Device:
    rec = mumu.info()
    if not rec.get("is_android_started"):
        raise MuMuError("模拟器未启动，请先执行 --start，或手动打开模拟器")
    serial = mumu.serial
    if not serial:
        raise MuMuError("拿不到 ADB 端口，模拟器可能还在启动中")
    return Device(serial, cfg.adb).connect()


def shot_path(cfg: Config) -> Path:
    cfg.shots_dir.mkdir(parents=True, exist_ok=True)
    return cfg.shots_dir / time.strftime("shot_%Y%m%d_%H%M%S.png")


def save_shot(cfg: Config, dev: Device) -> Path:
    import cv2

    img = dev.screencap()
    path = shot_path(cfg)
    cv2.imwrite(str(path), img)
    h, w = img.shape[:2]
    print(f"截图已保存: {path}  ({w}x{h})")
    expect = (int(cfg.screen.width), int(cfg.screen.height))
    if (w, h) != expect:
        print(f"⚠ 与配置 {expect[0]}x{expect[1]} 不一致，模板和坐标会偏")
    return path


def latest_shot(cfg: Config) -> Path | None:
    shots = sorted(cfg.shots_dir.glob("*.png"), key=lambda p: p.stat().st_mtime)
    return shots[-1] if shots else None


# ---------------------------------------------------------------------- 命令
def cmd_check(cfg: Config) -> int:
    import platform

    print("=" * 56)
    print(f"项目目录 : {cfg.root}")
    print(f"Python   : {sys.version.split()[0]}  ({sys.executable})")
    print(f"系统     : {platform.platform()}")
    print("-" * 56)

    for mod in ("cv2", "numpy", "yaml", "adbutils", "PIL"):
        try:
            m = __import__(mod)
            ver = getattr(m, "__version__", "?")
            print(f"{mod:9}: {ver}")
        except Exception as e:
            print(f"{mod:9}: 缺失 ({e})")

    print("-" * 56)
    print(f"MuMuManager: {cfg.manager}  {'OK' if cfg.manager.exists() else '不存在'}")
    print(f"adb        : {cfg.adb}  {'OK' if cfg.adb.exists() else '不存在'}")

    mumu, matcher, ocr = build(cfg)
    try:
        rec = mumu.info()
        print(f"实例       : index={rec.get('index')} name={rec.get('name')!r} 状态={mumu.state_text()}")
        print(f"  安卓版本 : {rec.get('android_version', '?')}")
        print(f"  VT 虚拟化: {rec.get('vt_enabled')}   Hyper-V: {rec.get('hyperv_enabled')}")
        if rec.get("hyperv_enabled"):
            print("  ⚠ Hyper-V 开启时 MuMu 性能会明显下降（不需要 WSL2/Docker 的话建议关闭）")
        if rec.get("is_android_started"):
            print(f"  ADB 端口 : {mumu.serial}")
    except MuMuError as e:
        print(f"实例查询失败: {e}")
        return 2

    print("-" * 56)
    if rec.get("is_android_started"):
        try:
            dev = connect(cfg, mumu)
            w, h = dev.window_size()
            print(f"分辨率     : {w}x{h}")
            print(f"前台应用   : {dev.app_current() or '?'}")
            t0 = time.time()
            img = dev.screencap()
            print(f"截图       : {img.shape[1]}x{img.shape[0]}  耗时 {(time.time()-t0)*1000:.0f} ms")
        except Exception as e:
            print(f"设备连接失败: {e}")
            return 2
    else:
        print("设备连接   : 跳过（模拟器未启动）")

    print("-" * 56)
    names = matcher.names()
    print(f"模板       : {len(names)} 个 {names if names else '（空，等待创建）'}")
    ok, info = ocr.available()
    print(f"OCR        : {'可用' if ok else '不可用'} — {info}")
    print("=" * 56)
    return 0


def cmd_shot(cfg: Config) -> int:
    mumu, _, _ = build(cfg)
    try:
        dev = connect(cfg, mumu)
    except MuMuError as e:
        print(f"✗ {e}")
        return 2
    save_shot(cfg, dev)
    return 0


def cmd_probe(cfg: Config) -> int:
    import cv2

    mumu, matcher, ocr = build(cfg)
    try:
        dev = connect(cfg, mumu)
    except MuMuError as e:
        print(f"✗ {e}")
        return 2
    from bcjh.vision.matcher import Frame

    img = dev.screencap()
    path = shot_path(cfg)
    cv2.imwrite(str(path), img)
    frame = Frame(img)
    print(f"截图: {path} ({frame.width}x{frame.height})")

    names = matcher.names()
    if not names:
        print("templates/ 为空，先做模板")
        return 0
    print(f"{'模板':<24}{'分数':>8}   中心坐标")
    for m in matcher.explain(frame):
        print(f"{m.name:<24}{m.score:>8.3f}   ({m.x}, {m.y})")
    if ocr.enabled:
        print(f"OCR 全屏: {ocr.read(img, single_line=False)!r}")
    return 0


def cmd_start(cfg: Config) -> int:
    mumu, _, _ = build(cfg)
    try:
        silent = bool(cfg.emulator.get("silent_launch", True))
        mumu.start(silent=silent)
        print("启动命令已发送，等待安卓就绪…")
        serial = None
        deadline = time.time() + float(cfg.emulator.boot_timeout)
        while time.time() < deadline:
            rec = mumu.info()
            if rec.get("is_android_started"):
                serial = mumu.serial
                if serial:
                    break
            time.sleep(2)
        print(f"实例状态: {mumu.state_text()}  ADB: {serial or '未就绪'}")
        return 0 if serial else 1
    except MuMuError as e:
        print(f"✗ {e}")
        return 1


def cmd_stop(cfg: Config) -> int:
    mumu, _, _ = build(cfg)
    try:
        ok = mumu.stop()
        print("已关闭" if ok else "关闭超时")
        return 0 if ok else 1
    except MuMuError as e:
        print(f"✗ {e}")
        return 1


def cmd_adb_fix(cfg: Config) -> int:
    """排查 ADB：看状态 → 重启 server → 重连设备。"""
    mumu, _, _ = build(cfg)
    try:
        serial = mumu.serial
    except MuMuError as e:
        print(f"✗ {e}")
        return 1
    if not serial:
        print("✗ 拿不到 ADB 端口：模拟器没启动？先 BCJH.exe --start")
        return 1

    dev = Device(serial, cfg.adb)
    print(f"目标设备 : {serial}")
    print(f"当前状态 : {dev.state()}")

    dev.start_server()
    st = dev.ensure_transport()
    print(f"修复后   : {st}")

    if st == "device":
        try:
            w, h = dev.window_size()
            print(f"分辨率   : {w}x{h}")
            t = time.time()
            img = dev.screencap()
            print(f"试截图   : {img.shape[1]}x{img.shape[0]}  耗时 {(time.time()-t)*1000:.0f} ms")
            return 0
        except Exception as e:
            print(f"✗ 截图仍失败: {e}")
            return 1
    print("✗ 仍然连不上。检查：模拟器是否运行、ADB 端口是否被占用、杀软是否拦截 adb.exe")
    return 1


def cmd_label(cfg: Config, image: str | None) -> int:
    from tools.studio import main as studio_main

    args = [image] if image else []
    return studio_main(args, root=cfg.root, templates=cfg.templates_dir)


def cmd_run(
    cfg: Config,
    test_mode: bool = False,
    start_state: str | None = None,
    label: str = "test",
    stop_on_error: bool = True,
) -> int:
    from bcjh.flow import Engine
    from bcjh.log import setup

    log = setup(cfg)
    for w in config_mod.validate(cfg):
        log.warning(w)
    if not cfg.game.package:
        log.warning("game.package 为空：不会自动启动/检查游戏")

    if not acquire_single_instance():
        log.error("已经有一个实例在运行，退出")
        return 3

    mumu, matcher, ocr = build(cfg)
    engine = Engine(
        cfg, mumu, matcher, ocr, log,
        start_state=start_state, test_mode=test_mode, stop_on_error=stop_on_error,
    )
    if test_mode:
        log.info("=== 启动 %s 模式 ===", label)
    try:
        engine.run()
    except KeyboardInterrupt:
        log.info("收到 Ctrl+C，退出")
    except MuMuError as e:
        log.error("启动失败: %s", e)
        return 1
    finally:
        engine.stop()
        release_single_instance()
    return 0


def cmd_test(cfg: Config) -> int:
    """运行 test 专用流程（重启设置）。"""
    return cmd_run(cfg, test_mode=True, start_state="restart_setup", label="test", stop_on_error=False)


def cmd_gui(cfg: Config) -> int:
    """启动图形操作界面。"""
    from bcjh.gui import App

    app = App(
        cfg=cfg,
        acquire_fn=acquire_single_instance,
        release_fn=release_single_instance,
        build_fn=build,
        check_fn=cmd_check,
        start_fn=cmd_start,
        stop_fn=cmd_stop,
    )
    return app.run()


# ---------------------------------------------------------------------- 菜单
def interactive(cfg: Config) -> int:
    """双击 BCJH.exe 进入的菜单：控制台里没法手打参数，就列出来选。"""
    actions = [
        ("运行脚本（挂机）", lambda: cmd_run(cfg)),
        ("环境自检", lambda: cmd_check(cfg)),
        ("模板工作台（截图 / 框选 / 导出）", lambda: cmd_label(cfg, None)),
        ("截一张图", lambda: cmd_shot(cfg)),
        ("模板命中探测（按分数调阈值）", lambda: cmd_probe(cfg)),
        ("启动模拟器", lambda: cmd_start(cfg)),
        ("关闭模拟器", lambda: cmd_stop(cfg)),
        ("修复 ADB 连接（排查连不上）", lambda: cmd_adb_fix(cfg)),
        ("运行测试脚本（test · 重启设置）", lambda: cmd_test(cfg)),
    ]

    while True:
        print()
        print("=" * 52)
        print("  爆炒江湖 · 自动化")
        print("=" * 52)
        for i, (title, _) in enumerate(actions, 1):
            print(f"  {i}) {title}")
        print("  0) 退出")

        try:
            raw = input("\n请选择> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if raw in ("", "0", "q", "Q"):
            return 0
        if not raw.isdigit() or not 1 <= int(raw) <= len(actions):
            print("  无效选择，重新输入")
            continue

        title, fn = actions[int(raw) - 1]
        print(f"\n>>> {title}")
        try:
            code = fn()
        except KeyboardInterrupt:
            print("\n已中断")
            code = 0
        except Exception as e:  # 菜单不该被单个功能带崩
            print(f"执行失败: {e}")
            code = 1
        print(f"<<< 结束（返回码 {code}）")


# ---------------------------------------------------------------------- 入口
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="爆炒江湖自动化")
    ap.add_argument("--config", help="配置文件路径（默认项目根目录 config.yaml）")
    ap.add_argument("--gui", action="store_true", help="打开图形操作界面（双击运行时默认）")
    ap.add_argument("--menu", action="store_true", help="显示控制台交互菜单")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="环境自检")
    g.add_argument("--shot", action="store_true", help="截一张图")
    g.add_argument("--probe", action="store_true", help="截图 + 模板命中分数")
    g.add_argument("--start", action="store_true", help="启动模拟器")
    g.add_argument("--stop", action="store_true", help="关闭模拟器")
    g.add_argument("--adb-fix", action="store_true", help="重启 adb 服务并检查设备连接")
    g.add_argument("--run", action="store_true", help="直接运行脚本（不进菜单）")
    g.add_argument("--test", action="store_true", help="运行 test 专用脚本（重启设置）")
    g.add_argument("--label", nargs="?", const="", help="打开模板工作台（截图/多框/导出）")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config) if args.config else ROOT / "config.yaml"
    try:
        cfg = config_mod.load(cfg_path)
    except Exception as e:
        print(f"配置加载失败: {e}")
        return 2

    if args.check:
        return cmd_check(cfg)
    if args.shot:
        return cmd_shot(cfg)
    if args.probe:
        return cmd_probe(cfg)
    if args.start:
        return cmd_start(cfg)
    if args.stop:
        return cmd_stop(cfg)
    if args.adb_fix:
        return cmd_adb_fix(cfg)
    if args.run:
        return cmd_run(cfg)
    if args.test:
        return cmd_test(cfg)
    if args.label is not None:
        return cmd_label(cfg, args.label or None)
    if args.gui:
        return cmd_gui(cfg)
    if args.menu:
        return interactive(cfg)
    # 没带命令：默认打开图形界面；被无终端管道调用时直接跑调度器
    if sys.stdin is None or sys.stdin.isatty():
        return cmd_gui(cfg)
    return cmd_run(cfg)


if __name__ == "__main__":
    sys.exit(main())
