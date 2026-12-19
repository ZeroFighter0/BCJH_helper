"""时间调度器：读写 config/user.yaml 中各任务的下次执行时间及每日签到状态。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

TIME_FMT = "%Y-%m-%d %H:%M:%S"
DEFAULT_TIME = "2026-01-01 00:00:00"
TASKS = ("restart", "open", "explore", "daily_reward", "weekly_reward")
TZ_UTC8 = timezone(timedelta(hours=8))


def utc8_today_str(now: datetime | None = None) -> str:
    cur = (now or datetime.now()).astimezone() if (now is None or now.tzinfo is None) else now
    return cur.astimezone(TZ_UTC8).strftime("%Y-%m-%d")


def next_utc8_midnight_local(now: datetime | None = None) -> datetime:
    """返回次日 00:00:00 (UTC+8) 对应的本地时间（无 tzinfo）。"""
    cur = (now or datetime.now()).astimezone() if (now is None or now.tzinfo is None) else now
    cur_utc8 = cur.astimezone(TZ_UTC8)
    next_mid_utc8 = (cur_utc8 + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return next_mid_utc8.astimezone(cur.tzinfo).replace(tzinfo=None)


def next_utc8_monday_midnight_local(now: datetime | None = None) -> datetime:
    """返回下周一 00:00:00 (UTC+8) 对应的本地时间（无 tzinfo）。"""
    cur = (now or datetime.now()).astimezone() if (now is None or now.tzinfo is None) else now
    cur_utc8 = cur.astimezone(TZ_UTC8)
    days_ahead = 7 - cur_utc8.weekday()
    next_mon_utc8 = (cur_utc8 + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
    return next_mon_utc8.astimezone(cur.tzinfo).replace(tzinfo=None)


def ensure_schedule_file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        save_schedule(path, {t: DEFAULT_TIME for t in TASKS})
    return path


def _load_raw(path: Path) -> dict:
    ensure_schedule_file(path)
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_schedule(path: Path) -> dict[str, datetime]:
    raw = _load_raw(path)
    out: dict[str, datetime] = {}
    for task in TASKS:
        val = str(raw.get(task, DEFAULT_TIME)).strip()
        try:
            out[task] = datetime.strptime(val, TIME_FMT)
        except ValueError:
            out[task] = datetime.strptime(DEFAULT_TIME, TIME_FMT)
    return out


def save_schedule(path: Path, data: dict[str, str | datetime]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            existing = yaml.safe_load(f) or {}
    serialized: dict[str, object] = {}
    for task in TASKS:
        v = data.get(task, existing.get(task, DEFAULT_TIME))
        serialized[task] = v.strftime(TIME_FMT) if isinstance(v, datetime) else str(v)
    serialized["daily_gift_date"] = str(data.get("daily_gift_date", existing.get("daily_gift_date", "")))
    serialized["restart_interval_min"] = float(data.get("restart_interval_min", existing.get("restart_interval_min", 12)))
    serialized["restart_lead_min"] = float(data.get("restart_lead_min", existing.get("restart_lead_min", 2)))
    serialized["emulator_manager"] = str(data.get("emulator_manager", existing.get("emulator_manager", "")))
    serialized["emulator_adb"] = str(data.get("emulator_adb", existing.get("emulator_adb", "")))
    try:
        serialized["adb_port"] = int(data.get("adb_port", existing.get("adb_port", 0)) or 0)
    except (TypeError, ValueError):
        serialized["adb_port"] = 0
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(serialized, f, allow_unicode=True, sort_keys=False)


def load_restart_settings(path: Path) -> tuple[float, float]:
    """返回 (重启间隔分钟, 重启提前间隔分钟)，默认 (12, 2)。"""
    raw = _load_raw(path)
    try:
        interval_min = float(raw.get("restart_interval_min", 12))
    except (TypeError, ValueError):
        interval_min = 12.0
    try:
        lead_min = float(raw.get("restart_lead_min", 2))
    except (TypeError, ValueError):
        lead_min = 2.0
    return max(0.0, interval_min), max(0.0, lead_min)


def save_restart_settings(path: Path, interval_min: float, lead_min: float) -> None:
    sched = load_schedule(path)
    save_schedule(
        path,
        {
            **sched,
            "restart_interval_min": max(0.0, float(interval_min)),
            "restart_lead_min": max(0.0, float(lead_min)),
        },
    )


def load_emulator_settings(path: Path) -> dict[str, object]:
    """读取用户设定文件中的模拟器路径与 ADB 端口。"""
    raw = _load_raw(path)
    manager = str(raw.get("emulator_manager", "") or "").strip()
    adb = str(raw.get("emulator_adb", "") or "").strip()
    try:
        adb_port = int(raw.get("adb_port", 0) or 0)
    except (TypeError, ValueError):
        adb_port = 0
    return {
        "emulator_manager": manager,
        "emulator_adb": adb,
        "adb_port": max(0, adb_port),
    }


def save_emulator_settings(
    path: Path,
    manager: str | None = None,
    adb: str | None = None,
    adb_port: int | None = None,
) -> None:
    """将模拟器路径与 ADB 端口写入 config/user.yaml。"""
    sched = load_schedule(path)
    cur = load_emulator_settings(path)
    payload: dict[str, object] = {**sched, **cur}
    if manager is not None:
        payload["emulator_manager"] = str(manager).strip()
    if adb is not None:
        payload["emulator_adb"] = str(adb).strip()
    if adb_port is not None:
        payload["adb_port"] = max(0, int(adb_port))
    save_schedule(path, payload)


def update_next_run(path: Path, task: str, wait_seconds: int, now: datetime | None = None) -> datetime:
    cur = now or datetime.now()
    next_dt = cur + timedelta(seconds=max(0, int(wait_seconds)))
    if task == "restart":
        cap = next_utc8_midnight_local(cur)
        if next_dt > cap:
            next_dt = cap
    sched = load_schedule(path)
    sched[task] = next_dt
    save_schedule(path, sched)
    return next_dt


def set_next_utc8_midnight(path: Path, task: str, now: datetime | None = None) -> datetime:
    """将指定任务的下次执行时间设为次日 00:00:00 (UTC+8) 对应的本地时间。"""
    next_dt = next_utc8_midnight_local(now)
    sched = load_schedule(path)
    sched[task] = next_dt
    save_schedule(path, sched)
    return next_dt


def set_next_utc8_monday_midnight(path: Path, task: str, now: datetime | None = None) -> datetime:
    """将指定任务的下次执行时间设为下周一 00:00:00 (UTC+8) 对应的本地时间。"""
    next_dt = next_utc8_monday_midnight_local(now)
    sched = load_schedule(path)
    sched[task] = next_dt
    save_schedule(path, sched)
    return next_dt


def has_claimed_daily_gift(path: Path, now: datetime | None = None) -> bool:
    raw = _load_raw(path)
    return str(raw.get("daily_gift_date", "")).strip() == utc8_today_str(now)


def mark_daily_gift_claimed(path: Path, now: datetime | None = None) -> str:
    today = utc8_today_str(now)
    sched = load_schedule(path)
    save_schedule(path, {**sched, "daily_gift_date": today})
    return today
