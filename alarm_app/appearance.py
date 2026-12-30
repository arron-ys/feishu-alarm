"""靛蓝极光的绘图资源及可用鼠标、键盘操作的控件。"""

from alarm_app.runtime import WINDOWS
from functools import lru_cache
from math import cos, radians, sin
from pathlib import Path
from tkinter import Canvas
from tkinter.font import Font

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageOps, ImageTk

BG = "#111b2d"
CARD = "#192940"
CARD_OFF = "#142034"
TEXT = "#edf3ff"
MUTED = "#b0c0d6"
DIM = "#a2b2cb"
ACCENT = "#a6e6ff"
EDIT = "#b8c4ff"
RED = "#f6abb5"
EDGE = "#344764"
TAB_BG = "#121c2d"
FIELD = "#111d31"
INK = "#102243"
FONT = "Microsoft YaHei UI" if WINDOWS else "PingFang SC"
DIGITS = "Segoe UI" if WINDOWS else "Helvetica Neue"
PRIMARY = ((0, "#9ae5ff"), (.47, "#a7ccff"), (1, "#b9b5ff"))
PANEL = ((0, "#1b2c48"), (.56, "#16263e"), (1, "#18263d"))
SWITCH = ((0, "#6881fa"), (1, "#83c1ff"))
ASSETS = Path(__file__).with_name("assets")
ICONS = ("clock", "settings", "plus", "play", "debug", "mail", "book", "chevron")


def gradient(width, height, stops, angle):
    if isinstance(stops, str):
        return Image.new("RGB", (width, height), stops)
    colors = [(point, ImageColor.getrgb(color)) for point, color in stops]
    table = []
    for level in range(256):
        t = level / 255
        for (a, start), (b, end) in zip(colors, colors[1:]):
            if t <= b:
                mix = (t - a) / (b - a)
                table.extend(round(x + (y - x) * mix) for x, y in zip(start, end))
                break
    strip = Image.frombytes("RGB", (256, 1), bytes(table))
    dx, dy = sin(radians(angle)), -cos(radians(angle))
    span = abs(dx * width) + abs(dy * height)
    x0 = (max(0, -dx * width) + max(0, -dy * height)) * 254 / span + .5
    return strip.transform((width, height), Image.Transform.AFFINE,
                           (dx * 254 / span, dy * 254 / span, x0, 0, 0, .5),
                           Image.Resampling.BILINEAR)


class Skin:
    def __init__(self, root):
        self.root = root
        with Image.open(ASSETS / "mobius.png") as art:
            self.art = art.convert("RGBA")
        with Image.open(ASSETS / "icons.png") as icons:
            self.atlas = icons.getchannel("A")
        # Photos must be owned by this Tk interpreter.
        self.surface = lru_cache(maxsize=48)(self._surface)
        self.icon = lru_cache(maxsize=48)(self._icon)
        self.ribbon = lru_cache(maxsize=4)(self._ribbon)
        self.header = lru_cache(maxsize=4)(self._header)
        self.font = lru_cache(maxsize=32)(self._font)

    def _surface(self, w, h, radius, fill, border, angle):
        scale = 3
        size = (w * scale, h * scale)
        outer = Image.new("L", size)
        ImageDraw.Draw(outer).rounded_rectangle((0, 0, size[0]-1, size[1]-1),
                                                radius * scale, fill=255)
        inner = Image.new("L", size)
        ImageDraw.Draw(inner).rounded_rectangle((scale, scale, size[0]-scale-1, size[1]-scale-1),
                                                max(0, radius-1) * scale, fill=255)
        surf = Image.new("RGB", (w, h), border)
        surf.paste(gradient(w, h, fill, angle), mask=inner.resize((w, h), Image.Resampling.LANCZOS))
        surf.putalpha(outer.resize((w, h), Image.Resampling.LANCZOS))
        return ImageTk.PhotoImage(surf, master=self.root)

    def _icon(self, name, color, size):
        offset = ICONS.index(name) * 72
        mask = self.atlas.crop((offset, 0, offset+72, 72)).resize((size, size), Image.Resampling.LANCZOS)
        tile = Image.new("RGBA", (size, size), color)
        tile.putalpha(mask)
        return ImageTk.PhotoImage(tile, master=self.root)

    def _ribbon(self, width, height):
        return ImageTk.PhotoImage(self.art.resize((width, height), Image.Resampling.LANCZOS), master=self.root)

    def _header(self, w, h):
        distance = Image.radial_gradient("L").point(lambda v: min(255, round(v * 1.52)))
        glow = ImageOps.invert(distance).resize((520, 260))
        mask = Image.new("L", (w, h))
        mask.paste(glow, (w-285, -115))
        fade = ImageOps.invert(Image.linear_gradient("L")).resize((w, h))
        mask = ImageChops.multiply(mask, fade)
        result = Image.new("RGB", (w, h), BG)
        result.paste("#263957", (0, 0, w, h), mask)
        return ImageTk.PhotoImage(result, master=self.root)

    def _font(self, size, bold, family):
        return Font(root=self.root, family=family, size=-size, weight="bold" if bold else "normal")


