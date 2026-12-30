"""手动和定时任务共用的手机执行入口。"""

from alarm_app.runtime import WINDOWS, acquire, RESOURCES
import hashlib
import re
import os
import selectors
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from alarm_app import store
from alarm_app.report import attendance_notice, classify, compose
from alarm_app.run_log import STEPS, RunLog, pending_step, redact
from scripts.feishu_capture import SNAPSHOTS

SEQUENCE_SCRIPT = RESOURCES / "scripts" / "feishu-sequence.sh"
MAIL_TIMEOUT = 20


@dataclass(frozen=True)
class SequenceResult:
    ok: bool
    finished_at: str
    detail: str
    verification_error: str | None = None
    run_id: str | None = None
    logging_error: bool = False
    busy: bool = False

    def summary(self, label: str) -> dict:
        return {
            "label": label,
            "ok": self.ok,
            "finished_at": self.finished_at,
            "verification_error": self.verification_error,
            "run_id": self.run_id,
            "logging_error": self.logging_error,
        }


def run_sequence(wait_seconds: int, alarm_name: str, *, settings=None, wait_for_phone=False,
                 scheduled_at=None, run_id=None, on_dispatch=None, before_start=None,
                 original_at=None, float_minutes=0) -> SequenceResult | None:
    source = "scheduled" if scheduled_at else "manual"
    with RunLog(alarm_name, source, scheduled_at=scheduled_at, run_id=run_id,
                original_at=original_at, float_minutes=float_minutes) as journal:
        if journal.duplicate:
            return None
        journal.event("dispatch", "ok", observed="定时触发" if scheduled_at else "用户确认立即执行")
        if on_dispatch:
            on_dispatch(journal.run_id)
        try:
            settings = store.load_settings() if settings is None else settings
            journal.summary.update(wait_seconds=wait_seconds, debug_screenshots=settings["debug_screenshots"],
                                   email_enabled=settings["email_enabled"])
            status, code = execute_on_phone(journal, wait_seconds, alarm_name, settings, wait_for_phone, before_start)
        except OSError as exc:
            step = pending_step(journal.summary)
            journal.event(step, "failed", "launch_error", str(exc), "可以启动手机任务", exc.errno)
            status, code = "failed", None
        if settings and os.environ.get("FEISHU_ALARM_DRY_RUN") != "1":
            status, code = finish_verification(journal, alarm_name, settings, status, code)
        journal.finish(status, code)
        if status == "cancelled":
            return None
        error = journal.summary.get("first_failure") or {}
        detail = error.get("observed", "") or f"exit={code}"
        mail_code = journal.summary["steps"]["mail"].get("code")
        verification = {10: "截图失败", 11: "发信结果未确认" if mail_code == "mail_unconfirmed" else "发信失败"}.get(code) if status == "verification_failed" else None
        return SequenceResult(status in ("ok", "verification_failed"), journal.summary["finished_at"], detail,
                              verification, journal.run_id, journal.logging_error, status == "busy")


def execute_on_phone(journal, wait_seconds, alarm_name, settings, wait_for_phone, before_start=None):
    journal.event("queue", "started", observed="等待手机可用")
    store.ensure_data_dir()
    with (store.DATA_DIR / "sequence.lock").open("a") as lock:
        try:
            acquire(lock, wait=wait_for_phone, timeout=120 if WINDOWS else None)
        except BlockingIOError:
            journal.event("queue", "busy", "busy", "手机正在执行另一项任务。")
            return "busy", None
        journal.event("queue", "ok", observed="已取得手机执行权限")
        if before_start and not before_start():
            journal.event("launch", "skipped", "cancelled", "预约已变更或当前时间不允许启动，未操作手机。")
            return "cancelled", None
        if os.environ.get("FEISHU_ALARM_DRY_RUN") == "1":
            journal.event("launch", "skipped", observed="测试运行，未启动手机脚本")
            return "ok", 0

        if WINDOWS:
            from alarm_app.phone import execute
            return execute(journal, wait_seconds, settings["debug_screenshots"] or settings["email_enabled"])

        command = [str(SEQUENCE_SCRIPT), "--wait", str(wait_seconds), "--alarm-name", alarm_name, "--report-verification"]
        if settings["debug_screenshots"] or settings["email_enabled"]:
            command.append("--debug-shots")

        journal.event("launch", "started", observed="启动五步动作脚本")
        with subprocess.Popen(command, cwd=store.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env={**os.environ, "FEISHU_STRUCTURED_LOG": "1", "FEISHU_RUN_ID": journal.run_id,
                                   "FEISHU_PIN_TARGET": "1", "FEISHU_PYTHON": sys.executable},
                              pass_fds=(lock.fileno(), *journal.descriptors), start_new_session=True) as process:
            journal.event("launch", "ok", observed="脚本已启动")
            try:
                returncode, errors = read_process(process, journal, wait_seconds + 180)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                step = pending_step(journal.summary)
                journal.event(step, "failed", "timeout", "执行超过总时限，已经终止。", "脚本在时限内完成")
                process.wait()
                emergency_cleanup(journal)
                return "failed", None

        if returncode < 0:
            journal.event(pending_step(journal.summary), "interrupted", "interrupted",
                          f"脚本被信号 {-returncode} 终止。{errors}", exit_code=returncode)
            emergency_cleanup(journal)
            return "interrupted", returncode
        if returncode in (10, 11):
            if not journal.summary.get("first_failure"):
                name = "截图" if returncode == 10 else "邮件提交"
                journal.event("process", "failed", "process_exit", errors or f"脚本报告{name}失败，未提供具体原因。",
                              exit_code=returncode)
            return "verification_failed", returncode
        if returncode != 0:
            step = pending_step(journal.summary)
            last = journal.summary.get("last_started")
            if (step not in ("process", "wait") or
                    journal.summary["steps"].get(last, {}).get("status") != "failed"):
                journal.event(step, "failed", "process_exit", errors or "脚本提前退出。", exit_code=returncode)
            emergency_cleanup(journal)
            return "failed", returncode
        return "ok", returncode


