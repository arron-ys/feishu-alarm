"""Build a report only from this run's verified artifacts and recorded outcomes."""
from datetime import datetime
import hashlib
from pathlib import Path

from alarm_app import store
from alarm_app.run_log import STEPS, run_directory
from scripts.feishu_capture import CaptureError, SNAPSHOTS, validate_png
from scripts.feishu_vision import attendance, recognize

VERIFY = ("shot_early", "shot_late")
CONTEXT = ("evidence_failure", "evidence_before_guide", "evidence_shot_early", "evidence_shot_late",
           "evidence_before_usb", "evidence_before_restart", "evidence_after_recovery",
           "evidence_after_screen_failure", "evidence_before_screen", "evidence_before_close",
           "evidence_opened", "evidence_baseline")
TITLES = {"ok": "🟢 执行正常", "recovered": "🔵 异常已恢复", "partial": "🟠 部分异常",
          "failed": "🔴 未确认飞书打开", "missed": "🔴 未按时执行"}
REASONS = {
    "proximity": "防误触提示遮挡屏幕，请检查手机顶部是否被遮挡。",
    "disconnected": "未检测到手机连接，请检查 USB 数据线。",
    "offline": "手机连接已离线，请检查 USB 连接。",
    "unauthorized": "手机尚未授权这台 Mac 进行 USB 调试。",
    "multiple_devices": "检测到多台设备，无法确定操作对象。",
    "foreground": "没有确认飞书进入前台，具体原因未确定。",
    "system_dialog": "系统弹窗遮挡了飞书，未自动点击。",
    "keyguard": "手机仍处于锁屏状态。",
    "shot_foreground": "未通过飞书前台和亮屏检查。",
    "shot_invalid": "截图文件不完整或已损坏。",
    "shot_capture": "没有获取到有效画面。",
    "shot_write": "截图无法保存，请检查 Mac 磁盘空间和目录权限。",
    "shot_window": "截图时间不足。",
    "timeout": "任务超过执行时限。", "interrupted": "执行意外中断。",
    "screen_awake": "未确认熄屏，手机可能仍亮着。",
    "app_running": "飞书仍在运行。", "adb_timeout": "手机响应超时。",
    "adb_command": "手机操作指令未成功。",
    "launch_error": "手机任务未能启动。", "launch_app": "飞书启动失败，请检查是否已安装。",
    "process_exit": "执行程序提前退出。", "incomplete": "缺少关键步骤的完成记录。",
}


def artifact_path(run_id, step, item):
    """Only allow the exact capture paths under the requested run, including fallback."""
    if step not in SNAPSHOTS:
        return None
    name = SNAPSHOTS[step].name
    allowed = [run_directory(run_id) / "screenshots" / name]
    if step.startswith("evidence_"):
        allowed.append(store.ROOT / "screen_shot" / "现场" / run_id / name)
    relative = Path(item.get("path", ""))
    path = store.ROOT / relative
    try:
        stamp = datetime.fromisoformat(item.get("captured_at", ""))
        if (not relative.is_absolute() and stamp.tzinfo and path in allowed
                and path.resolve() == store.ROOT.resolve() / relative and path.is_file()):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def classify(summary, phone_status):
    summary["phone_status"] = phone_status
    steps = summary["steps"]
    verified, evidence, excluded = [], [], []
    for key in VERIFY + CONTEXT:
        entry = steps.get(key, {})
        if entry.get("status") != "ok":
            continue
        item = entry.get("artifact", {})
        path = artifact_path(summary["run_id"], key, item)
        try:
            data = path.read_bytes() if path else b""
            if not data or hashlib.sha256(data).hexdigest() != item.get("sha256"):
                raise ValueError
            validate_png(data)
        except (ValueError, CaptureError, OSError):
            excluded.append(key)
            continue
        (verified if key in VERIFY else evidence).append(key)
    enabled = summary.get("debug_screenshots") or summary.get("email_enabled")
    summary["captures"] = dict(verified=len(verified), evidence=len(evidence), excluded=excluded,
                               status="complete" if len(verified) == 2 else "partial" if verified else
                               "none" if enabled else "disabled")
    if phone_status == "missed":
        level = "missed"
    elif steps.get("open", {}).get("status") != "ok":
        level = "failed"
    elif phone_status != "ok" or (enabled and len(verified) != 2) or excluded or any(
            steps.get(k, {}).get("status") == "failed" for k in CONTEXT):
        level = "partial"
    elif any(p["code"] in ("usb_transfer", "restart", "wake_retry", "guide_tap") or p["step"] in VERIFY
             for p in summary.get("progress", [])):
        level = "recovered"
    else:
        level = "ok"
    summary["report_level"] = level
    chosen, seen = [], set()
    for key in verified + (evidence if level != "ok" else []):
        if level == "recovered" and key not in VERIFY + ("evidence_before_guide", "evidence_before_usb", "evidence_before_restart",
                                                          "evidence_after_recovery"):
            continue
        item = steps[key]["artifact"]
        # The two independent timed captures are evidence of two instants even
        # when the screen stays byte-for-byte identical. Deduplicate context only.
        if (key in VERIFY or item["sha256"] not in seen) and len(chosen) < 4:
            chosen.append(key)
            seen.add(item["sha256"])
    summary["report_attachments"] = chosen


