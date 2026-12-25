"""Align consecutive chat screenshots without reading message text as instructions."""

from collections import Counter
from PIL import Image

from scripts.reader_page import Stop


def offset(newer, older):
    """Find a unique downward shift using only rows with distinctive pixels."""
    if newer.size != older.size:
        raise Stop("消息区域大小已改变。")
    if newer == older:
        return 0

    def rows(image):
        # Avoid avatars, the scroll bar, and the jump-to-bottom button.
        w, h = image.size
        strip = image.crop((w // 6, 0, w * 3 // 4, h)).convert("L")
        data = strip.tobytes()
        lines = [data[i:i + strip.width] for i in range(0, len(data), strip.width)]
        counts = Counter(lines)
        return lines, {line: y for y, line in enumerate(lines) if counts[line] == 1}

    a, first = rows(newer)
    b, second = rows(older)
    votes = Counter(second[row] - y for row, y in first.items() if row in second)
    matches = []
    for shift, count in votes.most_common(5):
        length = len(a) - shift
        if 0 < shift and length >= len(a) * .18 and count >= 25:
            if sum(x == y for x, y in zip(a, b[shift:])) >= length * .90:
                matches.append(shift)
    if len(matches) != 1:
        raise Stop("相邻画面无法可靠对齐，请按原图核对已覆盖的消息。")
    return matches[0]


class History:
    def __init__(self):
        self.previous = None
        self.distance = 0
        self.starts = set()
        self.strips = []

    def add(self, image, area, page):
        shift = image.height if self.previous is None else offset(self.previous, image)
        if shift == 0:
            return False
        self.distance += shift
        self.previous = image
        self.strips.append(image.crop((0, 0, image.width, shift)))
        # Count actual bubble starts, never pinned banners, previews or reactions.
        for node in page.find("bubble_layout_content_slot", page.get("chat_message_list_view")):
            box = page.box(node)
            if area.top <= box.top < area.bottom:
                self.starts.add(box.top - area.top - self.distance)
        return True

    def save(self, path, limit):
        if not self.starts:
            raise Stop("没有识别到消息气泡。")
        first = sorted(self.starts)[-limit:][0]
        width = self.previous.width
        # Keep a little context above the first bubble for the sender/time.
        top = max(0, self.distance + first - width // 5)
        result = Image.new("RGB", (width, self.distance - top))
        y = -top
        for image in reversed(self.strips):
            result.paste(image, (0, y))
            y += image.height
        result.save(path)
        return min(limit, len(self.starts))
