"""In-process Windows execution. The caller owns the phone lock until cleanup ends."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import time

from alarm_app import devices, store
from scripts.feishu_capture import CaptureError, SNAPSHOTS
from scripts.feishu_foreground import CheckError, Recovery


def event_sink(journal):
    def emit(step, status, code="", text="", rc=None, artifact=None, captured_at=None):
        item = None
        if artifact is not None:
            try:
                path = artifact.resolve(strict=True)
                if (path != artifact.absolute() or path.name != SNAPSHOTS[step].name
                        or path.parent not in (journal.directory / "screenshots",
                                              store.ROOT / "screen_shot/现场" / journal.run_id)):
                    raise ValueError
                item = dict(path=path.relative_to(store.ROOT).as_posix(), captured_at=captured_at,
                            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            kind="evidence" if step.startswith("evidence_") else "verification")
            except (OSError, ValueError):
                raise CaptureError("shot_write", "无法复核本次截图。") from None
        journal.event(step, status, code, text, exit_code=rc, artifact=item)
    return emit


def wake(phone):
    for attempt in range(2):
        if phone.awake(phone.deadline):
            break
        if attempt:
            phone.emit("wake", "progress", "wake_retry", "再次尝试亮屏。")
        phone.call("shell", "input", "keyevent", "KEYCODE_WAKEUP")
        time.sleep(1)
    if not phone.awake(phone.deadline):
        raise CheckError("screen_not_awake", "未能确认手机已亮屏。")
    policy = phone.call("shell", "dumpsys", "window", "policy")
    if re.search(r"(?m)^\s*showing=true\b", policy) and re.search(r"(?m)^\s*secure=false\b", policy):
        phone.call("shell", "wm", "dismiss-keyguard")
        time.sleep(.5)
        policy = phone.call("shell", "dumpsys", "window", "policy")
    if not re.search(r"(?m)^\s*showing=false\b", policy):
        raise CheckError("keyguard", "未能确认手机已解锁，请检查锁屏状态。")
    phone.emit("wake", "ok", text="已确认亮屏并解锁。")


def sleep_until(deadline):
    time.sleep(max(0., deadline - time.monotonic()))


def hold(phone, seconds, verify):
    start = phone.opened_at
    finish = start + seconds
    early, late = start + 4, finish - 5
    phone.emit("wait", "started")
    phone.deadline = finish
    budget = min(3., (min(finish, early) if verify else finish) - time.monotonic() - .35)
    if budget > 0:
        phone.save_evidence("evidence_opened", timeout=budget)
    else:
        phone.emit("evidence_opened", "skipped", "shot_window", "为验证或收尾预留时间。")
    for step, at, end in (("shot_early", early, late if seconds >= 12 else finish),
                          ("shot_late", late, finish)):
        if not verify or (step == "shot_late" and seconds <= 4):
            phone.emit(step, "skipped", text="未开启验证或停留时间不足。")
            continue
        if at >= finish or (step == "shot_late" and seconds < 12):
            phone.emit(step, "failed", "shot_window", "停留时间不足。")
            continue
        sleep_until(at)
        phone.deadline = end - .08
        if time.monotonic() >= phone.deadline:
            phone.emit(step, "failed", "shot_window", "已超过本次验证时段。")
        else:
            phone.verify_capture(step)
    sleep_until(finish)
    phone.emit("wait", "ok", text="停留时间已到。")


def close_app(phone):
    phone.call("shell", "am", "force-stop", devices.PACKAGE)
    time.sleep(1)
    if phone.call("shell", "pidof", devices.PACKAGE, allow_absent=True).strip():
        raise CheckError("app_running", "飞书进程仍在运行。")
    phone.emit("close", "ok", text="已确认飞书进程退出。")


def screen_off(phone):
    phone.call("shell", "input", "keyevent", "KEYCODE_SLEEP")
    time.sleep(1)
    if not re.search(r"(?m)^\s*mWakefulness=(Asleep|Dozing)\s*$", phone.call("shell", "dumpsys", "power")):
        raise CheckError("screen_awake", "未确认熄屏。")
    phone.emit("screen", "ok", text="已确认熄屏。")


def execute(journal, seconds, verify):
    journal.event("launch", "ok", observed="手机任务已启动。")
    journal.event("device", "started")
    try:
        adb, serial, model = devices.select()
    except CheckError as exc:
        journal.event("device", "failed", exc.code, exc.text)
        journal.event("evidence_baseline", "failed", "shot_no_device", "未确认唯一的已授权 USB 手机，无法采图。")
        return "failed", 1
    journal.event("device", "ok", observed=f"{model} · 已固定本次 USB 设备。")
    phone = Recovery(adb, serial, devices.ACTIVITY, journal.directory / "screenshots",
                     store.ROOT / "screen_shot/现场" / journal.run_id)
    phone.handle_guide = True
    phone.emit = event_sink(journal)

    def run(step, action, budget):
        phone.deadline = time.monotonic() + budget
        phone.emit(step, "started")
        try:
            action()
            return True
        except (CheckError, CaptureError) as exc:
            phone.emit(step, "failed", exc.code, exc.text, getattr(exc, "rc", None))
        except Exception as exc:
            phone.emit(step, "failed", "process_exit", "操作未完成，错误类型 " + type(exc).__name__)
        return False

    ok = opened = False
    try:
        awake = run("wake", lambda: wake(phone), 24)
        phone.deadline = time.monotonic() + 5
        phone.save_evidence("evidence_baseline")
        if awake:
            opened = run("open", phone.run, 30)
            if opened:
                hold(phone, seconds, verify)
                ok = True
            else:
                phone.deadline = time.monotonic() + 2
                phone.save_evidence("evidence_failure")
    except Exception as exc:
        phone.emit("process", "failed", "process_exit", "手机任务中断，错误类型 " + type(exc).__name__)
    finally:
        try:
            if opened or phone.launched:
                ok = run("close", lambda: close_app(phone), 10) and ok
            if not ok:
                phone.deadline = time.monotonic() + 2
                phone.save_evidence("evidence_before_screen")
        finally:
            if not run("screen", lambda: screen_off(phone), 10):
                ok = False
                phone.deadline = time.monotonic() + 2
                phone.save_evidence("evidence_after_screen_failure")
    return ("ok", 0) if ok else ("failed", 1)
