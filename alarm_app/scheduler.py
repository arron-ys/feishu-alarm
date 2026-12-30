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

from alarm_app import background, store
from alarm_app.runtime import WINDOWS, acquire
from alarm_app.sequence import run_sequence, finish_verification  # noqa: E402
from alarm_app.run_log import RunLog, read_summary, recover_interrupted, redact, scheduled_id  # noqa: E402
from alarm_app.store import (  # noqa: E402
    DATA_DIR, HOLD_SECONDS, alarm_range, load_settings,
    format_time,
    load_alarms,
    load_state,
    occurrences,
    save_alarms,
    save_state,
)

PID_FILE = DATA_DIR / "scheduler.pid"
LOG_FILE = store.ROOT / "logs" / "alarm-scheduler.log"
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


def fire_key(alarm_id: str, now: datetime) -> str:
    return f"{alarm_id}:{now.strftime('%Y-%m-%d:%H:%M')}"


def is_current(expected, slot):
    for alarm in load_alarms():
        if alarm["id"] != expected["id"] or not alarm["enabled"] or alarm["days"] != expected["days"]:
            continue
        if (alarm["hour"], alarm["minute"]) != (slot.hour, slot.minute):
            return False
        if alarm["days"]:
            return slot.isoweekday() in alarm["days"] and alarm_range(alarm) == alarm_range(expected)
        return alarm.get("once_at") == slot.isoformat(timespec="minutes")
    return False


def finish_once(expected, outcome):
    if expected["days"]:
        return
    alarms = load_alarms(strict=True)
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
    return {a["id"]: [a["hour"], a["minute"], a["days"], alarm_range(a) if a["days"] else 0]
            for a in alarms if a["enabled"]}


def checkpoint(state):
    try:
        return datetime.fromisoformat(state["observed_schedule"]["checked_at"])
    except (KeyError, TypeError, ValueError):
        return None


def expires(plan):
    if not plan.minutes:
        return plan.planned + timedelta(minutes=1)
    # An early draw must expire before the original minute starts.
    deadline = plan.original + timedelta(minutes=plan.minutes, seconds=1)
    if plan.planned < plan.original + timedelta(minutes=1):
        deadline = plan.original
    return min(plan.planned + timedelta(seconds=CHECK_SECONDS + 1), deadline)


def can_start(plan):
    if WINDOWS and background.paused():
        return False
    if plan.alarm["days"] and plan.minutes != alarm_range(plan.alarm):
        return False
    if not is_current(plan.alarm, plan.original):
        return False
    # The phone lock may have become available inside the excluded minute.
    if plan.minutes and plan.original <= datetime.now() < plan.original + timedelta(minutes=1):
        log(f"跳过原定分钟内的启动: 计划={plan.planned} 原定={plan.original}")
        return False
    return True


def record_missed(state, now, alarms, plans=None):
    previous = checkpoint(state)
    if not previous:
        return
    start = max(previous - timedelta(minutes=1), now - timedelta(days=7))
    if plans is None:
        plans = occurrences(alarms, now, since=start)
    slots = subscribed_slots(alarms)
    observed = state["observed_schedule"].get("slots", {})
    for plan in plans:
        alarm = plan.alarm
        if alarm.get("once_at") or plan.planned < start:
            continue
        if not previous < expires(plan) <= now:
            continue
        current = slots.get(alarm["id"])
        previous_slot = observed.get(alarm["id"])
        # Older checkpoints predate per-alarm ranges.
        if not current or previous_slot not in (current, current[:3]):
            continue
        if alarm["days"] and current[3] != plan.minutes:
            continue
        mark_untriggered(state, alarm, plan.original, previous, now, plan.planned, plan.minutes)


