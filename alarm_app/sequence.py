"""手动和定时任务共用的手机执行入口。"""

import fcntl
import os
import selectors
import signal
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime

from alarm_app import store
from alarm_app.run_log import STEPS, RunLog, pending_step, redact

SEQUENCE_SCRIPT = store.ROOT / "scripts" / "feishu-sequence.sh"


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
                 scheduled_at=None, run_id=None, on_dispatch=None) -> SequenceResult | None:
    source = "scheduled" if scheduled_at else "manual"
    with RunLog(alarm_name, source, scheduled_at=scheduled_at, run_id=run_id) as journal:
        if journal.duplicate:
            return None
        journal.event("dispatch", "ok", observed="定时触发" if scheduled_at else "用户确认立即执行")
        if on_dispatch:
            on_dispatch(journal.run_id)
        try:
            settings = store.load_settings() if settings is None else settings
            journal.summary.update(wait_seconds=wait_seconds, debug_screenshots=settings["debug_screenshots"],
                                   email_enabled=settings["email_enabled"])
            status, code = execute_on_phone(journal, wait_seconds, alarm_name, settings, wait_for_phone)
        except OSError as exc:
            step = pending_step(journal.summary)
            journal.event(step, "failed", "launch_error", str(exc), "可以启动手机任务", exc.errno)
            status, code = "failed", None
        journal.finish(status, code)
        error = journal.summary.get("first_failure") or {}
        detail = error.get("observed", "") or f"exit={code}"
        verification = {10: "截图失败", 11: "发信失败"}.get(code) if status == "verification_failed" else None
        return SequenceResult(status in ("ok", "verification_failed"), journal.summary["finished_at"], detail,
                              verification, journal.run_id, journal.logging_error, status == "busy")


def execute_on_phone(journal, wait_seconds, alarm_name, settings, wait_for_phone):
    journal.event("queue", "started", observed="等待手机可用")
    store.ensure_data_dir()
    with (store.DATA_DIR / "sequence.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if wait_for_phone else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            journal.event("queue", "busy", "busy", "手机正在执行另一项任务。")
            return "busy", None
        journal.event("queue", "ok", observed="已取得手机执行权限")
        if os.environ.get("FEISHU_ALARM_DRY_RUN") == "1":
            journal.event("launch", "skipped", observed="测试运行，未启动手机脚本")
            return "ok", 0

        command = [str(SEQUENCE_SCRIPT), "--wait", str(wait_seconds), "--alarm-name", alarm_name, "--report-verification"]
        if settings["debug_screenshots"]:
            command.append("--debug-shots")
        if settings["email_enabled"]:
            command.extend(["--send-mail", "--mail-to", settings["email_to"]])

        journal.event("launch", "started", observed="启动五步动作脚本")
        with subprocess.Popen(command, cwd=store.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env={**os.environ, "FEISHU_STRUCTURED_LOG": "1", "FEISHU_RUN_ID": journal.run_id},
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
                return "failed", None

        if returncode < 0:
            journal.event(pending_step(journal.summary), "interrupted", "interrupted",
                          f"脚本被信号 {-returncode} 终止。{errors}", exit_code=returncode)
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
            return "failed", returncode
        return "ok", returncode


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
    fields = line.split("\t", 6)
    if len(fields) != 7 or fields[0] != "FEISHU_EVENT" or fields[1] not in STEPS:
        return False
    _, step, status, code, exit_code, expected, observed = fields
    if status not in ("started", "ok", "failed", "skipped", "submitted"):
        return False
    journal.event(step, status, code, observed, expected, int(exit_code) if exit_code.isdecimal() else None)
    return True
