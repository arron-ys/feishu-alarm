"""桌面窗口回归。数据固定在临时目录，手机动作使用替身。"""

import fcntl
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from alarm_app import gui, sequence, store


class AlarmWindowTest(unittest.TestCase):
    def setUp(self):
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
        self.addCleanup(self.app.close)
        self.app.root.update()

    def test_edit_keeps_disabled_and_fixed_duration(self):
        store.save_alarms([dict(store.default_alarm(), enabled=False, wait_seconds=5)])
        self.app.edit_alarm(store.load_alarms()[0])
        self.app.root.update()
        dialog = next(w for w in self.app.root.winfo_children() if isinstance(w, gui.Toplevel))
        save = dialog.winfo_children()[-1].winfo_children()[-1]
        self.assertEqual(save.cget("text"), "保存")
        self.assertTrue(save.winfo_ismapped())
        save.event_generate("<Button-1>")
        self.app.root.update()
        self.assertFalse(dialog.winfo_exists())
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
        })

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

    def test_manual_action_uses_settings_and_persists_result(self):
        app = self.app
        store.save_state({"last_result": {"finished_at": "2026-12-22 08:58:00", "label": "早上闹钟", "ok": False}})
        app._refresh_header()
        self.assertIn("早上闹钟", app.header.state[2])
        with patch.object(gui.messagebox, "askyesno", return_value=False), patch.object(sequence.subprocess, "Popen") as run:
            app.run_now()
            run.assert_not_called()
        self.assertFalse((store.DATA_DIR / store.MANUAL_RESULT_NAME).exists())
        with patch.object(gui.messagebox, "askyesno", return_value=True), patch.object(
            sequence.subprocess, "Popen"
        ) as run, patch.object(sequence, "read_process", return_value=(0, "")), patch.object(sequence, "submit_report", return_value=True):
            app.run_now()
            self.assertEqual(app.header.state[2:], ("手动执行", "执行中"))
            self.finish_manual_action().assert_not_called()
            self.assertEqual(run.call_args.args[0], [
                str(sequence.SEQUENCE_SCRIPT), "--wait", "30", "--alarm-name", "手动执行", "--report-verification",
                "--debug-shots",
            ])
        self.assertEqual(app.header.state[3], "失败")  # exit 0 alone proves nothing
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
            self.assertEqual(reopened.header.state[2:], app.header.state[2:])
        finally:
            reopened.close()
        later = (datetime.now() + timedelta(seconds=1)).isoformat(sep=" ")
        store.save_state({"last_result": {"finished_at": later, "label": "新的定时闹钟", "ok": True}})
        app._refresh_header()
        self.assertIn("新的定时闹钟", app.header.state[2])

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
        self.assertEqual(self.app.header.state[3], "发信失败")
        self.assertTrue(store.load_latest_result()["ok"])

    def test_manual_action_does_not_overlap_existing_run(self):
        with (store.DATA_DIR / "sequence.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with patch.object(gui.messagebox, "askyesno", return_value=True), patch.object(sequence.subprocess, "Popen") as run:
                self.app.run_now()
                self.finish_manual_action().assert_called_once()
                run.assert_not_called()
        self.assertFalse((store.DATA_DIR / store.MANUAL_RESULT_NAME).exists())


if __name__ == "__main__":
    unittest.main()