def mark_untriggered(state, alarm, slot, previous, now, planned=None, minutes=0):
    planned = planned or slot
    run_id = scheduled_id(alarm["id"], slot)
    # Keep legacy scheduler records authoritative where present after upgrade.
    if fire_key(alarm["id"], slot) in state.get("fired", {}) or read_summary(run_id):
        return
    with RunLog(alarm["label"], "scheduled", scheduled_at=planned, run_id=run_id,
                original_at=slot, float_minutes=minutes) as journal:
        if journal.duplicate:
            return
        journal.event("dispatch", "missed", "missed",
                      f"没有该时刻的触发记录。上次调度检查 {previous}，本次检查 {now}。原因未确认。",
                      "按计划时间触发")
        if os.environ.get("FEISHU_ALARM_DRY_RUN") != "1":
            settings = load_settings()
            journal.summary.update(email_enabled=settings["email_enabled"])
            finish_verification(journal, alarm["label"], settings, "missed", None)
        journal.finish("missed")
        status = "诊断日志未保存" if journal.logging_error else "未触发，原因未确认"
        log(f"{status}: {planned} 原定={slot} {alarm['label']} run_id={run_id}")


def tick() -> datetime | None:
    now = datetime.now()
    state = load_state()
    alarms = load_alarms(strict=True)
    expire_once(state, alarms, now)
    plans = occurrences(alarms, now, since=checkpoint(state))
    record_missed(state, now, alarms, plans)
    state["observed_schedule"] = {"checked_at": now.isoformat(sep=" "), "slots": subscribed_slots(alarms)}
    try:
        save_state(state)
    except OSError as exc:
        log(f"排程检查点未保存: {exc}")
    fired = state.get("fired") or {}
    # An original day can fire on either side of midnight.
    days = {(now + timedelta(days=n)).date().isoformat() for n in (-1, 0, 1)}
    fired = {key: value for key, value in fired.items() if any(day in key for day in days)}
    upcoming = None
    for plan in sorted(plans, key=lambda p: p.planned):
        if plan.planned > now:
            upcoming = plan.planned
            break
        if now >= expires(plan):
            continue
        alarm, slot = plan.alarm, plan.original
        key = fire_key(alarm["id"], slot)
        if key in fired or not can_start(plan):
            continue
        run_id = scheduled_id(alarm["id"], slot)
        existing = read_summary(run_id)
        if existing:
            if existing["status"] != "running":
                finish_once(alarm, existing["status"])
            continue
        if WINDOWS:
            background.pulse("busy")
        result = run_sequence(HOLD_SECONDS, alarm["label"], wait_for_phone=True, scheduled_at=plan.planned,
                              original_at=slot, float_minutes=plan.minutes, run_id=run_id,
                              before_start=lambda: can_start(plan),
                              on_dispatch=lambda key: log(f"到点执行: {plan.planned} 原定={slot} {alarm['label']} run_id={key}"))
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
    return upcoming


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (DATA_DIR / "scheduler.lock").open("a+b") as owner:
        try:
            acquire(owner, wait=False)
        except BlockingIOError:
            log("后台定时已在运行，本次退出")
            return 0
        return serve()


def serve():
    write_pid()
    log("后台定时已启动")
    next_recovery = 0
    try:
        if WINDOWS:
            background.pulse("ready")
        while not (WINDOWS and background.paused()):
            if time.monotonic() >= next_recovery:
                try:
                    recover_interrupted()
                except OSError as exc:
                    log(f"恢复运行记录失败: {exc}")
                next_recovery = time.monotonic() + 30
            try:
                upcoming = tick()
                if WINDOWS:
                    background.pulse("ready")
            except Exception as exc:  # noqa: BLE001
                log(f"检查闹钟时出错: {exc}")
                upcoming = None
                if WINDOWS:
                    background.pulse("error")
            delay = CHECK_SECONDS
            if upcoming:
                delay = min(delay, max(0, (upcoming - datetime.now()).total_seconds()))
            if WINDOWS:
                end = time.monotonic() + delay
                while time.monotonic() < end and not background.paused():
                    time.sleep(max(0, min(.25, end - time.monotonic())))
            else:
                time.sleep(delay)
    finally:
        if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink()
        log("后台定时已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
