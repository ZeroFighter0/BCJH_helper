"""配置读取：支持 cfg.emulator.instance.name 这种属性访问。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class ConfigError(RuntimeError):
    pass


class Node:
    """把嵌套 dict 包一层，支持点号属性访问。"""

    __slots__ = ("_data",)

    def __init__(self, data: dict):
        object.__setattr__(self, "_data", data)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            value = self._data[name]
        except KeyError:
            raise AttributeError(f"配置项不存在: {name}") from None
        return Node(value) if isinstance(value, dict) else value

    def get(self, name: str, default: Any = None) -> Any:
        value = self._data.get(name, default)
        return Node(value) if isinstance(value, dict) else value

    def __getitem__(self, name: str) -> Any:
        return getattr(self, name)

    def __contains__(self, name: str) -> bool:
        return name in self._data

    def to_dict(self) -> dict:
        return self._data

    def __repr__(self) -> str:
        return f"Node({self._data!r})"


class Config(Node):
    def __init__(self, data: dict, path: Path):
        super().__init__(data)
        self.path = Path(path).resolve()
        self.root = self.path.parent

    # ---- 派生路径 ----
    def _user_settings(self) -> dict:
        p = self.root / "config" / "user.yaml"
        if not p.exists():
            return {}
        try:
            with p.open(encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @property
    def manager(self) -> Path:
        u = str(self._user_settings().get("emulator_manager", "") or "").strip()
        if u:
            p = self._resolve(u)
            if p.exists():
                return p
        return self._resolve(self.emulator.manager)

    @property
    def adb(self) -> Path:
        u = str(self._user_settings().get("emulator_adb", "") or "").strip()
        if u:
            p = self._resolve(u)
            if p.exists():
                return p
        return self._resolve(self.emulator.adb)

    @property
    def adb_port(self) -> int:
        try:
            return max(0, int(self._user_settings().get("adb_port", 0) or 0))
        except (TypeError, ValueError):
            return 0

    def _resolve(self, p: str | Path) -> Path:
        path = Path(p)
        return path if path.is_absolute() else (self.root / path)

    @property
    def templates_dir(self) -> Path:
        return self.root / "templates"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def shots_dir(self) -> Path:
        return self.logs_dir / "shots"


def load(path: str | Path = "config.yaml") -> Config:
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists():
        raise ConfigError(f"找不到配置文件: {p}")
    with p.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ConfigError("config.yaml 顶层必须是字典")
    return Config(data, p)


def validate(cfg: Config) -> list[str]:
    """返回警告列表，不抛异常；致命问题由调用方判断。"""
    warns: list[str] = []
    if not cfg.manager.exists():
        warns.append(f"MuMuManager 不存在: {cfg.manager}")
    if not cfg.adb.exists():
        warns.append(f"adb 不存在: {cfg.adb}")
    if cfg.screen.width <= 0 or cfg.screen.height <= 0:
        warns.append("screen 宽高必须为正数")
    if not cfg.game.package:
        warns.append("game.package 为空：只能控制模拟器，不能判断/启动游戏")
    return warns
