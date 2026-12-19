"""ADB 控制：持久连接、截图、点击、应用启停。

截图有两条路径，实测（720×1280，本机 MuMu）：
    adb exec-out screencap   ~390 ms   2.5 fps   ← 默认
    adb shell   screencap    ~1020 ms  1.0 fps
    adb shell   screencap -p ~780 ms   1.3 fps

`adb shell` 会分配 pty，3.6 MB 裸数据过 pty 要 900 ms；`exec-out` 不分配 pty，
同样的数据只要 360 ms。PNG 虽然在模拟器内压到 1.1 MB，但编码吃的是模拟器 vCPU，
在这台机器上反而更慢。所以默认走 exec-out raw，失败再逐级回退。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_KEYCODES = {
    "back": 4,
    "home": 3,
    "enter": 66,
    "menu": 82,
    "power": 26,
}


class DeviceError(RuntimeError):
    pass


class Device:
    def __init__(self, serial: str, adb_path: str | Path | None = None, timeout: float = 20):
        self.serial = serial
        self.adb_path = Path(adb_path) if adb_path else None
        self.timeout = timeout
        self.log = logging.getLogger("bcjh.adb")
        self._client = None
        self._dev = None
        self.last_method = ""
        if self.adb_path:
            # 尽量早设置，adbutils 在首次使用时解析该环境变量
            os.environ.setdefault("ADBUTILS_ADB_PATH", str(self.adb_path))

    # ------------------------------------------------------------------ 连接
    def connect(self, retries: int = 3) -> "Device":
        """连接设备，失败时断开重连。

        `adb connect` 对已经存在的传输返回成功，但传输可能处于 offline 状态，
        这时必须先 `disconnect` 重建，否则会一直报 device offline。
        """
        if self.adb_path:
            os.environ["ADBUTILS_ADB_PATH"] = str(self.adb_path)

        # 服务没起来时（10061 连接被拒）adbutils 会直接抛错，先把 server 拉起来
        if self.state() != "device":
            self.ensure_transport()

        import adbutils

        self._client = adbutils.AdbClient(host="127.0.0.1", port=5037)
        last: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                self._client.connect(self.serial, timeout=10)
            except Exception as e:  # 已连接时也会抛，忽略
                self.log.debug("adb connect: %s", e)
            try:
                self._dev = self._client.device(serial=self.serial)
                self.shell("echo ok", timeout=5)
                self.log.info("ADB 已连接: %s", self.serial)
                return self
            except Exception as e:
                last = e
                self._dev = None
                self.log.debug("连接未就绪 (%d/%d): %s", attempt, retries, e)
                msg = str(e).lower()
                if "10061" in msg or "积极拒绝" in str(e) or "actively refused" in msg or "daemon" in msg:
                    self.start_server()
                    self.ensure_transport()
                else:
                    try:
                        self._client.disconnect(self.serial)
                    except Exception:
                        pass
                if attempt < retries:
                    time.sleep(1.5)
        raise DeviceError(f"ADB 连接失败({self.serial}): {last}")

    def _ensure(self) -> None:
        if self._dev is None:
            self.connect()

    def close(self) -> None:
        self._dev = None
        self._client = None

    # ------------------------------------------------------------------ 执行
    def shell(self, cmd: str | list, timeout: float | None = None) -> str:
        self._ensure()
        try:
            out = self._dev.shell(cmd, timeout=timeout or self.timeout)
        except Exception as e:
            raise DeviceError(f"adb shell 失败: {cmd!r} -> {e}") from e
        return out if isinstance(out, str) else out.decode("utf-8", "replace")

    def shell_bytes(self, cmd: str, timeout: float = 30) -> bytes:
        self._ensure()
        try:
            data = self._dev.shell(cmd, encoding=None, timeout=timeout)
        except Exception as e:
            raise DeviceError(f"adb shell 失败: {cmd!r} -> {e}") from e
        return bytes(data)

    # ------------------------------------------------------------------ 截图
    @property
    def adb_exe(self) -> str | None:
        """exec-out 需要可执行文件路径；找不到就回退到 shell 路径。"""
        if self.adb_path and self.adb_path.exists():
            return str(self.adb_path)
        return shutil.which("adb")

    def _server_listening(self, timeout: float = 0.3) -> bool:
        """快速探测 127.0.0.1:5037 是否有 adb server 监听，避免无谓触发 adb 隐式拉起。"""
        try:
            with socket.create_connection(("127.0.0.1", 5037), timeout=timeout):
                return True
        except OSError:
            return False

    def _adb_env(self) -> dict[str, str]:
        """为 adb 子进程提供独立可写的 TEMP/TMP，避免系统 Temp\\adb.log 被占用或无权限导致启动失败。"""
        env = dict(os.environ)
        adb_tmp = Path(__file__).resolve().parents[2] / "logs" / "adb_tmp"
        try:
            adb_tmp.mkdir(parents=True, exist_ok=True)
            env["TEMP"] = str(adb_tmp)
            env["TMP"] = str(adb_tmp)
        except Exception:
            pass
        return env

    def start_server(self, timeout: float = 20) -> bool:
        """显式拉起 adb server。使用无窗口新进程组与 DEVNULL，避免 pythonw 下管道卡死。"""
        if self._server_listening():
            return True
        exe = self.adb_exe
        if not exe:
            return False
        flags = _CREATE_NO_WINDOW
        if os.name == "nt":
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        env = self._adb_env()
        try:
            proc = subprocess.Popen(
                [exe, "start-server"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                env=env,
            )
        except Exception as e:
            self.log.warning("adb start-server 启动失败: %s", e)
            return False
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._server_listening(0.3):
                self.log.info("adb start-server: daemon started")
                return True
            rc = proc.poll()
            if rc is not None and rc != 0:
                self.log.warning("adb start-server 异常退出 (rc=%s)，尝试重启服务端", rc)
                break
            time.sleep(0.25)
        if not self._server_listening(0.3):
            self.log.warning("adb start-server 超时未监听 5037")
            return False
        return True

    def state(self, timeout: float = 5.0) -> str:
        """快速查传输状态：device / offline / daemon-down / error: xxx。

        先探测 5037 端口；若未监听直接返回 daemon-down，避免 `adb get-state` 隐式拉起服务时卡住管道。
        """
        exe = self.adb_exe
        if not exe:
            return "no-adb"
        if not self._server_listening():
            return "daemon-down"

        for _ in range(2):
            try:
                proc = subprocess.run(
                    [exe, "-s", self.serial, "get-state"],
                    capture_output=True, timeout=timeout,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except subprocess.TimeoutExpired:
                return "timeout"
            except Exception as e:
                return f"error:{e}"

            out = (proc.stdout or b"").decode("utf-8", "replace").strip()
            err = (proc.stderr or b"").decode("utf-8", "replace").strip()
            text = f"{out} {err}".strip()

            # adb 正在拉起服务，等它一下再问
            if "daemon not running" in text.lower():
                time.sleep(0.8)
                continue
            # 5037 上没人监听（Windows 10061 / 积极拒绝）：服务进程已经没了
            if ("cannot connect to daemon" in text.lower() or "10061" in text
                    or "积极拒绝" in text or "actively refused" in text.lower()):
                return "daemon-down"
            if out:
                return out
            return err.splitlines()[0] if err else "unknown"
        return "starting"

    def ensure_transport(self, timeout: float = 5.0) -> str:
        """确保设备是 device 状态；服务没起就拉起来，设备没连就 connect 一次。"""
        st = self.state(timeout)
        if st == "device":
            return st
        if st in ("daemon-down", "starting", "timeout") or "10061" in st or "积极拒绝" in st:
            self.start_server()
        exe = self.adb_exe
        if exe:
            try:
                subprocess.run([exe, "connect", self.serial], capture_output=True,
                               timeout=8, creationflags=_CREATE_NO_WINDOW)
            except Exception:
                pass
            st = self.state(timeout)
        return st

    def _execout(self, args: list[str], timeout: float = 12) -> bytes:
        exe = self.adb_exe
        if not exe:
            raise DeviceError("找不到 adb 可执行文件，无法 exec-out")
        proc = subprocess.run(
            [exe, "-s", self.serial, "exec-out", *args],
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            err = (proc.stderr or b"")[:200]
            raise DeviceError(f"exec-out 失败({proc.returncode}): {err!r}")
        return proc.stdout

    def screencap(self, method: str = "auto") -> np.ndarray:
        """返回 BGR ndarray。

        method:
            auto（默认） exec-out raw → shell raw → shell png，逐级回退
            execout      只用 exec-out raw（最快，约 390 ms）
            shell        只用 adb shell raw（约 1000 ms）
            png          只用 adb shell screencap -p（约 780 ms）
        """
        t0 = time.perf_counter()
        errors: list[str] = []

        if method in ("auto", "execout"):
            st = self.ensure_transport()
            if st != "device":
                if st == "daemon-down":
                    raise DeviceError(
                        "adb 服务没有在运行（127.0.0.1:5037 连接被拒绝 / 10061），"
                        "已尝试自动启动仍然失败。请手动执行：\n"
                        f'  "{self.adb_exe}" start-server'
                    )
                msg = f"ADB 传输不可用（state={st}，serial={self.serial}）"
                if "not found" in st or st in ("offline", "unauthorized", "unknown", "starting", "timeout"):
                    msg += "；模拟器可能重启或 adb 服务已退出，执行 BCJH.exe --start 后重试"
                raise DeviceError(msg)
            try:
                img = self._parse_raw(self._execout(["screencap"]))
                if img is not None:
                    return self._done(img, "execout", t0)
                errors.append("exec-out: 头部解析失败")
            except Exception as e:
                errors.append(f"exec-out: {e}")
                if method == "execout":
                    raise DeviceError(f"exec-out 截图失败: {e}") from None

        if method in ("auto", "shell"):
            try:
                img = self._parse_raw(self.shell_bytes("screencap", timeout=12))
                if img is not None:
                    return self._done(img, "shell", t0)
                errors.append("shell: 头部解析失败")
            except DeviceError as e:
                errors.append(f"shell: {e}")

        png = self.shell_bytes("screencap -p", timeout=15)
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise DeviceError(f"截图解码失败（{'；'.join(errors) or 'png'}）")
        return self._done(img, "png", t0)

    def _done(self, img: np.ndarray, how: str, t0: float) -> np.ndarray:
        self.last_method = how
        self.log.debug("截图 %s: %dx%d %.0f ms", how, img.shape[1], img.shape[0], (time.perf_counter() - t0) * 1000)
        return img

    @staticmethod
    def _parse_raw(data: bytes) -> np.ndarray | None:
        if not data or len(data) < 12:
            return None
        w = int.from_bytes(data[0:4], "little")
        h = int.from_bytes(data[4:8], "little")
        if not (0 < w <= 4096 and 0 < h <= 4096):
            return None
        for offset in (16, 12):  # 新系统 16 字节头（含 colorspace），旧系统 12 字节
            need = offset + w * h * 4
            if len(data) >= need:
                buf = np.frombuffer(data[offset:need], np.uint8).reshape(h, w, 4)
                return cv2.cvtColor(buf, cv2.COLOR_RGBA2BGR)
        return None

    # ------------------------------------------------------------------ 输入
    def tap(self, x: int, y: int, jitter: int = 0) -> None:
        if jitter:
            x += int(np.random.randint(-jitter, jitter + 1))
            y += int(np.random.randint(-jitter, jitter + 1))
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}")

    def key(self, name: str) -> None:
        code = _KEYCODES.get(name, name)
        self.shell(f"input keyevent {code}")

    # ------------------------------------------------------------------ 应用
    def app_current(self) -> str:
        try:
            info = self._dev.app_current()
            pkg = getattr(info, "package", None)
            if pkg:
                return str(pkg)
        except Exception:
            pass
        out = self.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'")
        m = re.search(r"([A-Za-z][\w.]*)/[\w.$]+", out)
        return m.group(1) if m else ""

    def start_app(self, package: str, activity: str = "") -> None:
        if activity:
            self.shell(f"am start -n {package}/{activity}")
        else:
            self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1")

    def stop_app(self, package: str) -> None:
        self.shell(f"am force-stop {package}")

    def pidof(self, package: str) -> int:
        out = self.shell(f"pidof {package}").strip()
        try:
            return int(out.split()[0])
        except (ValueError, IndexError):
            return 0

    def wait_app(self, package: str, timeout: float = 60) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.app_current() == package:
                return True
            time.sleep(1)
        return False

    # ------------------------------------------------------------------ 其他
    def boot_completed(self) -> bool:
        return self.shell("getprop sys.boot_completed").strip() == "1"

    def window_size(self) -> tuple[int, int]:
        out = self.shell("wm size")
        m = re.search(r"Override size:\s*(\d+)x(\d+)", out) or re.search(r"Physical size:\s*(\d+)x(\d+)", out)
        if not m:
            raise DeviceError(f"无法解析分辨率: {out!r}")
        return int(m.group(1)), int(m.group(2))
