#!/usr/bin/env python3
"""闹钟数据的读写。"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HOLD_SECONDS = 30
DATA_DIR = ROOT / "data"
ALARMS_FILE = DATA_DIR / "alarms.json"
STATE_FILE = DATA_DIR / "scheduler-state.json"
MANUAL_RESULT_NAME = "manual-result.json"
SETTINGS_FILE = DATA_DIR / "settings.json"

DAY_LABELS = {
    1: "一",
    2: "二",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
    7: "日",
}


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, payload: Any) -> None:
    ensure_data_dir()
    fd, tmp_name = tempfile.mkstemp(prefix=path.name, dir=str(DATA_DIR))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def default_alarm() -> dict[str, Any]:
    now = datetime.now() + timedelta(minutes=2)
    return {
        "id": uuid.uuid4().hex,
        "hour": now.hour,
        "minute": now.minute,
        "days": [],
        "enabled": True,
        "label": "打开飞书",
        "wait_seconds": HOLD_SECONDS,
    }


def once_slot(hour, minute, now=None):
    now = now or datetime.now()
    point = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return point if point > now else point + timedelta(days=1)


def normalize_alarm(raw: dict[str, Any]) -> dict[str, Any]:
    days = []
    for day in raw.get("days") or []:
        value = int(day)
        if 1 <= value <= 7 and value not in days:
            days.append(value)
    days.sort()
    hour = max(0, min(23, int(raw.get("hour", 9))))
    minute = max(0, min(59, int(raw.get("minute", 0))))
    scheduled = None
    if not days:
        try:
            scheduled = datetime.fromisoformat(raw.get("once_at") or "")
        except (TypeError, ValueError):
            pass
        if not scheduled or (scheduled.hour, scheduled.minute) != (hour, minute):
            scheduled = once_slot(hour, minute)
    label = str(raw.get("label") or "打开飞书").strip() or "打开飞书"
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex),
        "hour": hour,
        "minute": minute,
        "days": days,
        "enabled": bool(raw.get("enabled", True)),
        "label": label,
        "wait_seconds": HOLD_SECONDS,
        "once_at": scheduled.isoformat(timespec="minutes") if scheduled else None,
        "once_result": raw.get("once_result") if scheduled else None,
    }


def load_alarms() -> list[dict[str, Any]]:
    ensure_data_dir()
    if not ALARMS_FILE.exists():
        return []
    try:
        payload = json.loads(ALARMS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(payload, list):
        return []
    alarms = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        if not item.get("days") and not item.get("once_at"):
            # A legacy appointment must not silently roll over on every read.
            saved = datetime.fromtimestamp(ALARMS_FILE.stat().st_mtime)
            item["once_at"] = once_slot(int(item["hour"]), int(item["minute"]), saved).isoformat()
        alarms.append(normalize_alarm(item))
    alarms.sort(key=lambda item: (item["hour"], item["minute"], item["label"]))
    return alarms


def save_alarms(alarms: list[dict[str, Any]]) -> None:
    cleaned = [normalize_alarm(item) for item in alarms]
    cleaned.sort(key=lambda item: (item["hour"], item["minute"], item["label"]))
    _atomic_write(ALARMS_FILE, cleaned)


def load_state() -> dict[str, Any]:
    ensure_data_dir()
    if not STATE_FILE.exists():
        return {"fired": {}, "last_result": None}
    try:
        payload = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"fired": {}, "last_result": None}
    if not isinstance(payload, dict):
        return {"fired": {}, "last_result": None}
    payload.setdefault("fired", {})
    payload.setdefault("last_result", None)
    return payload


def save_state(state: dict[str, Any]) -> None:
    _atomic_write(STATE_FILE, state)


def save_manual_result(result: dict[str, Any]) -> None:
    _atomic_write(DATA_DIR / MANUAL_RESULT_NAME, result)


def load_latest_result() -> dict[str, Any]:
    scheduled = load_state().get("last_result") or {}
    try:
        manual = json.loads((DATA_DIR / MANUAL_RESULT_NAME).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return scheduled
    if not isinstance(manual, dict):
        return scheduled
    return max((scheduled, manual), key=lambda result: str(result.get("finished_at") or ""))


def default_settings() -> dict[str, Any]:
    return {
        "debug_screenshots": True,
        "email_enabled": False,
        "email_to": "",
    }


def load_settings() -> dict[str, Any]:
    ensure_data_dir()
    settings = default_settings()
    if not SETTINGS_FILE.exists():
        save_settings(settings)
        return settings
    try:
        payload = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if isinstance(payload, dict) and "debug_screenshots" in payload:
        settings["debug_screenshots"] = bool(payload["debug_screenshots"])
    if isinstance(payload, dict) and "email_enabled" in payload:
        settings["email_enabled"] = bool(payload["email_enabled"])
    if isinstance(payload, dict) and payload.get("email_to"):
        settings["email_to"] = str(payload["email_to"]).strip()
    return settings


def save_settings(settings: dict[str, Any]) -> None:
    payload = default_settings()
    payload["debug_screenshots"] = bool(settings.get("debug_screenshots", True))
    payload["email_enabled"] = bool(settings.get("email_enabled", False))
    payload["email_to"] = str(settings.get("email_to") or "").strip()
    _atomic_write(SETTINGS_FILE, payload)


def format_time(alarm: dict[str, Any]) -> str:
    return f"{alarm['hour']:02d}:{alarm['minute']:02d}"


def format_days(days: list[int]) -> str:
    if not days:
        return "仅一次"
    if days == [1, 2, 3, 4, 5, 6, 7]:
        return "每天"
    if days == [1, 2, 3, 4, 5]:
        return "工作日"
    if days == [6, 7]:
        return "周末"
    return "每周" + "、".join(DAY_LABELS[day] for day in days)


def python_weekday_to_alarm_day(weekday: int) -> int:
    """Python Monday=0 ... Sunday=6 转成 1=周一 ... 7=周日。"""
    return weekday + 1


def next_fire_at(alarm: dict[str, Any], now: datetime | None = None) -> datetime | None:
    if not alarm.get("enabled"):
        return None
    now = now or datetime.now()
    candidate = now.replace(hour=alarm["hour"], minute=alarm["minute"], second=0, microsecond=0)
    days = alarm.get("days") or []
    if not days:
        if alarm.get("once_at"):
            appointment = datetime.fromisoformat(alarm["once_at"])
            return appointment if appointment >= now.replace(second=0, microsecond=0) else None
        return once_slot(alarm["hour"], alarm["minute"], now)
    for offset in range(0, 8):
        point = candidate + timedelta(days=offset)
        if offset == 0 and point <= now:
            continue
        if python_weekday_to_alarm_day(point.weekday()) in days:
            return point
    return None


def next_enabled_alarm(alarms: list[dict[str, Any]], now: datetime | None = None) -> tuple[dict[str, Any], datetime] | None:
    now = now or datetime.now()
    upcoming: list[tuple[datetime, dict[str, Any]]] = []
    for alarm in alarms:
        fire_at = next_fire_at(alarm, now)
        if fire_at is not None:
            upcoming.append((fire_at, alarm))
    if not upcoming:
        return None
    upcoming.sort(key=lambda item: item[0])
    fire_at, alarm = upcoming[0]
    return alarm, fire_at


def clone_alarm(alarm: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(alarm)
