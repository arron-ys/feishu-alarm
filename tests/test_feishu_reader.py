"""Synthetic Android pages, no real device, message contents or Mail."""
from datetime import datetime, timedelta
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from scripts.feishu_reader import Reader, exclusive, store, target
from scripts.reader_history import History, offset
from scripts.reader_page import Box, CHAT, MAIN, PACKAGE, Page, Stop


def node(rid="", text="", box="0,0][400,800", children="", **attrs):
    extra = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    return (f'<node package="{PACKAGE}" resource-id="{PACKAGE}:id/{rid}" text="{text}" '
            f'bounds="[{box}]" enabled="true" {extra}>{children}</node>')


def tree(children):
    return "<hierarchy>" + children + "</hierarchy>UI dumped"


def tabs(selected):
    children = "".join(node(box=b, clickable="true", selected=str(t == selected).lower(),
                            children=node("textItem", t, "0,0][0,0"))
                       for t, b in [("消息", "0,740][80,795"), ("日历", "220,740][290,795")])
    return node("main_tab_bottom_bar", box="0,740][400,800", children=children)


def inbox(name="项目群", copies=1):
    row = node("content_view", box="0,200][400,300", clickable="true",
               children=node("open_feed_avatar") + node(text=name, box="80,205][180,230")
               + node(text="另一群", box="80,260][180,289"))
    return tree(tabs("消息") + node("tab_first", selected="true") + node(text=name)
                + node("rv_inbox", box="0,120][400,740", children=row * copies))


def chat(bubbles=""):
    return tree(node("group_name", "项目群", "85,45][180,85") + node("text", "消息", selected="true")
                + node("chat_message_list_view", box="0,80][400,720", children=bubbles)
                + node("id_tab_divider", box="0,145][400,146")
                + node("chat_banner_container", box="0,146][400,200")
                + node("chat_keyboard_container", box="0,720][400,800"))


def main(raw):
    return Page(raw, (400, 800), MAIN)