def attendance_notice(summary):
    """Use the last verified frame only. A blocked/failed late check supersedes an earlier preview."""
    steps = summary["steps"]
    key = "shot_late" if steps.get("shot_late", {}).get("status") != "skipped" else "shot_early"
    if key not in summary["report_attachments"] or steps["open"]["status"] != "ok":
        return None
    item = steps[key]["artifact"]
    path = artifact_path(summary["run_id"], key, item)
    if path is None:
        return None
    try:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            return None
        opened = datetime.fromisoformat(steps["open"]["at"])
        captured = datetime.fromisoformat(item["captured_at"])
        return attendance(recognize(data), opened, captured)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def clock(stamp):
    return datetime.fromisoformat(stamp).strftime("%H:%M:%S")


def compose(summary):
    level = summary["report_level"]
    steps, photos = summary["steps"], summary["captures"]
    planned = summary.get("planned_at")
    stamp = planned or summary["requested_at"]
    subject = f"{TITLES[level]}｜飞书闹钟｜{stamp[11:16]} {summary['label']}"
    schedule = []
    if summary.get("float_minutes"):
        schedule.append(f"原定时间：{summary['original_at'][:16]}（±{summary['float_minutes']} 分钟）")
        schedule.append(f"随机计划：{planned[:19]}")
    elif planned:
        schedule.append(f"计划时间：{planned[:19]}")
    if level == "missed":
        return subject, "\n".join(["没有触发记录，原因未确认。", *schedule,
                                   f"发现时间：{summary['requested_at'][:19]}", "没有补跑手机任务，本次无截图。"]), []
    opened = steps.get("open", {}).get("status") == "ok"
    lines = ["飞书已确认进入前台。" if opened else "未能确认飞书进入前台。",
             f"有效验证截图：{photos['verified']}/2", "",
             f"{stamp[:10]} · {summary['label']}" + (" · 定时执行" if planned else "")]
    if steps.get("attendance", {}).get("observed"):
        lines.insert(1, "打卡提示：" + steps["attendance"]["observed"])
    lines.extend(schedule)
    lines.append(f"实际触发：{clock(summary['requested_at'])}")
    released = steps.get("release", {}).get("at")
    if released:
        elapsed = datetime.fromisoformat(released) - datetime.fromisoformat(summary["requested_at"])
        lines.append(f"操作耗时：{max(0, round(elapsed.total_seconds()))} 秒")
    if opened:
        lines.append(f"飞书打开：{clock(steps['open']['at'])}")
    actions = {"usb_transfer": "识别 USB 弹窗，尝试选择「传输文件」", "usb_ready": "原手机已连接",
               "guide_tap": "华为「一步小窗」遮挡，尝试选择「稍后提示」",
               "guide_ready": "华为小窗引导已关闭，飞书已恢复前台",
               "restart": "重新打开飞书", "wake_retry": "再次尝试点亮屏幕"}
    events = []
    for item in summary.get("progress", []):
        text = actions.get(item["code"])
        if item["step"] in VERIFY and not text:
            text = STEPS[item["step"]] + "未通过，尝试补拍"
        if text:
            events.append((item["at"], text))
    for key, item in steps.items():
        if item["status"] in ("failed", "interrupted"):
            reason = REASONS.get(item.get("code"), "未成功，具体原因请查看执行详情。")
            if key == "evidence_baseline" and item.get("code") == "adb_timeout":
                reason = "初始截图超过 5 秒，已继续执行。"
            if item.get("code") == "system_dialog" and "小窗" in item.get("observed", ""):
                reason = "华为小窗引导遮挡，未确认恢复。"
            events.append((item["at"], STEPS[key] + "：" + reason))
    for key in photos["excluded"]:
        events.append((steps[key]["at"], STEPS[key] + "：文件缺失或未通过复核，未附加。"))
    if events:
        lines.extend(["", "异常与处理"])
        lines.extend(f"{clock(at)}  {text}" for at, text in sorted(events))
    lines.extend(["", "执行结果"])
    names = {"device": "手机连接", "wake": "手机亮屏", "wait": "飞书停留", "screen": "手机熄屏"}
    for key in ("device", "wake", "open", *VERIFY, "wait", "close", "screen"):
        item = steps.get(key, {})
        result = {"ok": "完成", "failed": "失败", "skipped": "未执行", "interrupted": "中断",
                  "started": "未确认"}.get(item.get("status"), "未执行")
        if key in photos["excluded"]:
            result = "文件复核失败"
        if key in ("close", "screen") and result == "失败":
            result = "未确认"
        timestamp = (item.get("artifact") or {}).get("captured_at") or item.get("at")
        at = clock(timestamp) + "  " if timestamp else ""
        lines.append(f"{at}{names.get(key, STEPS[key])}：{result}")
    files = []
    lines.extend(["", "本次附件"])
    for key in summary["report_attachments"]:
        item = steps[key]["artifact"]
        kind = "验证图" if key in VERIFY else "现场图，非验证"
        files.append(str(store.ROOT / item["path"]))
        caption = {"shot_early": "第一张", "shot_late": "第二张"}.get(key, STEPS[key])
        lines.append(f"{clock(item['captured_at'])}  {caption}（{kind}） · {Path(item['path']).name}")
    if all(k in summary["report_attachments"] for k in VERIFY):
        early, late = (steps[k]["artifact"] for k in VERIFY)
        if early["sha256"] == late["sha256"]:
            lines.append("两次独立截图的画面相同，拍摄时间见上方。")
    if not files:
        lines.append("未取得可附加的本次截图。")
    lines.extend(["", f"运行编号：{summary['run_id'][-8:]}"])
    return subject, "\n".join(lines), files
