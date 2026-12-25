"""闹钟卡片、页首与设置项。"""

from tkinter import Entry, Frame, Label

from alarm_app.appearance import (
    ACCENT, BG, CARD, CARD_OFF, DIM, EDGE, EDIT, FIELD, FONT, MUTED, PANEL, RED, TEXT, Surface,
)
from alarm_app.store import FLOAT_MINUTES, format_days, format_time


class Header(Surface):
    def __init__(self, parent, skin, settings=False, on_details=None):
        super().__init__(parent, skin, 87 if settings else 138)
        self.settings = settings
        self.state = ("", "", "")
        self.details_visible = False
        if on_details:
            self.details = Label(self, text="查看详情", font=(FONT, -12), bg=BG, fg=ACCENT, cursor="hand2",
                                 highlightthickness=1, highlightbackground=BG, highlightcolor=ACCENT, takefocus=True)
            for action in ("<ButtonRelease-1>", "<Return>", "<space>"):
                self.details.bind(action, lambda _: on_details())

    def update_status(self, state, details=False):
        if state != self.state or details != self.details_visible:
            self.state = state
            self.details_visible = details
            self.redraw()

    def paint(self, w, h):
        self.photo(0, 0, self.skin.header(w, h))
        aw, ah, right, top = (141, 86, 15, 1) if self.settings else (174, 106, 8, 5)
        self.photo(w-right-aw, top, self.skin.ribbon(aw, ah))
        self.text(22, 39, "设置" if self.settings else "飞书闹钟", 30, bold=True)
        if self.settings:
            return
        upcoming, last, result = self.state
        self.text(22, 80, "下一响", 12, DIM)
        self.text(84, 80, upcoming, 16, ACCENT, True)
        y = 109
        self.text(22, y, "当前执行" if result == "执行中" else "上次执行", 12, DIM)
        reserved = 226 if self.details_visible else 155
        line = self.text(84, y, last or "暂无记录", 12, MUTED, limit=max(70, w-reserved))
        if result:
            x = self.bbox(line)[2]+7
            if result == "执行中":
                bg, fg = "#233653", "#b4dbff"
            elif result in ("部分异常", "发信结果未确认"):
                bg, fg = "#393451", "#d1c4ff"
            elif result.endswith("失败") or result in ("中断", "未触发", "设备忙", "日志未保存"):
                bg, fg = "#3b2a3c", "#ffc3cc"
            else:
                bg, fg = "#1d3741", "#ade6d5"
            width = max(36, 12 + self.skin.font(11, False, FONT).measure(result))
            self.panel(x, y-9, width, 18, bg, bg, 5)
            self.text(x+width/2, y, result, 11, fg, anchor="center")
        if self.details_visible:
            self.create_window(w-22, y, window=self.details, anchor="e")


class AlarmCard(Surface):
    def __init__(self, parent, skin, alarm, toggle, edit, delete):
        super().__init__(parent, skin, 104, focusable=True)
        self.alarm = alarm
        self.toggle_alarm, self.edit_alarm, self.delete_alarm = toggle, edit, delete
        self.configure(cursor="hand2")
        self._pressed = None
        self.bind("<ButtonPress-1>", self._down)
        self.bind("<ButtonRelease-1>", self._up)
        self.bind("<space>", lambda _: self.toggle_alarm(alarm["id"], not alarm["enabled"]))
        self.bind("<Return>", lambda _: self.edit_alarm(alarm))
        self.bind("<Delete>", lambda _: self.delete_alarm(alarm))
        self.bind("<BackSpace>", lambda _: self.delete_alarm(alarm))

    def target(self, x, y):
        w, h = self.winfo_width(), self.winfo_height()
        if not (0 <= x < w and 0 <= y < h):
            return None
        if x >= w-66 and 10 <= y < 57:
            return "switch"
        if x > w-55 and y >= 57:
            return "delete"
        if x < w-100 or (w-98 <= x <= w-55 and y >= 57):
            return "edit"
        return None

    def _down(self, event):
        self.focus_set()
        self._pressed = self.target(event.x, event.y)

    def _up(self, event):
        action, self._pressed = self._pressed, None
        if not action or self.target(event.x, event.y) != action:
            return
        if action == "switch":
            self.toggle_alarm(self.alarm["id"], not self.alarm["enabled"])
        elif action == "edit":
            self.edit_alarm(self.alarm)
        else:
            self.delete_alarm(self.alarm)

    def paint(self, w, h):
        on = self.alarm["enabled"]
        self.panel(0, 0, w, h, PANEL if on else CARD_OFF, ACCENT if self.focus_get() == self else EDGE)
        self.text(17, 38, format_time(self.alarm), 43, TEXT if on else DIM,
                  family="Helvetica Neue")
        repeat = format_days(self.alarm["days"])
        if not self.alarm["days"] and self.alarm.get("once_at"):
            result = self.alarm.get("once_result")
            status = {"ok": "已完成", "failed": "失败", "missed": "已错过",
                      "interrupted": "中断", "verification_failed": "部分异常"}.get(result)
            repeat = "仅一次 · " + (status or self.alarm["once_at"][5:10])
        detail = self.alarm["label"]+"  ·  "+repeat
        self.text(17, 76, detail, 13, MUTED, limit=w-120)
        self.switch(w-55, 24, on)
        self.text(w-70, 69, "编辑", 12, EDIT, anchor="center")
        self.text(w-30, 69, "删除", 12, RED, anchor="center")


