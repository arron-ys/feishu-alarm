"""本机逐次运行日志。完成摘要可由事件重建。"""

from __future__ import annotations

from alarm_app.runtime import WINDOWS, acquire, write_json
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from alarm_app import store

STEPS = {
    "dispatch": "任务触发", "queue": "等待手机", "launch": "启动脚本", "device": "检查 ADB",
    "wake": "亮屏", "evidence_baseline": "初始现场", "open": "打开飞书",
    "evidence_before_usb": "切换 USB 前", "evidence_before_restart": "重开飞书前",
    "evidence_before_guide": "华为小窗引导", "attendance": "打卡提示",
    "evidence_after_recovery": "恢复后画面", "evidence_opened": "飞书打开后画面", "evidence_failure": "打开飞书失败现场",
    "wait": "等待", "shot_early": "第一张验证截图", "evidence_shot_early": "第一次验证现场",
    "shot_late": "第二张验证截图", "evidence_shot_late": "第二次验证现场",
    "evidence_before_close": "关闭前画面", "close": "关闭飞书", "evidence_before_screen": "熄屏前画面",
    "screen": "熄屏", "evidence_after_screen_failure": "熄屏失败现场", "release": "释放手机",
    "mail": "执行报告", "process": "执行进程",
}
ERRORS = {
    "missed": "检查计划时刻的调度日志和 Mac 的电源状态。",
    "busy": "等当前任务完成，再重新执行。",
    "launch_error": "检查脚本是否存在、可执行，以及项目目录权限。",
    "adb_missing": "检查项目的 ADB 工具是否可用。",
    "adb_query": "检查 ADB 是否能正常列出设备。",
    "unauthorized": "在手机上确认 USB 调试授权。",
    "offline": "检查 USB 数据连接，再确认 ADB 设备状态。",
    "disconnected": "检查 USB 数据线、扩展坞和手机连接。",
    "multiple_devices": "确认只有一台目标设备连接到 ADB。",
    "adb_command": "根据 ADB 错误检查手机连接或该动作的权限。",
    "proximity": "移开手机顶部遮挡，检查华为防误触模式。",
    "keyguard": "检查手机锁屏状态。",
    "system_dialog": "检查手机屏幕是否有弹窗。",
    "usb_reconnect": "检查 USB 数据线和手机的调试连接。",
    "usb_blocked": "检查手机上的 USB 连接方式提示。",
    "adb_timeout": "检查手机响应及 USB 调试连接。",
    "foreground": "核对飞书 Activity 与实际焦点窗口。",
    "launch_app": "核对飞书是否已安装，以及启动 Activity 是否可用。",
    "shot_write": "检查截图目录的写入权限和 Mac 存储空间。",
    "shot_invalid": "检查 ADB 截图是否返回了有效 PNG。",
    "shot_capture": "检查当时的 USB 连接及 ADB 截图错误。",
    "shot_window": "检查验证截图时限及手机响应。",
    "shot_foreground": "查看本次现场截图，确认飞书是否被遮挡或退出。",
    "shot_no_device": "检查 USB 连接及手机授权。",
    "shot_decoder": "检查应用依赖是否完整。",
    "mail_recipient_missing": "在设置中填写收件邮箱。",
    "mail_permission": "在 Mac 的自动化设置里检查发信权限。",
    "mail_attachments": "请在执行详情中查看本次截图，并检查 Mail 草稿中的附件。",
    "mail_unconfirmed": "先查 Mail 的发件箱和已发送邮件，不要直接重复执行。",
    "mail_submit": "检查 Mac 上的 Mail 账户、发件状态及自动化授权。",
    "screen_awake": "检查手机当前屏幕状态。",
    "app_running": "检查飞书是否仍在运行。",
    "interrupted": "检查最后一个已开始的步骤和同一时刻的调度日志。",
    "timeout": "检查卡住的步骤、USB 连接或 Mail 状态。",
    "process_exit": "查看该步骤的错误输出和脚本退出码。",
}
if WINDOWS:
    ERRORS.update(
        missed="检查调度日志和电脑的睡眠状态。",
        launch_error="检查应用安装是否完整及本机目录权限。",
        adb_missing="请在设置中选择完整的 Platform-Tools 目录。",
        shot_write="检查截图目录的写入权限和电脑存储空间。",
        mail_attachments="检查本次截图是否完整且可读。",
        mail_unconfirmed="提交结果未知，请先核对收件箱，避免重复发送。",
        mail_submit="检查发件服务器、网络和加密连接。",
        mail_account="请在设置中配置发件账户和授权码。",
        mail_auth="检查发件账户和 SMTP 授权码。",
        mail_refused="检查收件地址及发件服务商限制。",
        mail_timeout="检查网络与邮件服务器状态。",
        wireless="请使用 USB 数据线连接一台手机。",
    )
    STEPS["launch"] = "启动手机任务"

