"""Bounded, device-pinned foreground recovery for the shared Feishu sequence."""

import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

if __package__:
    from .feishu_capture import CaptureError, SNAPSHOTS, save_png, validate_png
    from .feishu_vision import DOCK, guide_target
else:
    from feishu_capture import CaptureError, SNAPSHOTS, save_png, validate_png
    from feishu_vision import DOCK, guide_target

SETTINGS = "com.android.settings"
LAUNCHERS = {"com.huawei.android.launcher", "com.android.launcher3"}
APP_TYPES = {"BASE_APPLICATION", "APPLICATION", "DRAWN_APPLICATION"}
FOCUS = re.compile(r"(?m)^[ \t]*mCurrentFocus=Window\{([0-9a-f]+) u(\d+) ([^}\r\n]+)\}")
WINDOW = re.compile(r"(?m)^[ \t]*Window #\d+ Window\{([0-9a-f]+) u(\d+) [^}\r\n]+\}:[ \t]*$")
PACKAGE = r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+"
COMPONENT = re.compile(rf"{PACKAGE}/[.A-Za-z0-9_$]+")
ACTIVITY = re.compile(r"(?m)^[ \t]*m(?:FocusedApp|CurrentApp)=[^\r\n]*? (" + COMPONENT.pattern + r")(?=[ }\r\n])")
BOUNDS = re.compile(r"\[(\d{1,5}),(\d{1,5})\]\[(\d{1,5}),(\d{1,5})\]")
ROOT = Path(__file__).resolve().parents[1]
MISSING_LINK = {"disconnected", "offline", "adb_timeout"}
GUIDE_ACTIVITIES = {f"{DOCK}/{prefix}.DialogBootAnimationGuideActivity" for prefix in ("", DOCK)}


@dataclass(frozen=True)
class Focus:
    token: str = ""
    user: str = ""
    name: str = ""
    owner: str = ""
    kind: str = ""
    activity: str = ""

    @property
    def usb_candidate(self):
        return self.owner == self.name == SETTINGS and self.kind == "SYSTEM_ALERT"

    @property
    def guide_candidate(self):
        return (bool(self.token) and self.owner == DOCK and self.kind in APP_TYPES
                and self.name in GUIDE_ACTIVITIES and self.activity in GUIDE_ACTIVITIES)

    @property
    def regular_app(self):
        return (bool(COMPONENT.fullmatch(self.name)) and
                (self.kind in APP_TYPES or (not self.kind and self.owner in LAUNCHERS)))

    def describe(self):
        return (f"焦点={self.name or '未知'}；窗口归属={self.owner or '未知'}；"
                f"窗口类型={self.kind or '未知'}；当前 Activity={self.activity or '未知'}。")


def parse_focus(dump):
    current = FOCUS.search(dump)
    activity = ACTIVITY.search(dump)
    activity = activity[1] if activity else ""
    if not current:
        return Focus(activity=activity)
    token, user, title = current.groups()
    safe_title = title if title == "Emui:ProximityWnd" or re.fullmatch(
        rf"{PACKAGE}(?:/[.A-Za-z0-9_$]+)?", title) else ""
    headers = list(WINDOW.finditer(dump))
    for index, header in enumerate(headers):
        if header.groups() == (token, user):
            block = dump[header.end():headers[index + 1].start() if index + 1 < len(headers) else len(dump)]
            attrs = re.search(r"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=([A-Z_0-9]+)", block)
            package = re.search(rf"\bmOwnerUid=[^\r\n]+?\bpackage=({PACKAGE})\b", block)
            return Focus(token, user, safe_title, package[1] if package else safe_title.partition("/")[0],
                         attrs[1] if attrs else "", activity)
    return Focus(token, user, safe_title, safe_title.partition("/")[0], activity=activity)