class SwitchControl(Surface):
    def __init__(self, parent, skin, value, command):
        super().__init__(parent, skin, 34, bg="#18263d", focusable=True)
        self.value = value
        self.command = command
        self.clickable(self.toggle)

    def toggle(self):
        self.value = not self.value
        self.redraw()
        self.command(self.value)

    def paint(self, w, h):
        self.switch((w-38)//2, (h-22)//2, self.value)
        if self.focus_get() == self:
            self.create_rectangle(1, 1, w-2, h-2, outline=ACCENT)


def setting_row(canvas, y, icon, bg, ink, title, description):
    canvas.panel(16, y-16, 32, 32, bg, bg, 8)
    canvas.icon(32, y, icon, ink, 18)
    canvas.text(60, y-8, title, 15, TEXT, True)
    canvas.text(60, y+12, description, 12, MUTED)


class SettingsPanel(Frame):
    def __init__(self, parent, skin, settings, email_var, debug, mail, save_email):
        super().__init__(parent, bg=BG, height=205)
        self.face = SettingsFace(self, skin, 205)
        self.face.place(x=0, y=0, relwidth=1, relheight=1)
        self.debug = SwitchControl(self, skin, settings["debug_screenshots"], debug)
        self.mail = SwitchControl(self, skin, settings["email_enabled"], mail)
        self.debug.place(relx=1, x=-61, y=17, width=48, height=34)
        self.mail.place(relx=1, x=-61, y=84, width=48, height=34)
        self.field_border = Frame(self, bg="#415572")
        self.field_border.place(x=60, y=154, relwidth=1, width=-76, height=35)
        field = Frame(self.field_border, bg=FIELD)
        field.pack(fill="both", expand=True, padx=1, pady=1)
        self.entry = Entry(field, textvariable=email_var, font=(FONT, -13), bg=FIELD, fg=TEXT,
                           insertbackground=TEXT, relief="flat", bd=0, highlightthickness=0,
                           disabledbackground=CARD_OFF, disabledforeground=DIM)
        self.entry.pack(fill="both", expand=True, padx=8, pady=3)
        self.entry.bind("<Return>", lambda _: save_email())
        self.entry.bind("<FocusOut>", lambda _: save_email())
        self.set_email_enabled(settings["email_enabled"])

    def set_email_enabled(self, enabled):
        self.entry.configure(state="normal" if enabled else "disabled")


class SettingsFace(Surface):
    def paint(self, w, h):
        self.panel(0, 0, w, h)
        setting_row(self, 34, "debug", "#293b57", "#a7d8ff", "调试", "额外保存飞书验证截图")
        self.create_line(16, 67, w-16, 67, fill="#3c4b67")
        setting_row(self, 101, "mail", "#34314c", "#d1c4ff", "执行报告", "邮件含截图，异常时附现场画面")
        self.text(60, 141, "收件邮箱", 12, MUTED)


class RangeChoice(Surface):
    def __init__(self, parent, skin, minutes, choose):
        super().__init__(parent, skin, 32, bg="#18263d", focusable=True)
        self.minutes = minutes
        self.selected = False
        self.clickable(lambda: choose(minutes))

    def paint(self, w, h):
        fill = "#274963" if self.selected else FIELD
        border = ACCENT if self.selected or self.focus_get() == self else EDGE
        self.panel(0, 0, w, h, fill, border, 8)
        self.text(w/2, h/2, f"±{self.minutes}", 13, ACCENT if self.selected else MUTED,
                  self.selected, anchor="center")


class FloatingPanel(Surface):
    def __init__(self, parent, skin, settings, on_change):
        super().__init__(parent, skin, 145)
        self.minutes = settings["float_minutes"]
        self.on_change = on_change
        self.toggle = SwitchControl(self, skin, settings["float_enabled"], self.changed)
        self.toggle.place(relx=1, x=-61, y=15, width=48, height=34)
        self.row = Frame(self, bg="#18263d")
        self.options = {}
        for minutes in FLOAT_MINUTES:
            option = RangeChoice(self.row, skin, minutes, self.select)
            option.pack(side="left", expand=True, fill="x", padx=3)
            self.options[minutes] = option
        self.refresh()

    def select(self, minutes):
        if self.toggle.value and minutes != self.minutes:
            self.minutes = minutes
            self.changed(True)

    def changed(self, enabled):
        self.on_change(enabled, self.minutes)
        self.refresh()

    def refresh(self):
        if self.toggle.value:
            self.row.place(x=13, y=84, relwidth=1, width=-26, height=32)
        else:
            self.row.place_forget()
        self.configure(height=145 if self.toggle.value else 91)
        for minutes, option in self.options.items():
            option.selected = minutes == self.minutes
            option.redraw()
        self.redraw()

    def paint(self, w, h):
        self.panel(0, 0, w, h)
        setting_row(self, 32, "clock", "#243a54", ACCENT, "随机时间浮动", "仅限重复闹钟，跳过原定的整分钟")
        if self.toggle.value:
            self.text(16, 68, "浮动范围（分钟）", 12, MUTED)
        self.text(16, h-15 if self.toggle.value else h-23, "一次性闹钟按原定时间响，手动执行立即开始。", 12, MUTED)


class GuideLink(Surface):
    def __init__(self, parent, skin, command):
        super().__init__(parent, skin, 67, focusable=True)
        self.clickable(command)

    def paint(self, w, h):
        self.panel(0, 0, w, h, border=ACCENT if self.focus_get() == self else EDGE)
        setting_row(self, h/2, "book", "#213d45", "#a4e6e2", "使用说明", "华为手机：关闭防误触模式")
        self.icon(w-22, h/2, "chevron", DIM, 14)
