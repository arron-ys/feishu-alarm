"""In-window alarm editor. Only Save hands a draft to the application."""

from datetime import datetime
from tkinter import Entry, Frame, Label, StringVar

from alarm_app.appearance import (
    ACCENT, BG, EDGE, FIELD, FONT, INK, MUTED, RED, TEXT, Action, Surface,
)
from alarm_app.store import DAY_LABELS, FLOAT_MINUTES, alarm_range, once_slot

FILL = "#192940"
PRESETS = {"仅一次": (), "工作日": (1, 2, 3, 4, 5), "周末": (6, 7), "每天": tuple(DAY_LABELS)}


def window_text(hour, minute, minutes):
    time = f"{hour:02d}:{minute:02d}"
    if not minutes:
        return f"{time}  按原定时间执行"

    def endpoint(offset):
        day, point = divmod(hour * 60 + minute + offset, 1440)
        prefix = {-1: "前一天 ", 0: "", 1: "次日 "}[day]
        return f"{prefix}{point // 60:02d}:{point % 60:02d}"

    return f"{endpoint(-minutes)} – {endpoint(minutes)}，跳过 {time} 这一分钟"


class EditorHeader(Surface):
    title = ""

    def paint(self, w, h):
        self.photo(0, 0, self.skin.header(w, h))
        self.photo(w-149, 0, self.skin.ribbon(134, 80))
        self.text(22, h/2, self.title, 25, bold=True)


class Field(Surface):
    def __init__(self, parent, skin, submit, limit=None):
        super().__init__(parent, skin, 86 if limit else 52)
        self.limit = limit
        self.value = StringVar(master=self)
        self.entry = Entry(self, textvariable=self.value, bd=0, highlightthickness=0,
                           relief="flat", bg=FILL, fg=TEXT, insertbackground=ACCENT,
                           selectbackground="#37577e", selectforeground=TEXT,
                           font=("Helvetica Neue", -56) if limit else (FONT, -15),
                           justify="center" if limit else "right")
        if limit:
            self.configure(width=112)
            self.entry.place(x=7, y=6, relwidth=1, width=-14, relheight=1, height=-12)
            self.entry.bind("<Up>", lambda _: self.step(1))
            self.entry.bind("<Down>", lambda _: self.step(-1))
            self.entry.bind("<ButtonRelease-1>", lambda _: self.entry.selection_range(0, "end"))
        else:
            self.entry.place(x=72, y=8, relwidth=1, width=-88, relheight=1, height=-16)
        self.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.entry.bind("<FocusIn>", self.focus_in)
        self.entry.bind("<FocusOut>", self.focus_out)
        self.entry.bind("<Return>", lambda _: submit())

    def focus_in(self, _):
        if self.limit:
            self.entry.selection_range(0, "end")
        self.redraw()

    def focus_out(self, _):
        if self.limit and self.number() is not None:
            self.value.set(f"{self.number():02d}")
        self.redraw()

    def number(self):
        raw = self.value.get()
        if 1 <= len(raw) <= 2 and raw.isdecimal() and int(raw) < self.limit:
            return int(raw)
        return None

    def step(self, delta):
        n = ((self.number() or 0) + delta) % self.limit
        self.value.set(f"{n:02d}")
        self.entry.selection_range(0, "end")
        return "break"

    def paint(self, w, h):
        border = ACCENT if self.focus_get() == self.entry else EDGE
        self.panel(0, 0, w, h, FILL, border)
        if not self.limit:
            self.text(15, h/2, "名称", 14)