class ReaderTests(unittest.TestCase):
    def test_reader_uses_migrated_range_and_stops_on_unreadable_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            store, DATA_DIR=Path(tmp), ALARMS_FILE=Path(tmp) / "alarms.json",
            SETTINGS_FILE=Path(tmp) / "settings.json"
        ):
            store.save_settings(dict(float_minutes=20))
            store.ALARMS_FILE.write_text('[{"id":"old","days":[1],"hour":8,"minute":58}]')
            with patch.object(store, "next_enabled_alarm", return_value=None) as check, exclusive():
                self.assertEqual(check.call_args.args[0][0]["float_minutes"], 20)
            store.ALARMS_FILE.write_text('[')
            with self.assertRaises(ValueError), exclusive():
                self.fail()

    def test_only_one_authorized_usb(self):
        for listing in ("", "x offline usb:1", "x unauthorized usb:1", "x device",
                        "x device usb:1\ny device usb:2"):
            with self.assertRaises(Stop):
                target("List of devices attached\n" + listing)
        self.assertEqual(target("List of devices attached\nx device usb:3"), "x")

    def test_same_nonblocking_lock_as_alarm(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, "DATA_DIR", Path(tmp)), \
                patch.object(store, "ALARMS_FILE", Path(tmp) / "alarms.json"):
            with exclusive():
                with self.assertRaises(Stop), exclusive():
                    self.fail()
            with patch.object(store, "next_enabled_alarm", return_value=({}, datetime.now() + timedelta(minutes=1))):
                with self.assertRaises(Stop), exclusive():
                    self.fail()

    def test_use_clickable_parent_and_only_inbox_title(self):
        page = main(inbox())
        self.assertEqual(page.tab("日历")[0].center, (255, 767))
        self.assertEqual(page.conversation("项目群").center, (130, 217))
        self.assertIsNone(page.conversation("另一群"))
        self.assertIsNone(page.conversation("项目"))
        with self.assertRaises(Stop):
            page.tab("发送")
        with self.assertRaises(Stop):
            main(inbox(copies=2)).conversation("项目群")

    def test_malformed_foreign_and_dialog(self):
        for data in ("", inbox().replace(PACKAGE, "other"), inbox()[:-30],
                     tree(node(**{"class": "android.app.Dialog"}))):
            with self.assertRaises(Stop):
                main(data)

    def test_changed_row_cancels_before_input(self):
        r = Reader.__new__(Reader)
        r.page = main(inbox())
        r.image = Image.new("RGB", (400, 800))
        r.focus = object()
        r.guard = Mock(return_value=r.focus)
        r.dump = Mock(return_value=inbox("其他"))
        r.shell = Mock()
        with self.assertRaises(Stop):
            r.open_group("项目群")
        r.shell.assert_not_called()

    def test_group_title_and_safe_swipe(self):
        page = Page(chat(), (400, 800), CHAT)
        with self.assertRaises(Stop):
            page.thread("其他群")
        area = page.thread("项目群")
        self.assertEqual(area, Box(0, 200, 400, 720))
        _, _, y, _, end, _ = area.swipe(True)
        self.assertTrue(area.top < y < end < area.bottom)

    def test_local_date_timezone_weekday_and_column(self):
        raw = tree(tabs("日历") + node("ud_tab_title", "日历", selected="true")
                   + node("label_title", "2026年12月") + node("timeZoneTV", "GMT+8")
                   + node(text="周五", box="80,125][110,150") + node(text="25", box="80,151][110,180")
                   + node(box="60,125][180,740", scrollable="true", **{"class": "DayInstanceView"}))
        now = datetime.fromisoformat("2026-12-25T12:00:00+08:00")
        self.assertEqual(main(raw).today(now), Box(60, 180, 180, 740))
        for wrong in ("GMT+8", "周五", "2026年12月", 'text="25"'):
            with self.assertRaises(Stop):
                main(raw.replace(wrong, "x")).today(now)

    def test_overlap_uses_geometry_even_for_repeated_text(self):
        def page(starts):
            bubbles = "".join(node("bubble_layout_content_slot", "相同", f"10,{y}][390,{y+35}")
                              for y in starts)
            return Page(chat(bubbles), (400, 800), CHAT)
        full = Image.frombytes("L", (400, 820), random.Random(3).randbytes(400 * 820))
        history = History()
        newer = full.crop((0, 300, 400, 820))
        older = full.crop((0, 0, 400, 520))
        box = Box(0, 200, 400, 720)
        history.add(newer, box, page([125, 215, 540]))
        history.add(older, box, page([275, 515]))
        self.assertEqual(len(history.starts), 3)
        self.assertFalse(history.add(older, box, page([275, 515])))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "recent.png"
            self.assertEqual(history.save(path, 3), 3)
            with Image.open(path) as stitched:
                self.assertEqual(stitched.convert("L"), full)
        with self.assertRaises(Stop):
            offset(newer, Image.new("L", newer.size))

    def test_foreground_loss_stops_before_input(self):
        r = Reader.__new__(Reader)
        r.page = main(inbox())
        r.focus = object()
        r.guard = Mock(return_value=object())
        r.shell = Mock()
        with self.assertRaises(Stop):
            r.open_tab("日历")
        r.shell.assert_not_called()

    def test_no_fallback_to_another_chat(self):
        r = Reader.__new__(Reader)
        r.page = Page(chat(), (400, 800), CHAT)
        r.step = Mock()
        with self.assertRaises(Stop):
            r.chat("不同的群", 10)
        r.step.assert_not_called()

    @patch("scripts.feishu_reader.time.sleep")
    def test_cleanup_still_sleeps_after_failed_close(self, _sleep):
        from scripts.feishu_reader import CheckError
        r = Reader.__new__(Reader)
        r.phone = Mock(launched=True)
        r.close_after = r.sleep_after = True
        r.shell = Mock(side_effect=[CheckError("offline", "断连"), "", "mWakefulness=Dozing"])
        with self.assertRaisesRegex(Stop, "断连"):
            r.finish()
        self.assertEqual(r.shell.call_args_list[1].args, ("input", "keyevent", "KEYCODE_SLEEP"))

    @patch("scripts.feishu_reader.time.sleep")
    def test_loading_reobserves_without_input(self, _sleep):
        from io import BytesIO
        r = Reader.__new__(Reader)
        r.number = 0
        r.phone = Mock()
        png = BytesIO()
        Image.new("RGB", (400, 800)).save(png, format="PNG")
        r.phone.capture_png.return_value = (png.getvalue(), "test")
        r.guard = Mock()
        r.guard.return_value.name = PACKAGE + "/" + MAIN
        r.dump = Mock(side_effect=["", inbox(), "", ""])
        r.shell = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            r.directory = Path(tmp)
            r.observe()
            self.assertIsNotNone(r.page.conversation("项目群"))
            with self.assertRaises(Stop):
                r.observe()
        r.shell.assert_not_called()
        self.assertEqual(r.dump.call_count, 4)