def find_transfer_target(xml):
    start, end = xml.find("<?xml"), xml.find("</hierarchy>")
    if start < 0 or end < start:
        return None
    try:
        root = ET.fromstring(xml[start:end + len("</hierarchy>")])
    except ET.ParseError:
        return None
    nodes = [node for node in root.iter("node") if node.get("package") == SETTINGS and node.get("enabled") == "true"]
    titles = [node for node in nodes if node.get("resource-id") == "android:id/alertTitle"
              and node.get("text") in {"USB 连接方式", "USB connection mode"}]
    options = [node for node in nodes if node.get("resource-id") == f"{SETTINGS}:id/text1"
               and node.get("class") == "android.widget.CheckedTextView"
               and node.get("text") in {"传输文件", "Transfer files"}]
    if len(titles) != 1 or len(options) != 1:
        return None
    bounds = BOUNDS.fullmatch(options[0].get("bounds", ""))
    if not bounds:
        return None
    left, top, right, bottom = map(int, bounds.groups())
    return ((left + right) // 2, (top + bottom) // 2) if left < right and top < bottom else None


def emit(step, status, code="", text="", rc=None, artifact=None, captured_at=None):
    if os.getenv("FEISHU_STRUCTURED_LOG") == "1":
        fields = ["FEISHU_EVENT", step, status, code, "" if rc is None else str(rc), "",
                  " ".join(text.split())]
        if artifact is not None:
            fields.extend((artifact.resolve().relative_to(ROOT).as_posix(), captured_at))
        print(*fields, sep="\t", flush=True)
    else:
        print(f"{step}: {text}" + (f" {artifact}" if artifact else ""), flush=True)


def event(status, code="", text="", rc=None):
    emit("open", status, code, text, rc)


class CheckError(Exception):
    def __init__(self, code, text, rc=None):
        self.code, self.text, self.rc = code, text, rc
        super().__init__(text)


class Recovery:
    def __init__(self, adb, serial, activity, directory, fallback=None, *, observation=8, total=30, poll=0.5):
        self.emit = emit
        self.adb = (adb, "-s", serial)
        self.activity = activity
        self.package = activity.partition("/")[0]
        self.directory, self.fallback = directory, fallback
        self.observation, self.poll = observation, poll
        self.deadline = time.monotonic() + total
        self.focus = Focus()
        self.launched = self.switched = self.restarted = False
        self.captures = set()
        self.handle_guide = False
        self.opened_at = None

    def call(self, *args, timeout=3, binary=False, deadline=None, allow_absent=False):
        remaining = (self.deadline if deadline is None else deadline) - time.monotonic()
        if remaining <= 0:
            raise CheckError("adb_timeout", "ADB 前台检查已到时限。")
        try:
            result = subprocess.run(
                [*self.adb, *args], capture_output=True, timeout=min(timeout, remaining), check=False,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            if binary:
                raise CheckError("adb_timeout", f"超时前接收 {len(exc.stdout or b'')} 字节。") from None
            raise CheckError("adb_timeout", "ADB 未在时限内响应。") from None
        except OSError:
            raise CheckError("adb_command", "无法运行 ADB。") from None
        if allow_absent and result.returncode == 1 and not result.stdout and not result.stderr:
            return ""
        message = (result.stderr + (b"" if binary else result.stdout)).decode("utf-8", "replace")
        if result.returncode or (args[:3] == ("shell", "am", "start") and re.search(r"\bError(?: type \d+)?:", message)):
            lower = message.lower()
            if "unauthorized" in lower:
                code, detail = "unauthorized", "手机未授权这台电脑 的 USB 调试。"
            elif "offline" in lower:
                code, detail = "offline", "原手机的 ADB 连接离线。"
            elif "no devices" in lower or "disconnected" in lower or "closed" in lower or ("device" in lower and "not found" in lower):
                code, detail = "disconnected", "未找到原 ADB 设备 [标识已隐藏]。"
            elif args[:3] == ("shell", "am", "start"):
                code, detail = "launch_app", "手机未能启动飞书页面。"
            else:
                code, detail = "adb_command", "手机未完成 ADB 操作。"
            raise CheckError(code, detail, result.returncode)
        return result.stdout if binary else result.stdout.decode("utf-8", "replace")

    def read_focus(self, deadline=None):
        return parse_focus(self.call("shell", "dumpsys", "window", deadline=deadline))

    def pause(self, deadline):
        time.sleep(max(0, min(self.poll, deadline - time.monotonic())))

    def has_feishu_focus(self, focus):
        return focus.owner == self.package and focus.name.startswith(f"{self.package}/") and (
            not focus.kind or focus.kind in APP_TYPES
        )

    def awake(self, deadline):
        power = self.call("shell", "dumpsys", "power", deadline=deadline)
        return re.search(r"(?m)^\s*mWakefulness=Awake\s*$", power) is not None

    def capture_png(self, deadline, timeout=3):
        data = self.call("exec-out", "screencap", "-p", binary=True, deadline=deadline, timeout=timeout)
        captured_at = datetime.now().astimezone().isoformat(timespec="milliseconds")
        validate_png(data)
        return data, captured_at

    def keep_capture(self, step, data, captured_at, *, evidence=False):
        path = save_png(data, self.directory, step, self.fallback if evidence else None)
        location = "（备用目录）" if self.fallback is not None and path.parent == self.fallback else ""
        self.emit(step, "ok", text=f"已保存到本机{location}，{len(data)} 字节。", artifact=path, captured_at=captured_at)

    def save_evidence(self, step, *, timeout=None):
        if step in self.captures:
            return False
        self.captures.add(step)
        self.emit(step, "started", text="尝试保留手机当前画面。")
        if timeout is None:
            timeout = 5 if step == "evidence_baseline" else 1.8
        try:
            frame = self.capture_png(min(self.deadline, time.monotonic() + timeout), timeout=timeout)
            self.keep_capture(step, *frame, evidence=True)
            return True
        except (CaptureError, CheckError) as exc:
            reason = (f"截图命令超时（上限 {timeout:g} 秒）。" if exc.code == "adb_timeout" else "") + exc.text
            self.emit(step, "failed", exc.code, reason, getattr(exc, "rc", None))
            return False

    def recorded(self, step):
        # Open, early and late run in different processes, sharing the same run directory.
        return step in self.captures or any(
            directory and (directory / SNAPSHOTS[step].name).exists()
            for directory in (self.directory, self.fallback))

    def dismiss_guide(self, step, original, data, captured_at):
        evidence = "evidence_before_guide"
        if self.recorded(evidence):
            raise CheckError("system_dialog", "华为小窗引导仍在，未重复点击。")
        self.keep_capture(evidence, data, captured_at, evidence=True)
        self.captures.add(evidence)
        # Reserve time for the final focus check and a fresh capture after the tap.
        cutoff = self.deadline - 1.5
        try:
            xml = self.call("exec-out", "uiautomator", "dump", "/dev/tty",
                            timeout=2.5, deadline=cutoff)
        except CheckError as exc:
            if exc.code not in {"adb_command", "adb_timeout"}:
                raise
            xml = ""
        target = guide_target(xml, data, min(3, cutoff - time.monotonic()))
        if not target:
            raise CheckError("system_dialog", "无法确认华为小窗引导的「稍后提示」，未点击。")
        if not self.awake(cutoff) or self.read_focus(cutoff) != original:
            raise CheckError("system_dialog", "屏幕或弹窗已变化，未点击。")
        self.emit(step, "progress", "guide_tap", "检测到华为「一步小窗」，尝试选择「稍后提示」。")
        self.call("shell", "input", "tap", *map(str, target), deadline=cutoff)
        until = min(self.deadline, time.monotonic() + 2)
        while time.monotonic() < until:
            self.pause(until)
            self.focus = self.read_focus()
            if self.focus.guide_candidate:
                continue
            if self.has_feishu_focus(self.focus) and self.awake(self.deadline):
                self.emit(step, "progress", "guide_ready", "华为小窗引导已关闭，飞书已恢复前台。")
                return
            if self.focus.usb_candidate:
                return
            if self.focus.token:
                break
        raise CheckError("system_dialog", "处理小窗引导后未确认飞书恢复前台。" + self.focus.describe())

    def verify_capture(self, step):
        self.emit(step, "started", text="确认飞书画面并截图。")
        data = None
        verified = False
        failure = None
        attempt = 0
        observed_transition = False
        while True:
            try:
                before = self.read_focus()
                if before.usb_candidate and not self.recorded("evidence_before_usb") and not self.switched:
                    self.focus = before
                    if not self.switch_usb(step):
                        raise CheckError("system_dialog", "USB 弹窗已变化，未点击。")
                    continue
                awake_before = self.awake(self.deadline)
                data, captured_at = self.capture_png(self.deadline)
                after = self.read_focus()
                awake_after = self.awake(self.deadline)
                if self.handle_guide and awake_before and awake_after and after.guide_candidate:
                    if before == after:
                        self.dismiss_guide(step, after, data, captured_at)
                        data = None
                        continue
                    if (self.has_feishu_focus(before) and not observed_transition
                            and not self.recorded("evidence_before_guide")):
                        # Guide appeared mid-capture. Observe it again before taking action.
                        observed_transition = True
                        self.keep_capture("evidence_" + step, data, captured_at, evidence=True)
                        data = None
                        continue
                if not (awake_before and awake_after and self.has_feishu_focus(before)
                        and self.has_feishu_focus(after) and before.token == after.token and before.user == after.user):
                    raise CheckError("shot_foreground", "截图前后未能确认同一个飞书窗口保持可见。"
                                     + after.describe())
                if time.monotonic() >= self.deadline:
                    raise CheckError("shot_window", "已超过本次截图时限。")
                verified = True
                self.keep_capture(step, data, captured_at)
                return True
            except (CaptureError, CheckError) as exc:
                failure = exc
                if data is not None or exc.code not in {"adb_timeout", "shot_invalid", "adb_command"}:
                    break
                if attempt == 0 and self.deadline - time.monotonic() > 0.35:
                    attempt += 1
                    self.emit(step, "progress", exc.code, "还在截图时限内，补拍一次。")
                else:
                    break
        if data is not None:
            evidence = "evidence_" + step
            try:
                self.keep_capture(evidence, data, captured_at, evidence=True)
            except CaptureError as exc:
                self.emit(evidence, "failed", exc.code, exc.text)
        if failure is not None:
            text = failure.text
            if verified and failure.code == "shot_write":
                text = "飞书画面已取得，但未能保存验证截图。" + text
            self.emit(step, "failed", failure.code, text, getattr(failure, "rc", None))
        return False

    def switch_usb(self, step="open"):
        original = self.focus
        try:
            target = find_transfer_target(self.call("exec-out", "uiautomator", "dump", "/dev/tty", timeout=5))
        except CheckError as exc:
            if exc.code not in {"adb_command", "adb_timeout"}:
                raise
            target = None
        if target is None:
            raise CheckError("system_dialog", "无法确认这是华为「USB 连接方式」弹窗，未点击。")
        self.focus = self.read_focus()
        if not self.focus.usb_candidate or (self.focus.token, self.focus.user) != (original.token, original.user):
            return False
        if not self.save_evidence("evidence_before_usb"):
            raise CheckError("system_dialog", "无法保存 USB 弹窗现场，未点击。")
        self.focus = self.read_focus()
        if not self.focus.usb_candidate or (self.focus.token, self.focus.user) != (original.token, original.user):
            return False
        self.switched = True
        self.emit(step, "progress", "usb_transfer", "已识别华为「USB 连接方式」，尝试选择「传输文件」一次。")
        interrupted = False
        start = time.monotonic()
        try:
            self.call("shell", "input", "tap", *(str(value) for value in target))
        except CheckError as exc:
            if exc.code not in MISSING_LINK:
                raise
            interrupted = True
        until = min(self.deadline, start + 10)
        while time.monotonic() < until:
            try:
                if self.call("get-state", deadline=until).strip() != "device":
                    interrupted = True
                else:
                    self.focus = self.read_focus(until)
                    if not self.focus.usb_candidate or self.focus.token != original.token:
                        elapsed = time.monotonic() - start
                        self.emit(step, "progress", "usb_ready", f"原手机 ADB 可用；"
                              f"{'检测到短暂断连后已恢复' if interrupted else '未检测到断连'}（{elapsed:.1f} 秒），"
                              "原 USB 连接弹窗已退出。")
                        return True
            except CheckError as exc:
                if exc.code not in MISSING_LINK:
                    raise
                interrupted = True
            self.pause(until)
        if interrupted:
            raise CheckError("usb_reconnect", "选择「传输文件」后，未能在时限内确认原手机 ADB 恢复并退出弹窗。")
        raise CheckError("usb_blocked", "选择「传输文件」后，USB 连接弹窗未退出。")

    def start(self):
        self.call("shell", "am", "start", "-n", self.activity)
        self.launched = True
        self.emit("open", "progress", "activity_start", "已请求打开飞书。")

    def run(self):
        self.focus = self.read_focus()
        until = min(self.deadline, time.monotonic() + self.observation)
        while True:
            focus = self.focus
            if self.has_feishu_focus(focus):
                if self.switched or self.restarted:
                    self.save_evidence("evidence_after_recovery")
                    self.focus = self.read_focus()
                    if not self.has_feishu_focus(self.focus):
                        continue
                    focus = self.focus
                actions = ("已处理 USB 连接弹窗；" if self.switched else "") + ("已重开飞书一次；" if self.restarted else "")
                self.opened_at = time.monotonic()
                self.emit("open", "ok", "", actions + focus.describe(), 0)
                return
            if focus.name == "Emui:ProximityWnd":
                raise CheckError("proximity", "防误触遮罩占据焦点。")
            if focus.owner == DOCK:
                if not (self.handle_guide and self.launched and focus.guide_candidate):
                    raise CheckError("system_dialog", "华为系统窗口占据焦点，未点击。")
                try:
                    self.dismiss_guide("open", focus, *self.capture_png(self.deadline))
                except CaptureError as exc:
                    raise CheckError(exc.code, exc.text) from exc
                continue
            if focus.usb_candidate and not self.switched and time.monotonic() < self.deadline:
                if self.switch_usb():
                    until = min(self.deadline, time.monotonic() + self.observation)
                continue
            if focus.regular_app and not self.launched and time.monotonic() < self.deadline:
                self.start()
                until = min(self.deadline, time.monotonic() + self.observation)
            elif time.monotonic() >= until:
                if self.launched and not self.restarted and focus.regular_app and time.monotonic() < self.deadline:
                    self.save_evidence("evidence_before_restart")
                    self.focus = self.read_focus()
                    if self.focus != focus:
                        continue
                    self.restarted = True
                    self.emit("open", "progress", "restart", "未检测到系统遮罩，关闭并重新打开飞书一次。")
                    self.call("shell", "am", "force-stop", self.package)
                    self.start()
                    until = min(self.deadline, time.monotonic() + self.observation)
                elif focus.token and not focus.regular_app:
                    raise CheckError("system_dialog", "其他窗口仍占据焦点，未自动点击。")
                else:
                    raise CheckError("foreground", "等待后仍未确认飞书取得焦点。")
            self.pause(until)
            self.focus = self.read_focus()

def main():
    mode, adb, serial, activity, directory, fallback, *options = sys.argv[1:]
    recovery = Recovery(adb, serial, activity, Path(directory), Path(fallback))
    recovery.handle_guide = True
    if mode == "evidence":
        timeout = float(options[1]) if len(options) > 1 else None
        return 0 if recovery.save_evidence(options[0], timeout=timeout) else 1
    if mode == "verify":
        recovery.deadline = time.monotonic() + float(options[1])
        return 0 if recovery.verify_capture(options[0]) else 1
    try:
        recovery.run()
    except CheckError as exc:
        prefix = "打开指令返回 0；" if recovery.launched else ""
        event("failed", exc.code, prefix + exc.text + recovery.focus.describe(), exc.rc)
        recovery.save_evidence("evidence_failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
