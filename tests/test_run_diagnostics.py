"""故障验收。实际运行项目脚本，ADB 和 Mail 使用隔离替身。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from alarm_app import run_log, scheduler, sequence, store

PROJECT = store.ROOT
SCRIPT = sequence.SEQUENCE_SCRIPT
ADB = r'''#!/bin/zsh
case "$*" in
  devices) printf 'List of devices attached\nPRIVATE-SERIAL\tdevice\n' ;;
  'shell dumpsys window policy') echo 'showing=false' ;;
  'shell dumpsys window')
    if [[ "$CASE" == disconnected ]]; then
      echo "adb: error: device 'PRIVATE-SERIAL' not found" >&2
      exit 7
    fi
    if [[ "$CASE" == proximity ]]; then
      echo 'mCurrentFocus=Window{1a2b u0 Emui:ProximityWnd}'
      echo 'mFocusedApp=ActivityRecord{2b3c u0 com.ss.android.lark/.main.app.MainActivity}'
    else
      echo 'mCurrentFocus=Window{1a2b u0 com.ss.android.lark/.main.app.MainActivity}'
    fi
    ;;
  'shell dumpsys power')
    if [[ -f "$FIXTURE/asleep" ]]; then echo 'mWakefulness=Dozing'; else echo 'mWakefulness=Awake'; fi ;;
  'shell am start '*) touch "$FIXTURE/app" ;;
  'shell am force-stop '*) rm -f -- "$FIXTURE/app" ;;
  'shell pidof '*) [[ -f "$FIXTURE/app" ]] || exit 1; echo 123 ;;
  'shell input keyevent KEYCODE_SLEEP')
    if [[ "$CASE" == cleanup ]]; then echo 'adb: device offline' >&2; exit 8; fi
    touch "$FIXTURE/asleep"
    ;;
  'exec-out screencap -p')
    if [[ "$CASE" == cleanup ]]; then echo 'image unavailable' >&2; exit 9; fi
    /bin/cat "$FIXTURE/fixture.png"
    ;;
esac
'''
MAIL = r'''#!/bin/zsh
touch "$FIXTURE/mail_called"
if [[ "$CASE" == mail ]]; then
  echo 'Not authorized to send Apple events to Mail: example@example.test (-1743)' >&2
  exit 6
fi
[[ -s "$3" && -s "$4" ]]
'''


class DiagnosticTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="Feishu Alarm ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for folder in ("scripts", "tools/platform-tools", "bin", "data"):
            (self.root / folder).mkdir(parents=True)
        self.script = self.root / "scripts" / SCRIPT.name
        shutil.copy2(SCRIPT, self.script)
        shutil.copy2(PROJECT / "alarm_app/assets/mobius.png", self.root / "fixture.png")
        for name, content in {"tools/platform-tools/adb": ADB, "scripts/send-screenshots-mail.sh": MAIL,
                              "bin/sleep": "#!/bin/zsh\nexit 0\n"}.items():
            file = self.root / name
            file.write_text(content)
            file.chmod(0o755)
        self.enterContext(patch.multiple(store, ROOT=self.root, DATA_DIR=self.root / "data",
                                        ALARMS_FILE=self.root / "data/alarms.json",
                                        STATE_FILE=self.root / "data/scheduler-state.json",
                                        SETTINGS_FILE=self.root / "data/settings.json"))
        self.enterContext(patch.object(sequence, "SEQUENCE_SCRIPT", self.script))
        self.enterContext(patch.object(scheduler, "LOG_FILE", self.root / "logs/alarm-scheduler.log"))
        self.enterContext(patch.dict(os.environ, {"FIXTURE": str(self.root), "CASE": "ok", "FEISHU_ALARM_DRY_RUN": "0",
                                                 "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}))

    def run_case(self, case, screenshots=False, email=False, recipient="example@example.test"):
        with patch.dict(os.environ, {"CASE": case}):
            result = sequence.run_sequence(1, "测试闹钟", settings={
                "debug_screenshots": screenshots, "email_enabled": email, "email_to": recipient,
            })
        self.assertFalse(result.logging_error)
        summary = run_log.read_summary(result.run_id)
        path = run_log.run_directory(result.run_id) / "events.jsonl"
        raw = path.read_text()
        self.assertNotIn("PRIVATE-SERIAL", raw)
        self.assertNotIn("example@example.test", raw)
        return summary, [json.loads(line) for line in raw.splitlines()]

    def test_untriggered_slot_is_logged_without_replay(self):
        previous = datetime(2026, 12, 23, 8, 57, 59)
        recovered = datetime(2026, 12, 23, 9, 1, 0)
        alarm = dict(store.default_alarm(), hour=8, minute=58)
        state = {"observed_schedule": {"checked_at": previous.isoformat(), "slots": scheduler.subscribed_slots([alarm])}}
        scheduler.record_missed(state, recovered, [alarm])
        scheduler.record_missed(state, recovered, [alarm])
        run_id = run_log.scheduled_id(alarm["id"], datetime(2026, 12, 23, 8, 58))
        summary = run_log.read_summary(run_id)
        self.assertEqual(summary["status"], "missed")
        self.assertIn("原因未确认", summary["first_failure"]["observed"])
        self.assertEqual(summary["steps"]["launch"]["status"], "skipped")
        self.assertEqual(scheduler.LOG_FILE.read_text().count(run_id), 1)

    def test_scheduled_run_shares_id_with_dispatch_and_does_not_repeat(self):
        class Clock(datetime):
            @classmethod
            def now(cls):
                return cls(2026, 12, 23, 8, 58, 5)

        alarm = dict(store.default_alarm(), hour=8, minute=58, wait_seconds=1)
        store.save_alarms([alarm])
        store.save_settings({"debug_screenshots": False, "email_enabled": False})
        with patch.object(scheduler, "datetime", Clock):
            scheduler.tick()
            scheduler.tick()
        run_id = run_log.scheduled_id(alarm["id"], Clock(2026, 12, 23, 8, 58))
        summary = run_log.read_summary(run_id)
        self.assertEqual(summary["source"], "scheduled")
        self.assertEqual(summary["planned_at"], "2026-12-23 08:58:00")
        self.assertEqual(summary["status"], "ok")
        log = scheduler.LOG_FILE.read_text()
        self.assertEqual(sum("到点执行" in line and run_id in line for line in log.splitlines()), 1)
        self.assertFalse(store.load_alarms()[0]["enabled"])

    def test_missing_script_still_has_a_run_record(self):
        with patch.object(sequence, "SEQUENCE_SCRIPT", self.root / "missing"):
            summary, events = self.run_case("ok")
        self.assertEqual([entry["step"] for entry in events[:3]], ["dispatch", "queue", "queue"])
        error = summary["first_failure"]
        self.assertEqual((error["step"], error["code"], error["exit_code"]), ("launch", "launch_error", 2))
        self.assertEqual(summary["steps"]["device"]["status"], "skipped")

    def test_disconnect_after_open_command(self):
        summary, _ = self.run_case("disconnected")
        error = summary["first_failure"]
        self.assertEqual(summary["steps"]["device"]["status"], "ok")
        self.assertEqual((error["step"], error["code"], error["exit_code"]), ("open", "disconnected", 7))
        self.assertIn("打开指令返回 0", error["observed"])
        self.assertIn("[标识已隐藏]", error["observed"])

    def test_proximity_records_focus_and_activity(self):
        summary, _ = self.run_case("proximity", email=True)
        error = summary["first_failure"]
        self.assertEqual(error["code"], "proximity")
        self.assertIn("焦点=Emui:ProximityWnd", error["observed"])
        self.assertIn("当前 Activity=com.ss.android.lark/.main.app.MainActivity", error["observed"])
        self.assertIn("已查到飞书进程", error["observed"])
        self.assertEqual(summary["steps"]["mail"]["status"], "skipped")

    def test_screenshot_write_failure_skips_mail_but_finishes_phone_actions(self):
        (self.root / "screen_shot").touch()
        summary, _ = self.run_case("ok", email=True)
        self.assertEqual(summary["first_failure"]["code"], "shot_write")
        self.assertEqual(summary["steps"]["shot_late"]["status"], "failed")
        self.assertEqual(summary["steps"]["mail"]["status"], "skipped")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertFalse((self.root / "mail_called").exists())

    def test_mail_submit_failure_preserves_system_error(self):
        summary, _ = self.run_case("mail", email=True)
        error = summary["first_failure"]
        self.assertEqual((error["step"], error["code"], error["exit_code"]), ("mail", "mail_submit", 6))
        self.assertIn("-1743", error["observed"])
        self.assertEqual(summary["steps"]["shot_early"]["status"], "ok")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")

    def test_mail_is_opt_in_for_new_installation(self):
        settings = store.load_settings()
        self.assertEqual(settings["email_to"], "")
        self.assertFalse(settings["email_enabled"])
        self.assertEqual(settings, json.loads(store.SETTINGS_FILE.read_text()))

    def test_missing_mail_recipient_is_reported_without_sending(self):
        summary, _ = self.run_case("ok", email=True, recipient="")
        self.assertEqual(summary["status"], "verification_failed")
        self.assertEqual(summary["first_failure"]["code"], "mail_recipient_missing")
        self.assertEqual(summary["steps"]["shot_early"]["status"], "ok")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertFalse((self.root / "mail_called").exists())

    def test_abrupt_exit_recovers_pending_step(self):
        code = """
