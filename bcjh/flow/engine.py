"""主循环：准备设备 → 截图 → 弹窗 → 状态机 → 卡死检测。"""
from __future__ import annotations

import logging
import threading
import time

from ..config import Config
from ..device.adb import Device, DeviceError
from ..device.mumu import MuMu, MuMuError
from ..vision.matcher import Frame, Matcher, hamming, signature
from ..vision.ocr import Ocr
from . import states as _states  # noqa: F401  触发状态注册
from .context import Ctx
from .popup import PopupHandler
from .states import STATES, launch_and_verify_game


class Engine:
    def __init__(
        self,
        cfg: Config,
        mumu: MuMu,
        matcher: Matcher,
        ocr: Ocr,
        log: logging.Logger,
        start_state: str | None = None,
        test_mode: bool = False,
        stop_on_error: bool = True,
    ):
        self.cfg = cfg
        self.mumu = mumu
        self.matcher = matcher
        self.ocr = ocr
        self.log = log

        self.dev: Device | None = None
        self.ctx: Ctx | None = None
        self.popup = PopupHandler(cfg, matcher)
        self.state = str(start_state or cfg.loop.get("start_state", "unknown"))
        self.test_mode = bool(test_mode)
        self.stop_on_error = bool(stop_on_error)

        self._stop = False
        self._stop_event = threading.Event()
        self._sig: int | None = None
        self._sig_time = time.time()
        self._size_warned = False
        self._error_shots = 0
        self._no_match_count = 0
        self.no_match_restart_limit = int(cfg.loop.get("no_match_restart_count", 30))

    # ------------------------------------------------------------------ 准备
    def prepare(self) -> None:
        self.log.info("目标实例: %s", self.mumu.name or f"index={self.mumu.default_index}")

        if self.state in ("scheduler", "restart_setup"):
            # 调度器与重启设置由状态机自身按需启动模拟器与游戏，不在此提前拉起
            self.matcher.refresh(force=True)
            self.ctx = Ctx(self.cfg, None, self.mumu, self.matcher, self.ocr, self.log)
            self.ctx.engine = self
            self.ctx.test_mode = self.test_mode
            self.ctx.state = self.state
            self.ctx.data["standalone_restart"] = (self.state == "restart_setup")
            return

        if not self.mumu.is_running():
            self.mumu.start(silent=bool(self.cfg.emulator.get("silent_launch", True)))

        deadline = time.time() + float(self.cfg.emulator.boot_timeout)
        serial = None
        while time.time() < deadline:
            try:
                rec = self.mumu.info()
                if rec.get("is_android_started"):
                    serial = self.mumu.serial
                    if serial:
                        break
            except MuMuError as e:
                self.log.debug("查询实例状态: %s", e)
            time.sleep(2)
        if not serial:
            raise MuMuError("模拟器没有在超时内就绪（检查实例名/索引）")

        self.dev = Device(serial, self.cfg.adb)
        last_err: Exception | None = None
        for _ in range(5):
            try:
                if self.dev is not None:
                    self.dev.close()
                self.dev = Device(serial, self.cfg.adb)
                self.dev.connect()
                last_err = None
                break
            except Exception as e:
                last_err = e
                time.sleep(2)
        if last_err is not None:
            raise MuMuError(f"ADB 连接失败: {last_err}")
        if not self.dev.boot_completed():
            self.log.info("等待安卓开机完成…")
            self.mumu.wait_boot(self.dev.shell, timeout=float(self.cfg.emulator.boot_timeout))

        w, h = self.dev.window_size()
        if (w, h) != (int(self.cfg.screen.width), int(self.cfg.screen.height)):
            self.log.warning(
                "分辨率不一致：实际 %dx%d，配置 %dx%d。坐标和模板都会偏，请先统一。",
                w, h, self.cfg.screen.width, self.cfg.screen.height,
            )

        self.matcher.refresh(force=True)
        self.ctx = Ctx(self.cfg, self.dev, self.mumu, self.matcher, self.ocr, self.log)
        self.ctx.engine = self
        self.ctx.test_mode = self.test_mode
        self.ctx.state = self.state
        self.ctx.data["standalone_restart"] = (self.state == "restart_setup")
        self._ensure_game()
        if self.ctx.data.get("game_just_started") and self.state not in ("scheduler", "restart_setup"):
            self.log.info("游戏已启动，等待 20 秒后再开始截图检测「开始游戏」…")
            self.ctx.data["game_just_started"] = False
            self.wait_stop(20.0)
            self.state = "restart_wait_start_game"
            self.ctx.state = self.state

    def _ensure_game(self) -> None:
        pkg = str(self.cfg.game.package or "")
        if not pkg:
            self.log.warning("未配置 game.package：只控制模拟器，不检查游戏进程")
            return
        cur = self.dev.app_current()
        if cur == pkg:
            self.log.info("游戏已在前台: %s", pkg)
            return
        self.log.info("当前前台 %s，准备启动游戏 %s", cur or "?", pkg)
        ok = launch_and_verify_game(
            self.dev,
            self.mumu,
            pkg,
            str(self.cfg.game.activity or ""),
            self.wait_stop,
            self.log,
        )
        self.ctx.data["game_just_started"] = ok
        if not ok:
            self.log.error("多次启动游戏仍未进入前台，交由重启流程处理")
            self.state = "restart_setup"
            self.ctx.state = "restart_setup"

    # ------------------------------------------------------------------ 单步
    def capture(self) -> Frame:
        img = self.dev.screencap()
        frame = Frame(img)
        expect = (int(self.cfg.screen.width), int(self.cfg.screen.height))
        if frame.size != expect and not self._size_warned:
            self._size_warned = True
            self.log.error("截图尺寸 %dx%d 与配置 %dx%d 不一致", *frame.size, *expect)
        return frame

    def tick(self) -> None:
        if self.state in ("scheduler", "restart_setup"):
            self._no_match_count = 0
            handler = STATES[self.state]
            nxt = handler(self.ctx)
            if nxt and nxt != self.state:
                self.log.info("状态切换: %s -> %s", self.state, nxt)
                self.state = nxt
                self.ctx.state = nxt
                self._sig = None
            return

        if self.dev is None:
            self._reconnect()
        if self.dev is None:
            raise DeviceError("ADB 设备未就绪")
        frame = self.capture()
        self.ctx.screen = frame
        self.ctx.state = self.state
        self.ctx.acted = False
        self.matcher.matched_any = False
        self.matcher.refresh()

        if self.popup.handle(self.ctx):
            self._no_match_count = 0
            return

        cur_state = self.state
        handler = STATES.get(cur_state) or STATES["unknown"]
        nxt = handler(self.ctx)
        if nxt and nxt != cur_state:
            self.log.info("状态切换: %s -> %s", cur_state, nxt)
            self.state = nxt
            self.ctx.state = nxt
            self._sig = None  # 换状态重新计时
            self._no_match_count = 0
        else:
            if self.matcher.matched_any or self.ctx.acted:
                self._no_match_count = 0
            elif not self.ctx.idle:
                self._no_match_count += 1
                if self._no_match_count % 10 == 0:
                    self.log.warning(
                        "连续 %d/%d 次未匹配到任何模板（状态 %s）",
                        self._no_match_count,
                        self.no_match_restart_limit,
                        cur_state,
                    )
                if self._no_match_count >= self.no_match_restart_limit:
                    self.log.warning(
                        "连续 %d 次未匹配到任何模板，触发重启恢复流程",
                        self._no_match_count,
                    )
                    self._no_match_count = 0
                    self.state = "restart_setup"
                    self.ctx.state = "restart_setup"
                    self._sig = None
                    return

            if (
                self.test_mode
                and self.stop_on_error
                and not self.ctx.acted
                and not self.ctx.idle
                and cur_state not in ("scheduler", "open_wait_cook", "harvest_wait", "flow_done")
            ):
                self._save_error_shot(frame, f"未检测到任何点击目标（状态 {cur_state}）")

        self._check_stuck(frame)

    def _save_error_shot(self, frame: Frame, reason: str) -> None:
        import cv2

        err_dir = self.cfg.logs_dir / "errors"
        err_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%m%d%H%M%S")
        path = err_dir / f"{stamp}.png"
        idx = 1
        while path.exists():
            path = err_dir / f"{stamp}_{idx}.png"
            idx += 1
        cv2.imwrite(str(path), frame.bgr)
        self._error_shots += 1
        self.log.error("错误截图 (%d/2): %s -> %s", self._error_shots, reason, path)
        if self.test_mode and self._error_shots >= 2:
            self.log.error("test 模式错误截图已达 2 次，自动终止 test")
            self.stop()

    def _check_stuck(self, frame: Frame) -> None:
        if self.state in ("scheduler", "open_wait_cook", "harvest_wait"):
            self._sig = None
            return
        sig = signature(frame)
        if self._sig is None:
            self._sig, self._sig_time = sig, time.time()
            return
        limit = 60.0 if self.test_mode else float(self.cfg.loop.stuck_seconds)
        if hamming(sig, self._sig) <= 6:
            stuck = time.time() - self._sig_time
            if stuck >= limit:
                self.log.warning("画面已 %.0fs 未变化（状态 %s），可能卡住", stuck, self.state)
                if self.test_mode and self.stop_on_error:
                    self._save_error_shot(frame, f"画面超过 {limit:.0f}s 未变化（状态 {self.state}）")
                self._sig_time = time.time()  # 下个周期再提醒
        else:
            self._sig, self._sig_time = sig, time.time()

    # ------------------------------------------------------------------ 主循环
    def run(self) -> None:
        self.prepare()
        self.log.info("开始运行，初始状态 %s", self.state)
        while not self._stop:
            t0 = time.time()
            self.ctx.idle = False
            try:
                self.tick()
            except DeviceError as e:
                self.log.error("设备异常: %s", e)
                self._reconnect()
            except MuMuError as e:
                self.log.error("模拟器异常: %s", e)
                time.sleep(5)
            except KeyboardInterrupt:
                raise
            except Exception:
                self.log.exception("主循环异常")
                time.sleep(3)

            interval = float(self.cfg.loop.idle_interval if self.ctx.idle else self.cfg.loop.interval)
            self.wait_stop(max(0.1, interval - (time.time() - t0)))

    def _reconnect(self) -> None:
        try:
            if self.dev:
                self.dev.close()
            serial = self.mumu.serial
            if not serial:
                raise MuMuError("ADB 端口不可用")
            self.dev = Device(serial, self.cfg.adb)
            self.dev.connect()
            self.ctx.dev = self.dev
            self.log.info("ADB 已重连")
        except Exception as e:
            self.log.error("重连失败: %s", e)
            time.sleep(5)

    # ------------------------------------------------------------------ 恢复
    def wait_stop(self, seconds: float) -> bool:
        """可被 stop() 立即打断的等待；返回 True 表示已收到停止信号。"""
        return self._stop_event.wait(max(0.0, seconds))

    def stop(self) -> None:
        self._stop = True
        self._stop_event.set()

    def recover(self, level: str = "back") -> None:
        """逐级恢复：back < game < emulator。"""
        self.log.warning("执行恢复: %s", level)
        if level == "game":
            pkg = str(self.cfg.game.package or "")
            if pkg:
                self.dev.stop_app(pkg)
                time.sleep(2)
            self._ensure_game()
        elif level == "emulator":
            self.mumu.stop()
            self.prepare()
        else:
            self.dev.key("back")
