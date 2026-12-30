"""Read only the Huawei guide and the current Feishu attendance row, locally."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

DOCK = "com.huawei.hwdockbar"
GUIDE = ("一步小窗", "稍后提示", "下一步")
SCRIPT = Path(__file__).with_name("feishu-vision.swift")


@dataclass(frozen=True)
class Label:
    text: str
    x: float
    y: float
    confidence: float = 1.0


def recognize(png, timeout=3):
    if sys.platform == "win32":
        from alarm_app import windows_ocr
        return windows_ocr.recognize(png, timeout)
    if timeout <= 0 or not SCRIPT.is_file() or not Path("/usr/bin/swift").is_file():
        return []
    try:
        result = subprocess.run(["/usr/bin/swift", str(SCRIPT)], input=png, capture_output=True,
                                timeout=timeout, check=True)
        labels = [Label(**item) for item in json.loads(result.stdout)]
        return [p for p in labels if isinstance(p.text, str) and 0 < p.x < 1 and 0 < p.y < 1]
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return []


def guide_button(labels, width, height):
    groups = [[p for p in labels if p.text == t] for t in GUIDE]
    if not all(len(g) == 1 for g in groups):
        return None
    title, later, next_step = (g[0] for g in groups)
    if (title.confidence >= .5 and min(later.confidence, next_step.confidence) >= .8
            and .30 < title.x < .70 and .45 < title.y < later.y
            and .05 < later.x < .48 and .52 < next_step.x < .95
            and later.y > .65 and abs(later.y - next_step.y) < .04):
        return round(later.x * width), round(later.y * height)
    return None


def guide_target(xml, png, ocr_timeout):
    # PNG dimensions have already been validated by capture_png.
    w, h = (int.from_bytes(png[i:i + 4], "big") for i in (16, 20))
    if not 0 < w < h:
        return None
    start, end = xml.find("<hierarchy"), xml.find("</hierarchy>")
    labels = []
    if 0 <= start < end:
        try:
            root = ET.fromstring(xml[start:end + len("</hierarchy>")])
        except ET.ParseError:
            return None
        for node in root.iter("node"):
            text = node.get("text") or node.get("content-desc")
            if text not in GUIDE:
                continue
            if (node.get("package") != DOCK or node.get("enabled") != "true"
                    or any(p.text == text for p in labels)):
                return None
            bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            if not bounds:
                return None
            l, t, r, b = map(int, bounds.groups())
            if not (0 <= l < r <= w and 0 <= t < b <= h):
                return None
            labels.append(Label(text, (l+r)/(2*w), (t+b)/(2*h)))
    if len(labels) == 3:
        return guide_button(labels, w, h)
    return guide_button(recognize(png, ocr_timeout), w, h)


def attendance(labels, opened, captured):
    """Only a fresh, unambiguous success in the visible 假勤 conversation counts."""
    if any(p.text in (*GUIDE, "允许", "取消", "确定", "拒绝", "同意", "我知道了") for p in labels):
        return None
    if not any(p.text == "消息" and p.y > .90 and p.x < .25 for p in labels):
        return None
    rows = [p for p in labels if p.text in ("假勤", "假勤机器人") and .13 < p.x < .5
            and any(m.text == "消息" and .08 < m.y < p.y < .91 for m in labels)]
    if len(rows) != 1:
        return None
    row = rows[0]
    messages = [p for p in labels if p.text in ("上班极速打卡成功", "下班极速打卡成功")
                and p.confidence >= .8 and .01 < p.y - row.y < .05 and row.x < p.x < .65]
    times = [p for p in labels if p.x > .7 and abs(row.y - p.y) < .015
             and p.confidence >= .8 and re.fullmatch(r"[0-2]?\d:[0-5]\d", p.text)]
    if len(messages) != 1 or len(times) != 1:
        return None
    hh, mm = map(int, times[0].text.split(":"))
    if hh > 23 or not 0 <= (captured - opened).total_seconds() <= 60:
        return None
    # The preview only exposes a minute, never an exact attendance timestamp.
    stamp = captured.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if not opened.replace(second=0, microsecond=0) <= stamp <= captured:
        return None
    return f"假勤显示{messages[0].text}（消息时间 {stamp:%H:%M}）"