import os, sys
from pathlib import Path
from alarm_app import run_log, store
store.ROOT = Path(sys.argv[1])
with run_log.RunLog('测试闹钟', 'manual') as record:
    record.event('dispatch', 'ok')
    record.event('open', 'started')
    run_log.recover_interrupted()
    assert run_log.read_summary(record.run_id)['status'] == 'running'
    print(record.run_id, flush=True)
    os._exit(99)
"""
        result = subprocess.run([sys.executable, "-B", "-c", code, str(self.root)], cwd=PROJECT,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 99, result.stderr)
        run_id = result.stdout.strip()
        run_log.recover_interrupted()
        summary = run_log.read_summary(run_id)
        self.assertEqual(summary["status"], "interrupted")
        self.assertEqual(summary["first_failure"]["step"], "open")
        self.assertEqual(summary["steps"]["mail"]["status"], "skipped")
        self.assertEqual(run_log.latest_summary()["run_id"], run_id)

    def test_cleanup_failure_preserves_first_failure(self):
        summary, _ = self.run_case("cleanup", screenshots=True)
        self.assertEqual(summary["first_failure"]["step"], "shot_early")
        self.assertEqual(summary["steps"]["screen"]["code"], "offline")
        self.assertEqual(summary["status"], "failed")

    def test_mail_submitted_reports_delivery_unconfirmed(self):
        summary, _ = self.run_case("ok", email=True)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")
        self.assertIn("收件未确认", summary["steps"]["mail"]["observed"])

    def test_diagnostic_path_failure_is_reported_without_aborting_phone_actions(self):
        (self.root / "logs").touch()
        result = sequence.run_sequence(1, "测试闹钟", settings={
            "debug_screenshots": False, "email_enabled": False, "email_to": "example@example.test",
        })
        self.assertTrue(result.ok)
        self.assertTrue(result.logging_error)
        self.assertTrue((self.root / "asleep").exists())

    def test_terminal_event_recovered_as_completed(self):
        with run_log.RunLog("测试闹钟", "manual") as journal:
            journal.event("screen", "ok", observed="Dozing")
            journal._append({"at": run_log.now_text(), "step": "finished", "status": "ok", "exit_code": 0})
        run_log.recover_interrupted()
        self.assertEqual(run_log.read_summary(journal.run_id)["status"], "ok")
