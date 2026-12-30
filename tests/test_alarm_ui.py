"""桌面窗口回归。数据固定在临时目录，手机动作使用替身。"""

from alarm_app.runtime import acquire
import sys
import gc
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from alarm_app import gui, sequence, store
from alarm_app.editor import window_text
from alarm_app.run_log import RunLog


class AlarmWindowTest(unittest.TestCase):
    def setUp(self):
        # Cleanups run in reverse order. Collect Tk cycles on the main thread
        # after closing and releasing the window, before another worker starts.
        self.addCleanup(gc.collect)
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        directory = Path(sandbox.name)
        for key, value in {
            "ROOT": directory,
            "DATA_DIR": directory,
            "ALARMS_FILE": directory / "alarms.json",
            "STATE_FILE": directory / "state.json",
            "SETTINGS_FILE": directory / "settings.json",
        }.items():
            change = patch.object(store, key, value)
            change.start()
            self.addCleanup(change.stop)
        store.save_settings({"email_to": "alarm@example.com", "email_enabled": True, "debug_screenshots": True})
        self.app = gui.AlarmApp()
        self.callback_errors = []
        self.app.root.report_callback_exception = lambda typ, exc, tb: self.callback_errors.append(exc)
        self.addCleanup(self.assertEqual, self.callback_errors, [])
        self.addCleanup(delattr, self, "app")
        self.addCleanup(self.app.close)
        self.app.root.update()

    def test_edit_keeps_disabled_and_fixed_duration(self):
        store.save_alarms([dict(store.default_alarm(), enabled=False, wait_seconds=5)])
        self.app.edit_alarm(store.load_alarms()[0])
        self.app.root.update()
        self.assertEqual(self.app.page, "editor")
        self.assertFalse(self.app.tabbar.winfo_ismapped())
        self.click(self.app.editor.save_button)
        self.assertEqual(self.app.page, "alarms")
        self.assertTrue(self.app.tabbar.winfo_ismapped())
        alarm = store.load_alarms()[0]
        self.assertFalse(alarm["enabled"])
        self.assertEqual(alarm["wait_seconds"], 30)

    def test_settings_survive_navigation(self):
        app = self.app
        self.assertEqual(app.page, "alarms")
        app.show_page("settings")
        app.root.update()
        panel = app.settings_panel
        self.assertTrue(panel.entry.winfo_ismapped())
        panel.debug.toggle()
        panel.mail.toggle()
        self.assertEqual(panel.entry.cget("state"), "disabled")
        panel.mail.toggle()
        panel.entry.delete(0, "end")
        panel.entry.insert(0, "edited@example.org")
        app.show_page("guide")
        app.show_page("settings")
        app.root.update()
        self.assertTrue(panel.debug.winfo_ismapped())
        self.assertEqual(panel.entry.get(), "edited@example.org")
        self.assertEqual(store.load_settings(), {
            "email_to": "edited@example.org", "email_enabled": True, "debug_screenshots": False,
            "float_enabled": True, "float_minutes": 5,
        })

    def test_guide_instructions_fit_without_scrolling(self):
        app = self.app
        app.show_page("settings")
        app.show_page("guide")

        def labels(parent):
            for child in parent.winfo_children():
                if isinstance(child, gui.Label):
                    yield child
                yield from labels(child)

        instructions = list(labels(app.pages["guide"]))
        text = "".join(label.cget("text") for label in instructions)
        for phrase in ("一步小窗", "搜索「智慧多窗」", "关闭「智慧多窗应用栏」", "「系统」或「辅助功能」"):
            self.assertIn(phrase, text)
        for size in ("400x640", "420x720"):
            with self.subTest(size=size):
                app.root.geometry(size)
                app.root.update()
                for label in instructions:
                    message = label.cget("text")
                    self.assertTrue(label.winfo_viewable(), message)
                    self.assertGreaterEqual(label.winfo_width(), label.winfo_reqwidth(), message)
                    self.assertGreaterEqual(label.winfo_height(), label.winfo_reqheight(), message)
                    self.assertLessEqual(label.winfo_rooty() + label.winfo_height(),
                                         app.tabbar.winfo_rooty(), message)

    def test_tab_round_trips_repaint_nested_widgets(self):
        app = self.app
        store.save_alarms([store.default_alarm()])
        # Use a genuine isolated history entry. The periodic refresh correctly
        # hides the link when only its visible state has been forced on.
        with RunLog("临时记录", "manual") as journal:
            journal.finish("ok")
        app.refresh(reload=True)
        app._refresh_header()
        self.assertTrue(app.header.details_visible)
        app.root.update()
        card = app.list_frame.winfo_children()[0]
        targets = {
            "alarms": (app.header, app.header.details, app.scroller, card, app.add_button, app.run_button),
            "settings": (app.settings_panel.face, app.settings_panel.entry, app.guide_link),
            "guide": (app.back_button,),
        }
        exposed = set()
        for widgets in targets.values():
            for widget in widgets:
                widget.bind("<Expose>", lambda event: exposed.add(event.widget), add="+")
        for button, page in ((app.tabs["settings"], "settings"), (app.guide_link, "guide"),
                             (app.back_button, "settings"), (app.tabs["alarms"], "alarms")) * 2:
            exposed.clear()
            button.event_generate("<ButtonPress-1>", x=10, y=10)
            button.event_generate("<ButtonRelease-1>", x=10, y=10)
            app.root.update()
            self.assertEqual(app.page, page)
            for widget in targets[page]:
                self.assertTrue(widget.winfo_viewable(), str(widget))
                self.assertIn(widget, exposed)

    def click(self, widget):
        self.assertTrue(widget.winfo_viewable())
        widget.event_generate("<ButtonPress-1>", x=8, y=8)
        widget.event_generate("<ButtonRelease-1>", x=8, y=8)
        self.app.root.update()

    def test_floating_selector_and_preview(self):
        app, editor = self.app, self.app.editor
        app.root.geometry("400x640")
        alarm = dict(store.default_alarm(), days=list(range(1, 8)), hour=18, minute=42)
        store.save_alarms([alarm])
        app.refresh(reload=True)
        app.edit_alarm(app.alarms[0])
        app.root.update()
        self.assertEqual(tuple(editor.ranges), (0, 5, 10, 15, 20, 30))
        self.assertTrue(editor.ranges[5].selected)
        self.assertTrue(editor.presets["每天"].selected)
        self.click(editor.ranges[15])
        self.assertIn("18:27 – 18:57", editor.floating.hint)
        self.assertIn("跳过 18:42", editor.floating.hint)
        self.assertEqual(store.load_alarms()[0]["float_minutes"], 5)
        self.click(editor.save_button)
        self.assertEqual(store.load_alarms()[0]["float_minutes"], 15)
        self.assertIn(store.next_enabled_alarm(app.alarms)[1].strftime("%H:%M:%S"), app.header.state[0])
        header = app.header
        items = [item for item in header.find_all() if header.type(item) == "text"]
        texts = [header.itemcget(item, "text") for item in items]
        self.assertEqual(texts[:4], ["飞书闹钟", "下一响", header.state[0], "上次执行"])
        self.assertEqual(header.coords(items[1])[1], header.coords(items[2])[1])
        card = app.list_frame.winfo_children()[0]
        self.assertIn("±15 分钟", [card.itemcget(i, "text") for i in card.find_all() if card.type(i) == "text"])
        self.click(card)
        self.click(editor.ranges[0])
        self.click(editor.save_button)
        self.assertEqual(store.load_alarms()[0]["float_minutes"], 0)
        self.assertTrue(app.header.state[0].endswith(" 18:42"))
        app.show_page("settings")
        app.root.update()
        self.assertLessEqual(app.guide_link.winfo_rooty() + app.guide_link.winfo_height(), app.tabbar.winfo_rooty())

    def test_new_draft_presets_one_shot_and_cancel(self):
        app, editor = self.app, self.app.editor
        store.save_settings(dict(float_minutes=30))
        self.click(app.add_button)
        self.assertFalse(editor.range_row.winfo_ismapped())
        self.assertTrue(editor.presets["仅一次"].selected)
        self.assertIn("不浮动", editor.floating.detail)
        self.click(editor.presets["工作日"])
        self.assertTrue(editor.ranges[5].selected)
        self.assertEqual(editor.selected_days, {1, 2, 3, 4, 5})
        self.click(editor.ranges[30])
        self.click(editor.presets["周末"])
        self.click(editor.days[1])
        self.assertEqual(editor.selected_days, {1, 6, 7})
        self.assertFalse(any(c.selected for c in editor.presets.values()))
        self.click(editor.presets["仅一次"])
        self.assertFalse(editor.range_row.winfo_ismapped())
        self.click(editor.presets["每天"])
        self.assertTrue(editor.ranges[30].selected)
        self.click(editor.cancel_button)
        self.assertFalse(store.load_alarms())
        self.assertFalse((store.DATA_DIR / "alarm-plans.json").exists())
        self.click(app.add_button)
        self.click(editor.save_button)
        saved = store.load_alarms()[0]
        self.assertTrue(saved["once_at"])
        self.assertTrue(saved["enabled"])
        self.assertEqual(saved["days"], [])

    def test_editor_geometry_and_draft_isolation(self):
        app, editor = self.app, self.app.editor
        store.save_alarms([dict(store.default_alarm(), hour=h, days=[1, 2, 3, 4, 5], float_minutes=10)
                           for h in (8, 18)])
        app.refresh(reload=True)
        app.edit_alarm(app.alarms[0])
        for size in ("420x720", "400x640"):
            app.root.geometry(size)
            app.root.update()
            for w in [editor.hour.entry, editor.name.entry, editor.save_button, *editor.presets.values(),
                      *editor.days.values(), *editor.ranges.values()]:
                self.assertTrue(w.winfo_viewable(), str(w))
                self.assertLessEqual(w.winfo_rootx()+w.winfo_width(), app.root.winfo_rootx()+app.root.winfo_width())
                self.assertLessEqual(w.winfo_rooty()+w.winfo_height(), app.root.winfo_rooty()+app.root.winfo_height())
            self.assertEqual(editor.save_button.winfo_height(), 42)
            self.assertGreaterEqual(editor.ranges[30].winfo_width(), 44)
            y = editor.days[3].winfo_rooty()
            self.click(editor.presets["仅一次"])
            self.assertEqual(y, editor.days[3].winfo_rooty())
            self.click(editor.presets["工作日"])
        self.click(editor.ranges[20])
        self.click(editor.cancel_button)
        self.assertEqual([a["float_minutes"] for a in store.load_alarms()], [10, 10])
        app.edit_alarm(app.alarms[0])
        app.root.update()
        self.assertTrue(editor.ranges[10].selected)
        self.click(editor.ranges[5])
        self.click(editor.save_button)
        self.assertEqual([a["float_minutes"] for a in store.load_alarms()], [5, 10])

    def test_keyboard_validation_and_midnight(self):
        app, editor = self.app, self.app.editor
        self.click(app.add_button)
        self.click(editor.presets["每天"])
        editor.hour.value.set("24")
        editor.minute.value.set("65")
        app.root.update()
        self.assertEqual(editor.save_button.cget("state"), "disabled")
        self.assertTrue(editor.error.cget("text"))
        editor.save()
        self.assertFalse(store.load_alarms())
        editor.hour.value.set("23")
        editor.minute.value.set("2")
        editor.minute.entry.event_generate("<FocusOut>")
        self.assertEqual(editor.minute.value.get(), "02")
        editor.hour.entry.focus_force()
        app.root.update()
        editor.hour.entry.event_generate("<Up>")
        app.root.update()
        self.assertEqual(editor.hour.value.get(), "00")
        self.assertIn("前一天 23:57", editor.floating.hint)
        self.assertIn("次日 00:03", window_text(23, 58, 5))
        self.assertEqual(editor.save_button.cget("state"), "normal")
        editor.hour.entry.event_generate("<Return>")
        app.root.update()
        self.assertEqual(app.page, "alarms")
        self.assertEqual(store.load_alarms()[0]["hour"], 0)
        self.click(app.add_button)
        editor.name.entry.focus_force()
        app.root.update()
        editor.name.entry.event_generate("<Escape>")
        app.root.update()
        self.assertEqual(app.page, "alarms")
        self.assertEqual(len(store.load_alarms()), 1)

    def test_scroll_keeps_bottom_actions_visible(self):
        app = self.app
        app.root.geometry("400x640")
        store.save_alarms([dict(store.default_alarm(), label=f"闹钟 {i}") for i in range(18)])
        app.refresh(reload=True)
        app.root.update()
        app.scroller.yview_moveto(.6)
        previous = app.scroller.yview()
        footer = app.run_button.winfo_rooty()
        app.show_page("settings")
        app.show_page("alarms")
        app.root.update()
        self.assertEqual(app.scroller.yview(), previous)
        self.assertEqual(app.run_button.winfo_rooty(), footer)
        self.assertLessEqual(footer + app.run_button.winfo_height(), app.tabbar.winfo_rooty())

    def finish_manual_action(self):
        app = self.app
        notice = app._messages.get(timeout=3)
        app._messages.put(notice)
        app.root.after_cancel(app._tick_after)
        with patch.object(gui.messagebox, "showwarning") as warning:
            app._tick_ui()
        return warning

    @unittest.skipUnless(sys.platform == "darwin", "Mac shell arguments")
    def test_manual_action_uses_settings_and_persists_result(self):
        app = self.app
        store.save_state({"last_result": {"finished_at": "2026-12-22 08:58:00", "label": "早上闹钟", "ok": False}})
        app._refresh_header()
        self.assertIn("早上闹钟", app.header.state[1])
        with patch.object(gui.messagebox, "askyesno", return_value=False), patch.object(sequence.subprocess, "Popen") as run:
            app.run_now()
            run.assert_not_called()
        self.assertFalse((store.DATA_DIR / store.MANUAL_RESULT_NAME).exists())
        with patch.object(gui.messagebox, "askyesno", return_value=True), patch.object(
            sequence.subprocess, "Popen"
        ) as run, patch.object(sequence, "read_process", return_value=(0, "")), patch.object(sequence, "submit_report", return_value=True):
            app.run_now()
            self.assertEqual(app.header.state[1:], ("手动执行", "执行中"))
            self.finish_manual_action().assert_not_called()
            self.assertEqual(run.call_args.args[0], [
                str(sequence.SEQUENCE_SCRIPT), "--wait", "30", "--alarm-name", "手动执行", "--report-verification",
                "--debug-shots",
            ])
        self.assertEqual(app.header.state[2], "失败")  # exit 0 alone proves nothing
        self.assertTrue(app.header.details_visible)
        app.show_run_details()
        app.root.update()
        dialogs = [child for child in app.root.winfo_children() if isinstance(child, gui.Toplevel)]
        self.assertEqual([dialog.title() for dialog in dialogs], ["执行详情"])
        dialogs[0].destroy()
        self.assertEqual(store.load_state()["last_result"]["label"], "早上闹钟")
        reopened = gui.AlarmApp()
        try:
            reopened.root.update()
            self.assertEqual(reopened.header.state[1:], app.header.state[1:])
        finally:
            reopened.close()
        later = (datetime.now() + timedelta(seconds=1)).isoformat(sep=" ")
        store.save_state({"last_result": {"finished_at": later, "label": "新的定时闹钟", "ok": True}})
        app._refresh_header()
        self.assertIn("新的定时闹钟", app.header.state[1])

    @unittest.skipUnless(sys.platform == "darwin", "Mac shell arguments")
    def test_manual_action_reports_verification_failure(self):
        store.save_settings({"email_to": "alarm@example.com", "email_enabled": True, "debug_screenshots": False})
        with patch.object(gui.messagebox, "askyesno", return_value=True), patch.object(
            sequence.subprocess, "Popen"
        ) as run, patch.object(sequence, "read_process", return_value=(0, "")), patch.object(
            sequence, "finish_verification", return_value=("verification_failed", 11)
        ):
            self.app.run_now()
            self.finish_manual_action().assert_not_called()
            self.assertIn("--debug-shots", run.call_args.args[0])
            self.assertNotIn("--send-mail", run.call_args.args[0])
            self.assertNotIn("alarm@example.com", run.call_args.args[0])
        self.assertEqual(self.app.header.state[2], "发信失败")
        self.assertTrue(store.load_latest_result()["ok"])

    def test_manual_action_does_not_overlap_existing_run(self):
        with (store.DATA_DIR / "sequence.lock").open("a") as lock:
            acquire(lock)
            with patch.object(gui.messagebox, "askyesno", return_value=True), patch.object(sequence.subprocess, "Popen") as run:
                self.app.run_now()
                self.finish_manual_action().assert_called_once()
                run.assert_not_called()
        self.assertFalse((store.DATA_DIR / store.MANUAL_RESULT_NAME).exists())


if __name__ == "__main__":
    unittest.main()