def emergency_cleanup(journal):
    """Only while holding this run's lock. Never rediscover or persist a serial."""
    target = getattr(journal, "target", None)
    steps = journal.summary["steps"]
    if not target or "wake" not in steps or "screen" in steps:
        return
    adb = store.ROOT / "tools/platform-tools/adb"
    def call(*args):
        try:
            return subprocess.run([str(adb), "-s", target, *args], timeout=2, capture_output=True, text=True)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def state(*args):
        result = call(*args)
        return result.stdout.strip() if result and result.returncode == 0 else ""

    if state("get-state") != "device":
        journal.event("screen", "failed", "disconnected", "无法确认原手机在线，收尾未确认。")
        return
    if "mWakefulness=Awake" not in state("shell", "dumpsys", "power"):
        journal.event("screen", "skipped", observed="未确认手机仍亮屏，不重新唤醒。")
        return
    if "open" in steps and "close" not in steps:
        journal.event("close", "started", observed="中断后尝试关闭飞书")
        call("shell", "am", "force-stop", "com.ss.android.lark")
        pid = call("shell", "pidof", "com.ss.android.lark")
        closed = pid is not None and pid.returncode == 1 and not (pid.stdout or pid.stderr)
        journal.event("close", "ok" if closed else "failed", "" if closed else "app_running",
                      "确认飞书已关闭。" if closed else "关闭飞书未确认。")
    journal.event("screen", "started", observed="中断后尝试熄屏")
    call("shell", "input", "keyevent", "KEYCODE_SLEEP")
    time.sleep(.5)
    asleep = re.search(r"mWakefulness=(Asleep|Dozing)", state("shell", "dumpsys", "power"))
    journal.event("screen", "ok" if asleep else "failed", "" if asleep else "screen_awake",
                  "确认熄屏。" if asleep else "熄屏未确认。")


def finish_verification(journal, alarm_name, settings, status, code):
    """Phone status is immutable once the lock is released, even if Mail fails."""
    summary = journal.summary
    steps = summary["steps"]
    if steps.get("queue", {}).get("status") == "ok":
        journal.event("release", "ok", observed="本次已释放手机执行锁。")
    if status in ("ok", "verification_failed"):
        missing = [STEPS[k] for k in ("device", "wake", "open", "wait", "close", "screen")
                   if steps.get(k, {}).get("status") != "ok"]
        if missing:
            journal.event("process", "failed", "incomplete", "未确认：" + "、".join(missing))
            status, code = "failed", None
    phone = "ok" if status == "verification_failed" else status
    classify(summary, phone)
    if status in ("busy", "cancelled"):
        journal.event("mail", "skipped", observed="本次没有开始操作手机。")
        return status, code
    if summary["captures"]["status"] != "disabled" and steps.get("open", {}).get("status") == "ok":
        notice = attendance_notice(summary)
        journal.event("attendance", "ok" if notice else "unknown",
                      observed=notice or "未确认本次打卡结果")
    if status == "ok" and summary["captures"]["status"] in ("none", "partial"):
        status, code = "verification_failed", 10
        if not summary.get("first_failure"):
            journal.event("process", "failed", "shot_invalid", "本次验证截图不完整或未通过文件复核。")
    if not settings["email_enabled"]:
        journal.event("mail", "skipped", observed="执行报告已关闭。")
        return status, code
    if not submit_report(journal, settings["email_to"].strip()) and status == "ok":
        return "verification_failed", 11
    return status, code


