"""No device, system settings or personal screenshots required."""
import io
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from scripts import feishu_vision as vision
from scripts.feishu_vision import Label
from scripts.feishu_reader import fg


class VisionTest(unittest.TestCase):
    def setUp(self):
        self.opened = datetime.fromisoformat("2026-01-01T08:54:47+08:00")
        self.preview = [Label("消息", .23, .27), Label("消息", .08, .98),
                        Label("假勤", .26, .32), Label("08:54", .91, .32),
                        Label("上班极速打卡成功", .37, .35)]
        self.guide = [Label("一步小窗", .5, .8, .5), Label("稍后提示", .31, .94),
                      Label("下一步", .73, .94)]

    def result(self, labels):
        return vision.attendance(labels, self.opened, self.opened + timedelta(seconds=26))

    def test_message_minute_may_cross_capture_minute(self):
        self.assertEqual(self.result(self.preview), "假勤显示上班极速打卡成功（消息时间 08:54）")

    def test_reminders_wrong_rows_old_or_ambiguous_times_and_overlays(self):
        for labels in [
            self.preview[:-1] + [Label("上班打卡提醒", .37, .35)],
            self.preview[:-1] + [Label("上班极速打卡成功", .37, .43)],
            self.preview[:3] + [Label("08:53", .91, .32), self.preview[-1]],
            self.preview + [Label("08:55", .92, .32)],
            self.preview + self.guide, self.preview + [Label("允许", .3, .7)],
            self.preview[1:], self.preview[:1] + self.preview[2:],
        ]:
            with self.subTest(labels=labels):
                self.assertIsNone(self.result(labels))

    def test_ocr_timeout_is_inconclusive(self):
        with patch.object(vision.subprocess, "run", side_effect=subprocess.TimeoutExpired("swift", 3)):
            self.assertEqual(vision.recognize(b"png"), [])

    def test_button_requires_title_and_both_labels_in_expected_order(self):
        self.assertEqual(vision.guide_button(self.guide, 1000, 2000), (310, 1880))
        for bad in [self.guide[1:], self.guide[:2], self.guide + [self.guide[1]],
                    [self.guide[0], Label("稍后提示", .8, .94), self.guide[2]]]:
            self.assertIsNone(vision.guide_button(bad, 1000, 2000))


class GuideTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        activity = "com.ss.android.lark/.main.app.MainActivity"
        self.engine = fg["Recovery"]("mock", "mock", activity, directory, poll=0)
        self.engine.handle_guide = True
        self.engine.awake = Mock(return_value=True)
        self.engine.call = Mock(return_value="")
        self.fs = fg["Focus"]("2", "0", activity, "com.ss.android.lark", "BASE_APPLICATION", activity)
        self.popup = fg["Focus"]("1", "0", vision.DOCK + "/com.huawei.hwdockbar.DialogBootAnimationGuideActivity",
                                 vision.DOCK, "APPLICATION", vision.DOCK + "/.DialogBootAnimationGuideActivity")
        buf = io.BytesIO()
        Image.new("RGB", (400, 800)).save(buf, "PNG")
        self.frame = (buf.getvalue(), "2026-01-01T08:54:52+08:00")
        self.engine.capture_png = Mock(return_value=self.frame)
        self.enterContext(patch.dict(self.engine.dismiss_guide.__globals__, guide_target=Mock(return_value=(90, 724))))

    def taps(self):
        return [c.args for c in self.engine.call.call_args_list if c.args[:3] == ("shell", "input", "tap")]

    def test_unknown_window_never_uses_ocr_as_authorization(self):
        other = fg["Focus"]("1", "0", self.popup.name, "other", self.popup.kind, self.popup.activity)
        self.engine.read_focus = Mock(return_value=other)
        self.assertFalse(self.engine.verify_capture("shot_early"))
        self.assertFalse(self.taps())

    def test_window_changed_before_tap(self):
        self.engine.read_focus = Mock(side_effect=[self.popup, self.popup, self.fs])
        self.assertFalse(self.engine.verify_capture("shot_early"))
        self.assertFalse(self.taps())

    def test_tap_only_once_even_if_guide_reappears_in_late_process(self):
        self.engine.read_focus = Mock(side_effect=[self.popup]*3 + [self.fs]*3)
        self.assertTrue(self.engine.verify_capture("shot_early"))
        self.engine.captures.clear()
        self.engine.read_focus = Mock(return_value=self.popup)
        self.assertFalse(self.engine.verify_capture("shot_late"))
        self.assertEqual(self.taps(), [("shell", "input", "tap", "90", "724")])
        self.assertTrue((self.engine.directory / "before-guide.png").exists())
        self.assertFalse((self.engine.directory / "verification-late.png").exists())

    def test_guide_appears_while_capturing(self):
        self.engine.read_focus = Mock(side_effect=[self.fs, self.popup] + [self.popup]*3 + [self.fs]*3)
        self.assertTrue(self.engine.verify_capture("shot_early"))
        self.assertEqual(len(self.taps()), 1)
        self.assertEqual(self.engine.capture_png.call_count, 3)