class Surface(Canvas):
    def __init__(self, parent, skin, height, *, bg=BG, focusable=False):
        super().__init__(parent, width=1, height=height, bg=bg, bd=0, highlightthickness=0,
                         takefocus=focusable)
        self.skin = skin
        self.photos = []
        self.bind("<Configure>", lambda _: self.redraw())
        if focusable:
            self.bind("<FocusIn>", lambda _: self.redraw())
            self.bind("<FocusOut>", lambda _: self.redraw())

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w > 2 and h > 2:
            self.delete("all")
            self.photos.clear()
            self.paint(w, h)

    def photo(self, x, y, image, anchor="nw"):
        self.photos.append(image)
        self.create_image(x, y, image=image, anchor=anchor)

    def panel(self, x, y, w, h, fill=PANEL, border=EDGE, radius=13, angle=118):
        self.photo(x, y, self.skin.surface(max(3, int(w)), max(3, int(h)), radius, fill, border, angle))

    def icon(self, x, y, name, color, size):
        self.photo(x, y, self.skin.icon(name, color, size), anchor="center")

    def text(self, x, y, string, size, color=TEXT, bold=False, *, anchor="w", limit=0, family=FONT):
        font = self.skin.font(size, bold, family)
        if limit and font.measure(string) > limit:
            low, high = 0, len(string)
            while low < high:
                mid = (low + high + 1) // 2
                if font.measure(string[:mid] + "…") <= limit:
                    low = mid
                else:
                    high = mid - 1
            string = string[:low] + "…"
        return self.create_text(x, y, text=string, font=font, fill=color, anchor=anchor)

    def switch(self, x, y, enabled):
        self.panel(x, y, 38, 22, SWITCH if enabled else "#364155",
                   "#99bcff" if enabled else "#546175", 11, 100)
        knob_x = x + (19 if enabled else 3)
        self.create_oval(knob_x, y+3, knob_x+16, y+19, fill="#f6f9ff", outline="")

    def clickable(self, command):
        self.configure(cursor="hand2")
        self.pressed = False
        def down(_):
            self.focus_set()
            self.pressed = True
            self.redraw()
        def up(event):
            active = self.pressed
            self.pressed = False
            self.redraw()
            if active and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
                command()
        self.bind("<ButtonPress-1>", down)
        self.bind("<ButtonRelease-1>", up)
        self.bind("<Return>", lambda _: command())
        self.bind("<space>", lambda _: command())


class Action(Surface):
    def __init__(self, parent, skin, title, command, icon, kind="secondary"):
        bg = TAB_BG if kind == "tab" else BG
        super().__init__(parent, skin, 46 if kind == "tab" else 42, bg=bg, focusable=True)
        self.title, self.symbol, self.kind = title, icon, kind
        self.selected = False
        self.clickable(command)

    def paint(self, w, h):
        focus = self.focus_get() == self
        if self.kind == "tab":
            ink = "#b4dbff" if self.selected else MUTED
            if self.selected or focus:
                bg = "#233653" if self.selected else TAB_BG
                self.panel(0, 0, w, h, bg, ACCENT if focus else bg, 9)
            self.icon(w/2, h/2-8, self.symbol, ink, 20)
            self.text(w/2, h/2+11, self.title, 11, ink, True, anchor="center")
            return
        disabled = self.cget("state") == "disabled"
        primary = self.kind == "primary" and not disabled
        bg = PRIMARY if primary else "#1b2a40"
        color = DIM if disabled else INK if primary else TEXT
        border = "#cbdaff" if primary else "#35465f"
        inset = int(self.pressed)
        self.panel(inset, inset, w-2*inset, h-2*inset, bg, ACCENT if focus else border, 10, 103)
        if not self.symbol:
            self.text(w/2, h/2+inset, self.title, 15, color, True, anchor="center")
            return
        tw = self.skin.font(14, True, FONT).measure(self.title)
        self.icon((w-tw-24)/2+8, h/2+inset, self.symbol, color, 16)
        self.text((w-tw-24)/2+24, h/2+inset, self.title, 14, color, True)