def submit_report(journal, recipient):
    if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", recipient):
        journal.event("mail", "failed", "mail_recipient_missing", "请填写有效的收件邮箱。")
        return False
    subject, body, paths = compose(journal.summary)
    journal.event("mail", "started", observed=f"正在准备执行报告，计划附图 {len(paths)} 张。")
    if WINDOWS:
        from alarm_app.smtp_report import submit
        return submit(journal, recipient, subject, body, paths)
    args = [str(store.ROOT / "scripts/send-screenshots-mail.sh"), "--report", recipient, subject, body, *paths]
    try:
        result = subprocess.run(args, cwd=store.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", timeout=MAIL_TIMEOUT)
    except subprocess.TimeoutExpired:
        journal.event("mail", "failed", "mail_unconfirmed", "未在时限内收到 Mail 的提交结果，不自动重发。")
        return False
    except OSError as exc:
        journal.event("mail", "failed", "mail_submit", f"无法启动 Mail 提交流程。{exc}", exit_code=exc.errno)
        return False
    if result.returncode == 0:
        if paths and result.stdout.strip() != f"attachments_verified={len(paths)}":
            journal.event("mail", "failed", "mail_unconfirmed", "缺少匹配的附件核对结果，提交状态未确认，不自动重发。")
            return False
        detail = f"已核对 Mail 草稿附件 {len(paths)} 张。" if paths else "纯文字报告。"
        journal.event("mail", "submitted", observed=detail + "已提交给 Mail，收件未确认。", exit_code=0)
        return True
    if "-2701" in result.stdout:
        journal.event("mail", "failed", "mail_attachments", f"Mail 草稿附件未通过核对，预期 {len(paths)} 张，未发送。",
                      exit_code=result.returncode)
        return False
    if "-1712" in result.stdout or result.returncode < 0:
        mail_code = "mail_unconfirmed"
    elif "-1743" in result.stdout or "-1744" in result.stdout:
        mail_code = "mail_permission"
    else:
        mail_code = "mail_submit"
    journal.event("mail", "failed", mail_code, f"Mail 未确认提交，不自动重发。{result.stdout}", exit_code=result.returncode)
    return False


def read_process(process, journal, timeout):
    """逐行读脚本事件。普通诊断输出仅在失败时作为证据。"""
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    errors = ""
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                break
            buffer.extend(chunk)
            while (end := buffer.find(b"\n")) >= 0:
                line = buffer[:end].decode("utf-8", "replace")
                del buffer[:end + 1]
                if not receive_event(line, journal):
                    errors = (errors + " " + redact(line))[-600:]
            if len(buffer) > 16384:
                buffer = buffer[-600:]
    if buffer:
        errors = (errors + " " + redact(buffer.decode("utf-8", "replace")))[-600:]
    try:
        return process.wait(timeout=max(0.01, deadline - time.monotonic())), errors.strip()
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError from exc


def receive_event(line, journal):
    if line.startswith("FEISHU_TARGET\t"):
        if not getattr(journal, "target", None):
            journal.target = line.partition("\t")[2].strip()
        return True
    fields = line.split("\t", 8)
    if len(fields) not in (7, 9) or fields[0] != "FEISHU_EVENT" or fields[1] not in STEPS:
        return False
    _, step, status, code, exit_code, expected, observed, *attachment = fields
    if status not in ("started", "progress", "ok", "failed", "skipped", "submitted"):
        return False
    artifact = None
    if attachment:
        snapshot = SNAPSHOTS.get(step)
        if snapshot is None or status != "ok":
            return False
        relative, captured_at = attachment
        try:
            stamp = datetime.fromisoformat(captured_at)
            if stamp.tzinfo is None:
                return False
            path = store.ROOT / relative
            allowed = [journal.directory / "screenshots" / snapshot.name]
            if step.startswith("evidence_"):
                allowed.append(store.ROOT / "screen_shot" / "现场" / journal.run_id / snapshot.name)
            if path not in allowed or not path.is_file() or path.resolve() != store.ROOT.resolve() / relative:
                return False
            artifact = {"path": Path(relative).as_posix(), "captured_at": stamp.isoformat(timespec="milliseconds"),
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "kind": "evidence" if step.startswith("evidence_") else "verification"}
        except (OSError, ValueError):
            return False
    journal.event(step, status, code, observed, expected, int(exit_code) if exit_code.isdecimal() else None, artifact=artifact)
    return True
