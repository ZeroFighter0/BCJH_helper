"""MuMuManager 封装：实例发现、启停、应用启停。

注意：不要硬编码 ADB 端口。MuMu 每个实例端口不同，重启后也可能变化，
每次操作前用 `info -v all` 重新解析。
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class MuMuError(RuntimeError):
    pass


def _find_mumu_binaries_near(exe_path: Path) -> tuple[Path | None, Path | None]:
    """从已知 MuMu 可执行文件路径向上查找 MuMuManager.exe 与 adb.exe。"""
    cur = exe_path.parent
    mgr: Path | None = None
    for _ in range(4):
        mgr_candidates = (
            cur / "nx_main" / "MuMuManager.exe",
            cur / "shell" / "MuMuManager.exe",
            cur / "MuMuManager.exe",
        )
        mgr = next((p for p in mgr_candidates if p.exists()), None)
        if mgr is not None:
            break
        if cur.parent == cur:
            break
        cur = cur.parent
    if mgr is None:
        return None, None

    root = mgr.parent.parent if mgr.parent.name.lower() in ("nx_main", "shell") else mgr.parent
    adb_candidates = (
        root / "shell" / "adb.exe",
        root / "nx_main" / "adb.exe",
        mgr.parent / "adb.exe",
        root / "adb.exe",
    )
    adb = next((p for p in adb_candidates if p.exists()), None)
    return mgr, adb


def detect_running_mumus() -> list[dict[str, object]]:
    """自动检测所有正在运行的 MuMu 模拟器实例及其路径与 ADB 端口。"""
    candidate_exes: list[Path] = []
    if os.name == "nt":
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'MuMu|Nemu' -and $_.ExecutablePath } | Select-Object -ExpandProperty ExecutablePath -Unique",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=_CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                for line in (proc.stdout or "").splitlines():
                    p = line.strip()
                    if p:
                        candidate_exes.append(Path(p))
        except Exception:
            pass

        # 常见安装目录兜底
        for drive in ("C:", "D:", "E:", "F:"):
            for rel in (
                "Program Files/Netease/MuMuPlayer-12.0/nx_main/MuMuManager.exe",
                "Program Files/Netease/MuMuPlayerGlobal-12.0/nx_main/MuMuManager.exe",
                "Games/MuMuPlayer-12.0/nx_main/MuMuManager.exe",
                "MuMuPlayer-12.0/nx_main/MuMuManager.exe",
            ):
                p = Path(f"{drive}/{rel}")
                if p.exists():
                    candidate_exes.append(p)

    results: list[dict[str, object]] = []
    seen_mgrs: set[str] = set()
    for exe in candidate_exes:
        mgr, adb = _find_mumu_binaries_near(exe)
        if mgr is None:
            continue
        key = str(mgr).lower()
        if key in seen_mgrs:
            continue
        seen_mgrs.add(key)

        try:
            probe = MuMu(mgr, adb)
            all_info = probe.info_all()
        except Exception:
            continue

        for rec in all_info.values():
            if rec.get("is_process_started") and rec.get("adb_port"):
                results.append(
                    {
                        "manager": str(mgr),
                        "adb": str(adb) if adb else "",
                        "adb_port": int(rec.get("adb_port") or 0),
                        "instance_name": str(rec.get("name") or ""),
                        "instance_index": int(rec.get("index") or 0),
                    }
                )
    return results


def detect_running_mumu() -> dict[str, object] | None:
    """自动检测单个正在运行的 MuMu 模拟器路径与 ADB 端口。"""
    found = detect_running_mumus()
    return found[0] if found else None


class MuMu:
    def __init__(
        self,
        manager: str | Path,
        adb_path: str | Path | None = None,
        name: str | None = None,
        index: int = 0,
        adb_port: int | None = None,
    ):
        self.manager = Path(manager)
        self.adb_path = Path(adb_path) if adb_path else None
        self.name = (name or "").strip() or None
        self.default_index = int(index)
        self.adb_port = int(adb_port) if adb_port and int(adb_port) > 0 else None
        self.log = logging.getLogger("bcjh.mumu")

    # ------------------------------------------------------------------ 基础
    def _run(self, *args: object, timeout: float = 60) -> str:
        if not self.manager.exists():
            raise MuMuError(f"MuMuManager 不存在: {self.manager}")
        cmd = [str(self.manager), *(str(a) for a in args)]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            raise MuMuError(f"MuMuManager 超时({timeout}s): {' '.join(cmd)}") from None
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise MuMuError(f"MuMuManager 失败({proc.returncode}): {detail}")
        return proc.stdout or ""

    # ------------------------------------------------------------------ 查询
    def info_all(self) -> dict[str, dict]:
        out = self._run("info", "-v", "all", timeout=20)
        text = out[out.find("{"):] if "{" in out else out
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise MuMuError(f"无法解析 MuMuManager 输出: {out[:200]!r}") from e

        if isinstance(data, dict) and "index" in data:
            return {str(data["index"]): data}
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
        raise MuMuError(f"意外的 MuMuManager 输出: {out[:200]!r}")

    def info(self) -> dict:
        """按名字优先、索引兜底，返回目标实例信息。"""
        all_info = self.info_all()
        if self.name:
            for rec in all_info.values():
                if rec.get("name") == self.name:
                    return rec
            self.log.warning("找不到名为 %r 的实例，回退到 index=%s（用 --check 看当前实例名）",
                             self.name, self.default_index)
        key = str(self.default_index)
        if key in all_info:
            return all_info[key]
        if len(all_info) == 1:
            return next(iter(all_info.values()))
        names = ", ".join(f"{k}:{v.get('name')}" for k, v in all_info.items())
        raise MuMuError(f"找不到实例 name={self.name!r} index={self.default_index}；现有: {names}")

    @property
    def index(self) -> str:
        return str(self.info().get("index", self.default_index))

    @property
    def serial(self) -> str | None:
        """安卓已启动时返回 127.0.0.1:端口；若用户指定了 adb_port 则优先使用。"""
        if self.adb_port:
            return f"127.0.0.1:{self.adb_port}"
        rec = self.info()
        host, port = rec.get("adb_host_ip"), rec.get("adb_port")
        return f"{host}:{port}" if host and port else None

    def is_running(self) -> bool:
        if not self.manager.exists() and self.adb_port:
            try:
                with socket.create_connection(("127.0.0.1", self.adb_port), timeout=0.5):
                    return True
            except OSError:
                return False
        return bool(self.info().get("is_process_started"))

    def is_android_started(self) -> bool:
        return bool(self.info().get("is_android_started"))

    def state_text(self) -> str:
        rec = self.info()
        if not rec.get("is_process_started"):
            return "未启动"
        if not rec.get("is_android_started"):
            return f"启动中({rec.get('player_state', '?')})"
        return "已启动"

    # ------------------------------------------------------------------ 启停
    def minimize_window(self) -> bool:
        """将模拟器主窗口最小化到任务栏（不从任务栏隐藏）。"""
        if sys.platform != "win32":
            return False
        try:
            rec = self.info()
            raw = str(rec.get("main_wnd") or "").strip()
            if not raw or raw in ("0", "0x0"):
                return False
            hwnd = int(raw, 16)
            if not hwnd:
                return False
            user32 = ctypes.windll.user32
            if not user32.IsIconic(hwnd):
                user32.ShowWindowAsync(hwnd, 6)  # SW_MINIMIZE: 最小化并保留在任务栏
            return True
        except Exception as e:
            self.log.debug("最小化模拟器窗口失败: %s", e)
            return False

    def _watch_minimize(self, duration: float = 20.0) -> None:
        """启动初期轮询主窗口句柄并保持最小化到任务栏，防止开机阶段弹到前台。"""
        deadline = time.time() + duration
        while time.time() < deadline:
            self.minimize_window()
            time.sleep(0.5)

    def start(self, silent: bool = True) -> None:
        idx = self.index
        self.log.info("启动模拟器实例 %s%s", idx, "（静默后台）" if silent else "")
        self._run("control", "-v", idx, "launch", timeout=60)
        if silent:
            threading.Thread(target=self._watch_minimize, daemon=True).start()

    def wait_boot(self, shell: Callable[[str], str], timeout: float = 180) -> bool:
        """等待安卓启动完成。shell 为 ADB 执行函数。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                rec = self.info()
                if rec.get("is_android_started") and shell("getprop sys.boot_completed").strip() == "1":
                    self.log.info("安卓已启动完成")
                    return True
            except Exception:
                pass
            time.sleep(2)
        self.log.error("等待安卓启动超时(%ss)", timeout)
        return False

    def stop(self, timeout: float = 60) -> bool:
        rec = self.info()
        idx = str(rec.get("index", self.default_index))
        pid = rec.get("pid")
        self.log.info("关闭模拟器实例 %s", idx)
        try:
            self._run("control", "-v", idx, "shutdown", timeout=60)
        except MuMuError as e:
            self.log.warning("shutdown 失败: %s", e)

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if not self.is_running():
                    self.log.info("模拟器已关闭")
                    return True
            except Exception:
                pass
            time.sleep(1)

        if pid:
            self.log.warning("shutdown 超时，强制结束 PID %s", pid)
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                creationflags=_CREATE_NO_WINDOW,
            )
            time.sleep(2)
        return not self.is_running()

    # ------------------------------------------------------------------ 应用
    def launch_app(self, package: str) -> None:
        self._run("control", "-v", self.index, "app", "launch", "-pkg", package, timeout=60)

    def close_app(self, package: str) -> None:
        self._run("control", "-v", self.index, "app", "close", "-pkg", package, timeout=60)

    def app_state(self, package: str) -> str:
        """running / stopped / not_installed"""
        out = self._run("control", "-v", self.index, "app", "info", "-pkg", package, timeout=30)
        text = out[out.find("{"):] if "{" in out else out
        try:
            return str(json.loads(text).get("state", "unknown"))
        except json.JSONDecodeError:
            return "unknown"
