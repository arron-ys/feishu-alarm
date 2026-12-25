"""Read-only selectors for the Feishu Android views, independent of ADB."""

from dataclasses import dataclass
from datetime import datetime
import re
import xml.etree.ElementTree as ET

PACKAGE = "com.ss.android.lark"
MAIN = PACKAGE + ".main.app.MainActivity"
CHAT = PACKAGE + ".chatwindow.ChatWindowActivity"


class Stop(Exception):
    """Unverified page or action. Never replay an input on failure."""


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self):
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    def swipe(self, older):
        # Leave room for headers, the composer and the floating action button.
        x, mid = self.center
        delta = (self.bottom - self.top) // 5
        if delta < 60:
            raise Stop("可滚动区域过小。")
        if not older:
            delta = -delta
        return "swipe", x, mid - delta, x, mid + delta, 740


def one(items, name):
    if len(items) != 1:
        raise Stop(f"找到 {len(items)} 个{name}，无法唯一定位。")
    return items[0]


class Page:
    def __init__(self, raw, size, activity):
        self.width, self.height = size
        self.activity = activity
        try:
            end = "</hierarchy>"
            self.root = ET.fromstring(raw[raw.index("<hierarchy"):raw.index(end) + len(end)])
        except (ValueError, ET.ParseError):
            raise Stop("界面层级不可用，请核对本次现场图。") from None
        nodes = list(self.root.iter("node"))
        if not nodes or any(n.get("package") != PACKAGE for n in nodes):
            raise Stop("前台层级不属于飞书。")
        if any("Dialog" in n.get("class", "") or n.get("resource-id") in
               {"android:id/alertTitle", "android:id/button1"} for n in nodes):
            raise Stop("发现弹窗，已停止。")

    def find(self, name, parent=None):
        root = self.root if parent is None else parent
        return [n for n in root.iter("node") if n.get("resource-id") == PACKAGE + ":id/" + name]

    def get(self, name):
        return one(self.find(name), name)

    def box(self, node):
        match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if match and node.get("enabled") == "true":
            x, y, r, b = map(int, match.groups())
            if 0 <= x < r <= self.width and 0 <= y < b <= self.height:
                return Box(x, y, r, b)
        raise Stop("控件不可用或超出屏幕。")

    def tab(self, name):
        if self.activity != MAIN or name not in {"日历", "消息"}:
            raise Stop("不在飞书主页面。")
        bar = self.get("main_tab_bottom_bar")
        bounds = self.box(bar)
        if bounds.top < self.height * .75:
            raise Stop("未识别底部导航栏。")
        # On Huawei the label can have zero bounds. Use its clickable parent.
        matches = [child for child in bar if child.get("clickable") == "true"
                   and any(n.get("text") == name for n in self.find("textItem", child))]
        item = one(matches, name)
        box = self.box(item)
        if box.top < bounds.top or box.bottom > bounds.bottom:
            raise Stop("标签超出导航栏。")
        return box, item.get("selected") == "true"

    def inbox(self):
        if not self.tab("消息")[1] or self.get("tab_first").get("selected") != "true":
            raise Stop("未确认消息列表。")
        return self.box(self.get("rv_inbox"))

    def conversation(self, name):
        area = self.inbox()
        matches = []
        for row in self.find("content_view", self.get("rv_inbox")):
            # Ignore the shortcut strip and the second line of each preview.
            if row.get("clickable") != "true" or not self.find("open_feed_avatar", row):
                continue
            labels = [n for n in row.iter("node") if n.get("text")]
            if not labels or labels[0].get("text") != name:
                continue
            title = self.box(labels[0])
            box = self.box(row)
            x, y = title.center
            if not (box.left < x < box.right and area.top <= box.top < y < box.center[1]
                    and box.bottom <= area.bottom):
                raise Stop("会话标题位置无法确认。")
            matches.append(title)
        if len(matches) > 1:
            raise Stop(f"消息列表中有 {len(matches)} 个同名会话，请核对截图中各行的头像和时间。")
        return matches[0] if matches else None

    def thread(self, name):
        if self.activity != CHAT or self.get("group_name").get("text") != name:
            raise Stop("群聊页标题与目标不符。")
        if self.box(self.get("group_name")).bottom > self.height * .22 or not any(
            n.get("text") == "消息" and n.get("selected") == "true" for n in self.find("text")
        ):
            raise Stop("未确认群聊消息页。")
        area = self.box(self.get("chat_message_list_view"))
        top = max([area.top, self.box(self.get("id_tab_divider")).bottom] +
                  [self.box(n).bottom for n in self.find("chat_banner_container")])
        bottom = min(area.bottom, self.box(self.get("chat_keyboard_container")).top)
        if bottom - top < self.height * .3:
            raise Stop("消息区域被遮挡。")
        return Box(area.left, top, area.right, bottom)

    def today(self, now: datetime):
        if not self.tab("日历")[1] or not any(
            n.get("text") == "日历" and n.get("selected") == "true" for n in self.find("ud_tab_title")
        ):
            raise Stop("未确认日历视图。")
        if self.get("label_title").get("text") != f"{now.year}年{now.month}月":
            raise Stop("月份与手机日期不一致。")
        offset = now.strftime("%z")
        suffix = "" if offset[3:] == "00" else ":" + offset[3:]
        if self.get("timeZoneTV").get("text") != f"GMT{offset[0]}{int(offset[1:3])}{suffix}":
            raise Stop("日历时区与手机不一致。")
        views = [self.box(n) for n in self.root.iter("node")
                 if n.get("class", "").endswith("DayInstanceView") and n.get("scrollable") == "true"]
        weekday = "周" + "一二三四五六日"[now.weekday()]
        headers = {}
        for text in (weekday, str(now.day)):
            headers[text] = self.box(one([n for n in self.root.iter("node")
                                         if n.get("text") == text], text))
        column = one([v for v in views if all(v.left <= h.center[0] < v.right
                     and h.bottom < self.height * .4 for h in headers.values())], "当日时间列")
        top = max(column.top, headers[str(now.day)].bottom)
        bottom = column.bottom
        for n in self.find("append_event"):
            button = self.box(n)
            if button.left <= column.center[0] <= button.right:
                bottom = min(bottom, button.top)
        return Box(column.left, top, column.right, bottom)
