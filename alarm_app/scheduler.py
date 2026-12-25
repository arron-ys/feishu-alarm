#!/usr/bin/env python3
"""后台检查闹钟，到点后执行固定脚本。"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alarm_app.sequence import run_sequence, finish_verification  # noqa: E402
from alarm_app.run_log import RunLog, read_summary, recover_interrupted, redact, scheduled_id  # noqa: E402
from alarm_app.store import (  # noqa: E402
    DATA_DIR, HOLD_SECONDS, load_settings,
    format_time,
    load_alarms,
    load_state,
    python_weekday_to_alarm_day,
    save_alarms,
    save_state,
)

PID_FILE = DATA_DIR / "scheduler.pid"
LOG_FILE = ROOT / "logs" / "alarm-scheduler.log"
CHECK_SECONDS = 5


def log(message: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {redact(message)}"
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        print(line, file=sys.stderr, flush=True)


def write_pid() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")


def already_running() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return False
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def fire_key(alarm_id: str, now: datetime) -> str:
    return f"{alarm_id}:{now.strftime('%Y-%m-%d:%H:%M')}"


def due_alarms(now: datetime, alarms: list[dict]) -> list[dict]:
    today = python_weekday_to_alarm_day(now.weekday())
    due = []
    for alarm in alarms:
        if not alarm["enabled"]:
            continue
        if alarm["hour"] != now.hour or alarm["minute"] != now.minute:
            continue
        days = alarm["days"]
        if not days and alarm.get("once_at") and alarm["once_at"] != now.isoformat(timespec="minutes"):
            continue
        if days and today not in days:
            continue
        due.append(alarm)
    return due


def is_current(expected, slot):
    return any(a["id"] == expected["id"] and a["days"] == expected["days"]
               for a in due_alarms(slot, load_alarms()))


def finish_once(expected, outcome):
    if expected["days"]:
        return
    alarms = load_alarms()
    for item in alarms:
        if (item["id"] == expected["id"] and item["enabled"] and not item["days"]
                and item.get("once_at") == expected.get("once_at")):
            item.update(enabled=False, once_result=outcome)
            save_alarms(alarms)
            return


def expire_once(state, alarms, now):
    for alarm in alarms:
        if not alarm["enabled"] or alarm["days"] or not alarm.get("once_at"):
            continue
        slot = datetime.fromisoformat(alarm["once_at"])
        if slot >= now.replace(second=0, microsecond=0):
            continue
        if not is_current(alarm, slot):
            continue
        mark_untriggered(state, alarm, slot, (state.get("observed_schedule") or {}).get("checked_at", "未知"), now)
        record = read_summary(scheduled_id(alarm["id"], slot))
        finish_once(alarm, record.get("status", "missed"))


def subscribed_slots(alarms):
    return {alarm["id"]: [alarm["hour"], alarm["minute"], alarm["days"]] for alarm in alarms if alarm["enabled"]}


def record_missed(state, now, alarms):
    observation = state.get("observed_schedule") or {}
    try:
        previous = datetime.fromisoformat(observation["checked_at"])
    except (KeyError, TypeError, ValueError):
        return
    start = max(previous.replace(second=0, microsecond=0), now.replace(second=0, microsecond=0) - timedelta(days=7))
    stop = now.replace(second=0, microsecond=0)
    if start >= stop:
        return

    slots = subscribed_slots(alarms)
    for alarm in alarms:
        alarm_id = alarm["id"]
        if alarm.get("once_at"):
            continue  # handled by expire_once even without a previous checkpoint
        if alarm_id not in slots or slots[alarm_id] != observation.get("slots", {}).get(alarm_id):
            continue
        slot = start.replace(hour=alarm["hour"], minute=alarm["minute"], second=0, microsecond=0)
        if slot < start:
            slot += timedelta(days=1)
        while slot < stop:
            days = alarm["days"]
            if not days or python_weekday_to_alarm_day(slot.weekday()) in days:
                mark_untriggered(state, alarm, slot, previous, now)
            slot += timedelta(days=1)


def mark_untriggered(state, alarm, slot, previous, now):
    run_id = scheduled_id(alarm["id"], slot)
    # Keep legacy scheduler records authoritative where present after upgrade.
    if fire_key(alarm["id"], slot) in state.get("fired", {}) or read_summary(run_id):
        return
    with RunLog(alarm["label"], "scheduled", scheduled_at=slot, run_id=run_id) as journal:
        if journal.duplicate:
            return
        journal.event("dispatch", "missed", "missed",
                      f"没有该时刻的触发记录。上次调度检查 {previous}，本次检查 {now}。原因未确认。",
                      "在计划分钟内触发")
        if os.environ.get("FEISHU_ALARM_DRY_RUN") != "1":
            settings = load_settings()
            journal.summary.update(email_enabled=settings["email_enabled"])
            finish_verification(journal, alarm["label"], settings, "missed", None)
        journal.finish("missed")
        status = "诊断日志未保存" if journal.logging_error else "未触发，原因未确认"
        log(f"{status}: {slot} {alarm['label']} run_id={run_id}")


def tick() -> None:
    now = datetime.now()
    state = load_state()
    alarms = load_alarms()
    expire_once(state, alarms, now)
    record_missed(state, now, alarms)
    state["observed_schedule"] = {"checked_at": now.isoformat(sep=" "), "slots": subscribed_slots(alarms)}
    try:
        save_state(state)
    except OSError as exc:
        log(f"排程检查点未保存: {exc}")
    fired = state.get("fired") or {}
    # 只保留当天记录，避免文件无限增大。
    today_prefix = now.strftime("%Y-%m-%d")
    fired = {key: value for key, value in fired.items() if today_prefix in key}

    for alarm in due_alarms(now, alarms):
        key = fire_key(alarm["id"], now)
        if key in fired or not is_current(alarm, now):
            continue
        slot = now.replace(second=0, microsecond=0)
        run_id = scheduled_id(alarm["id"], slot)
        existing = read_summary(run_id)
        if existing:
            if existing["status"] != "running":
                finish_once(alarm, existing["status"])
            continue
        result = run_sequence(HOLD_SECONDS, alarm["label"], wait_for_phone=True, scheduled_at=slot, run_id=run_id,
                              before_start=lambda: is_current(alarm, slot),
                              on_dispatch=lambda key: log(f"到点执行: {slot} {alarm['label']} run_id={key}"))
        if result is None:
            continue
        finish_once(alarm, "ok" if result.ok else "failed")
        summary = result.summary(alarm["label"])
        fired[key] = {**summary, "time": format_time(alarm)}
        state["fired"] = fired
        state["last_result"] = {
            **summary,
            "time": format_time(alarm),
            "detail": result.detail[-500:],
        }
        save_state(state)
        if result.ok:
            status = f"手机动作完成，{result.verification_error}" if result.verification_error else "执行成功"
            log(f"{status}: {alarm['label']} run_id={run_id}")
        else:
            log(f"执行失败: {alarm['label']} run_id={run_id} {result.detail[-200:]}")
        if result.logging_error:
            log(f"诊断日志未完整保存: run_id={run_id}")

    state["fired"] = fired
    save_state(state)


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if already_running():
        log("后台定时已在运行，本次退出")
        return 0
    write_pid()
    log("后台定时已启动")
    next_recovery = 0
    try:
        while True:
            if time.monotonic() >= next_recovery:
                try:
                    recover_interrupted()
                except OSError as exc:
                    log(f"恢复运行记录失败: {exc}")
                next_recovery = time.monotonic() + 30
            try:
                tick()
            except Exception as exc:  # noqa: BLE001
                log(f"检查闹钟时出错: {exc}")
            time.sleep(CHECK_SECONDS)
    finally:
        if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink()
        log("后台定时已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