RUN_ID = re.compile(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{32}\Z")
PRIVATE = (
    (re.compile(r"[\w.+%-]+@[\w.-]+\.[\w-]+"), "[邮箱已隐藏]"),
    (re.compile(r"(?i)\b(device|serial)\s+['\"][^'\"]+['\"]"), r"\1 [标识已隐藏]"),
    (re.compile(r"(?i)\b(serial(?:number)?|token|password|api[_-]?key)\s*[:=]\s*\S+"), r"\1=[已隐藏]"),
)


def redact(value: str) -> str:
    for pattern, replacement in PRIVATE:
        value = pattern.sub(replacement, value)
    return "".join(character if character.isprintable() else " " for character in value)[:600]


def now_text() -> str:
    return datetime.now().astimezone().isoformat(sep=" ", timespec="milliseconds")


def log_root() -> Path:
    return store.ROOT / "logs" / "runs"


def run_directory(run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("无效的运行编号")
    return log_root() / run_id[:10] / run_id


def scheduled_id(alarm_id: str, scheduled_at: datetime) -> str:
    slot = scheduled_at.isoformat(timespec="minutes")
    return f"{slot[:10]}-{uuid5(NAMESPACE_URL, f'feishu-alarm:{alarm_id}:{slot}').hex}"


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def read_summary(run_id: str) -> dict:
    return read_json(run_directory(run_id) / "summary.json")


def latest_summary() -> dict:
    return read_json(log_root() / "latest.json")


def remember_latest(summary: dict) -> None:
    with (log_root() / ".latest.lock").open("a") as lock:
        acquire(lock, timeout=5)
        previous = latest_summary()
        if summary["finished_at"] >= previous.get("finished_at", ""):
            write_json(log_root() / "latest.json", summary)


class RunLog:
    def __init__(self, label: str, source: str, *, scheduled_at: datetime | None = None, run_id: str | None = None,
                 original_at: datetime | None = None, float_minutes: int = 0):
        requested_at = now_text()
        self.run_id = run_id or f"{requested_at[:10]}-{uuid4().hex}"
        self.directory = run_directory(self.run_id)
        self.marker = log_root() / ".active" / self.run_id
        self.summary = {"schema": 2, "run_id": self.run_id, "label": redact(label), "source": source,
                        "planned_at": scheduled_at.isoformat(sep=" ") if scheduled_at else None,
                        "requested_at": requested_at, "status": "running", "steps": {}}
        if original_at:
            self.summary.update(original_at=original_at.isoformat(sep=" "), float_minutes=float_minutes)
        self._owner = None
        self.logging_error = False
        self.duplicate = False
        self._started = {}
        self._start_times = {}

    def __enter__(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._owner = (self.directory / ".owner.lock").open("a")
            try:
                acquire(self._owner, wait=False)
            except BlockingIOError:
                self.duplicate = True
                return self
            if read_summary(self.run_id):
                self.duplicate = True
                return self
            self.marker.parent.mkdir(exist_ok=True)
            self.marker.touch()
            self._persist()
        except OSError:
            self.logging_error = True
        return self

    def __exit__(self, kind, value, traceback):
        if self._owner:
            self._owner.close()

    @property
    def descriptors(self):
        return (self._owner.fileno(),) if self._owner else ()

    def _persist(self):
        write_json(self.directory / "summary.json", self.summary)

    def _append(self, entry):
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())

    def event(self, step: str, status: str, code: str = "", observed: str = "", expected: str = "", exit_code=None,
              *, artifact=None):
        entry = {"at": now_text(), "step": step, "status": status, "code": code, "observed": redact(observed),
                 "expected": redact(expected), "exit_code": exit_code}
        if artifact:
            entry["artifact"] = artifact
        if status == "started":
            self._started[step] = time.monotonic()
            self._start_times[step] = entry["at"]
        elif status != "progress" and step in self._started:
            entry["started_at"] = self._start_times.pop(step)
            entry["duration_ms"] = round((time.monotonic() - self._started.pop(step)) * 1000)
        if status not in ("progress", "started"):
            entry["ended_at"] = entry["at"]
            entry.setdefault("started_at", entry["at"])
            entry.setdefault("duration_ms", 0)
        apply_event(self.summary, entry)
        if not self.logging_error:
            try:
                self._append(entry)
                self._persist()
            except OSError:
                self.logging_error = True

    def finish(self, status, exit_code=None):
        finish_summary(self.summary, status, exit_code)
        if not self.logging_error:
            try:
                self._append({"at": self.summary["finished_at"], "status": status, "step": "finished", "exit_code": exit_code})
                self._persist()
                remember_latest(self.summary)
                self.marker.unlink(missing_ok=True)
            except OSError:
                self.logging_error = True


def apply_event(summary, entry):
    if entry["status"] == "progress":
        summary.setdefault("progress", []).append(entry)
        return
    step = entry["step"]
    summary["steps"][step] = entry
    if entry.get("artifact") and step.startswith("evidence_"):
        previous = summary.get("last_evidence") or {}
        if entry["artifact"]["captured_at"] >= previous.get("captured_at", ""):
            summary["last_evidence"] = entry["artifact"]
    if entry["status"] in ("failed", "interrupted", "missed", "busy") and not step.startswith("evidence_"):
        summary.setdefault("first_failure", {**entry, "next_check": ERRORS.get(entry["code"], "查看执行明细。")})
    if entry["status"] == "started":
        summary["last_started"] = step


def pending_step(summary):
    active = [step for step in summary["steps"].values() if step["status"] == "started"]
    return max(reversed(active), key=lambda step: step["at"])["step"] if active else "process"


def finish_summary(summary, status, exit_code=None, finished_at=None):
    failed_step = (summary.get("first_failure") or {}).get("step")
    for step in STEPS:
        if summary["steps"].get(step, {}).get("status") == "started":
            summary["steps"][step] = {**summary["steps"][step], "status": "interrupted",
                                      "observed": "步骤已开始，结果未确认。"}
        if step not in summary["steps"] and step != "process" and not step.startswith("evidence_"):
            reason = f"未执行，见「{STEPS[failed_step]}」" if failed_step else "未执行"
            summary["steps"][step] = {"status": "skipped", "observed": reason}
    summary.update(status=status, finished_at=finished_at or now_text(), exit_code=exit_code)
    steps = summary["steps"]
    mail = steps["mail"]
    summary["outcomes"] = {
        "dispatch": steps["dispatch"]["status"],
        "phone": summary.get("phone_status", "interrupted" if status == "interrupted" else "not_started"),
        "opened": steps["open"]["status"],
        "close": steps["close"]["status"], "screen": steps["screen"]["status"],
        "screenshots": summary.get("captures", {"verified": 0, "evidence": 0, "status": "not_checked"}),
        "mail": "unknown" if mail.get("code") == "mail_unconfirmed" else mail["status"],
        "mail_reason": mail.get("code", ""),
    }


def recover_interrupted():
    active = log_root() / ".active"
    active.mkdir(parents=True, exist_ok=True, mode=0o700)
    for marker in active.iterdir():
        if not RUN_ID.fullmatch(marker.name):
            continue
        directory = run_directory(marker.name)
        with (directory / ".owner.lock").open("a") as lock:
            try:
                acquire(lock, wait=False)
            except BlockingIOError:
                continue
            summary = read_summary(marker.name)
            if not summary:
                marker.unlink(missing_ok=True)
                continue
            if summary["status"] == "running":
                events = directory / "events.jsonl"
                finished = None
                if events.exists():
                    summary["progress"] = []
                    with events.open(encoding="utf-8") as stream:
                        for line in stream:
                            try:
                                entry = json.loads(line)
                            except ValueError:
                                continue
                            if entry.get("step") in STEPS:
                                apply_event(summary, entry)
                            elif entry.get("step") == "finished":
                                finished = entry
                if finished:
                    finish_summary(summary, finished["status"], finished.get("exit_code"), finished["at"])
                else:
                    entry = {"at": now_text(), "step": pending_step(summary), "status": "interrupted", "code": "interrupted",
                             "observed": "进程已退出，未留下该步骤的结果。"}
                    apply_event(summary, entry)
                    with events.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                    if summary["steps"].get("mail", {}).get("status") in ("started", "interrupted"):
                        summary["steps"]["mail"].update(code="mail_unconfirmed", observed="提交中断，结果未知，不自动重发。")
                    finish_summary(summary, "interrupted")
                write_json(directory / "summary.json", summary)
            remember_latest(summary)
            marker.unlink(missing_ok=True)