class Choice(Surface):
    def __init__(self, parent, skin, title, kind, command):
        super().__init__(parent, skin, 36 if kind == "day" else 32, bg=FILL, focusable=True)
        self.title = title
        self.kind = kind
        self.selected = False
        self.clickable(command)

    def select(self, on):
        if self.selected != on:
            self.selected = on
            self.redraw()

    def paint(self, w, h):
        on = self.selected
        focused = self.focus_get() == self
        color = ACCENT if on else MUTED
        fill = "#274963" if on else FIELD
        border = ACCENT if on else EDGE
        if self.kind == "day":
            side = min(w, h)
            self.panel((w-side)//2, 0, side, side, ACCENT if on else FIELD,
                       TEXT if focused else ACCENT if on else FIELD, side//2)
            color = INK if on else MUTED
        else:
            if self.kind == "preset":
                fill = border = "#344c6c" if on else FIELD
                color = TEXT if on else MUTED
            self.panel(0, 0, w, h, fill, TEXT if focused else border, 8)
        self.text(w/2, h/2+int(self.pressed), self.title, 14 if self.kind == "day" else 13,
                  color, on, anchor="center")


class Group(Surface):
    def __init__(self, parent, skin, title, height):
        super().__init__(parent, skin, height)
        self.title = title
        self.detail = self.hint = ""

    def row(self, y, kind, options, choose):
        row = Frame(self, bg=FILL)
        row.place(x=12, y=y, relwidth=1, width=-24)
        buttons = {}
        for i, (key, title) in enumerate(options.items()):
            row.columnconfigure(i, weight=1, uniform="buttons")
            button = Choice(row, self.skin, title, kind, lambda k=key: choose(k))
            button.grid(row=0, column=i, sticky="ew", padx=2)
            buttons[key] = button
        return row, buttons

    def paint(self, w, h):
        self.panel(0, 0, w, h, FILL)
        self.text(15, 24, self.title, 14, bold=True)
        self.text(w-15, 24, self.detail, 12, MUTED, anchor="e")
        if self.hint:
            self.icon(22, h-25, "clock", ACCENT, 15)
            self.text(36, h-25, self.hint, 12, ACCENT)


class AlarmEditor(Frame):
    def __init__(self, parent, skin, commit, cancel):
        super().__init__(parent, bg=BG)
        self.commit = commit
        self.alarm = None
        self.header = EditorHeader(self, skin, 80)
        self.header.pack(fill="x")

        clock = Frame(self, bg=BG)
        clock.pack(pady=(4, 0), expand=True)
        self.hour = Field(clock, skin, self.save, 24)
        self.hour.pack(side="left")
        Label(clock, text=":", font=("Helvetica Neue", -39), fg=ACCENT, bg=BG).pack(side="left", padx=10)
        self.minute = Field(clock, skin, self.save, 60)
        self.minute.pack(side="left")
        self.error = Label(self, font=(FONT, -12), bg=BG, fg=RED)
        self.error.pack()
        self.name = Field(self, skin, self.save)
        self.name.pack(fill="x", padx=22, expand=True)

        self.repeat = Group(self, skin, "重复", 147)
        self.repeat.pack(fill="x", padx=22, pady=(14, 0), expand=True)
        _, self.presets = self.repeat.row(46, "preset", {k: k for k in PRESETS}, self.set_preset)
        _, self.days = self.repeat.row(94, "day", DAY_LABELS, self.toggle_day)

        # Reserve the same space so weekday buttons stay put when switching modes.
        slot = Frame(self, bg=BG, height=126)
        slot.pack(fill="x", padx=22, pady=(14, 0), expand=True)
        slot.pack_propagate(False)
        self.floating = Group(slot, skin, "时间浮动", 126)
        self.floating.pack(fill="x")
        options = {0: "关闭", **{n: f"±{n}" for n in FLOAT_MINUTES}}
        self.range_row, self.ranges = self.floating.row(46, "range", options, self.choose_range)
        for button in (*self.presets.values(), *self.days.values(), *self.ranges.values()):
            button.bind("<Return>", lambda _: self.save())

        footer = Frame(self, bg=BG)
        footer.pack(side="bottom", fill="x", padx=22, pady=(14, 20))
        footer.columnconfigure(0, weight=3, uniform="actions")
        footer.columnconfigure(1, weight=5, uniform="actions")
        self.cancel_button = Action(footer, skin, "取消", cancel, None)
        self.cancel_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.save_button = Action(footer, skin, "保存", self.save, None, "primary")
        self.save_button.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        for field in (self.hour, self.minute):
            field.value.trace_add("write", self.refresh)

    def begin(self, alarm, is_new):
        self.alarm = None
        self.is_new = is_new
        self.header.title = "添加闹钟" if is_new else "编辑闹钟"
        self.header.redraw()
        self.hour.value.set(f"{alarm['hour']:02d}")
        self.minute.value.set(f"{alarm['minute']:02d}")
        self.name.value.set(alarm["label"])
        self.selected_days = set(alarm["days"])
        self.minutes = alarm_range(alarm)
        self.alarm = alarm
        self.refresh()

    def set_preset(self, title):
        self.selected_days = set(PRESETS[title])
        self.refresh()

    def toggle_day(self, day):
        self.selected_days.symmetric_difference_update({day})
        self.refresh()

    def choose_range(self, minutes):
        self.minutes = minutes
        self.refresh()

    def refresh(self, *_):
        if self.alarm is None:
            return
        h, m = self.hour.number(), self.minute.number()
        valid = h is not None and m is not None
        self.error.configure(text="" if valid else "小时请输入 00–23，分钟请输入 00–59")
        self.save_button.configure(state="normal" if valid else "disabled", cursor="hand2" if valid else "")
        self.save_button.redraw()
        for title, button in self.presets.items():
            button.select(self.selected_days == set(PRESETS[title]))
        for day, button in self.days.items():
            button.select(day in self.selected_days)
        count = len(self.selected_days)
        self.repeat.detail = f"每周 {count} 天" if count else ""
        self.repeat.redraw()
        group = self.floating
        group.hint = ""
        if count:
            group.configure(height=126)
            group.detail = "分钟"
            self.range_row.place(x=12, y=46, relwidth=1, width=-24)
            for minutes, button in self.ranges.items():
                button.select(minutes == self.minutes)
            if valid:
                group.hint = window_text(h, m, self.minutes)
        else:
            group.configure(height=76)
            group.detail = "仅一次 · 不浮动"
            self.range_row.place_forget()
            if valid:
                stamp = self.alarm.get("once_at")
                if stamp and (h, m) == (self.alarm["hour"], self.alarm["minute"]):
                    point = datetime.fromisoformat(stamp)
                else:
                    point = once_slot(h, m)
                status = "按原定时间执行" if self.alarm["enabled"] else "已关闭"
                group.hint = f"{point:%Y-%m-%d  %H:%M}  {status}"
        group.redraw()

    def save(self):
        h, m = self.hour.number(), self.minute.number()
        if h is None or m is None:
            return
        draft = dict(self.alarm, hour=h, minute=m, days=sorted(self.selected_days),
                     float_minutes=self.minutes, label=self.name.value.get().strip() or "打开飞书")
        self.commit(draft, self.is_new)
