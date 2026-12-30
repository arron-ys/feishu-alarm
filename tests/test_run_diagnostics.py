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
from unittest.mock import Mock, patch

from alarm_app import run_log, scheduler, sequence, store

from scripts import feishu_foreground
PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = sequence.SEQUENCE_SCRIPT
FOREGROUND = vars(feishu_foreground)
ADB = r'''#!/bin/zsh
if [[ "$1" == "-s" ]]; then
  [[ "$2" == "PRIVATE-SERIAL" ]] || exit 90
  shift 2
elif [[ "$1" != "devices" ]]; then
  exit 91
fi
case "$*" in
  devices)
    [[ "$CASE" != no_device ]] || exit 0
    if [[ "$CASE" == unauthorized ]]; then printf 'X\tunauthorized\n'; exit 0; fi
    if [[ "$CASE" == multiple_devices ]]; then printf 'X\tdevice\nY\tdevice\n'; exit 0; fi
    printf 'List of devices attached\nPRIVATE-SERIAL\tdevice\n' ;;
  get-state)
    if [[ "$CASE" == usb && ! -e "$FIXTURE/reconnected" ]]; then
      touch "$FIXTURE/reconnected"
      echo 'adb: device offline' >&2
      exit 1
    fi
    echo device ;;
  'shell dumpsys window policy') echo 'showing=false' ;;
  'shell dumpsys window')
    if [[ "$CASE" == guide && -f "$FIXTURE/guide" && ! -f "$FIXTURE/tap" ]]; then
      echo 'mCurrentFocus=Window{1a2b u0 com.huawei.hwdockbar/com.huawei.hwdockbar.DialogBootAnimationGuideActivity}'
      echo 'mFocusedApp=ActivityRecord{2b3c u0 com.huawei.hwdockbar/.DialogBootAnimationGuideActivity}'
      echo '  Window #0 Window{1a2b u0 com.huawei.hwdockbar/.DialogBootAnimationGuideActivity}:'
      echo '    mOwnerUid=1000 showForAllUsers=false package=com.huawei.hwdockbar'
      echo '    mAttrs={(0,40) ty=APPLICATION}'
      exit 0
    fi
    if [[ "$CASE" == disconnected && -f "$FIXTURE/app" ]]; then
      echo "adb: error: device 'PRIVATE-SERIAL' not found" >&2
      exit 7
    fi
    if [[ "$CASE" == proximity && -f "$FIXTURE/app" ]]; then
      echo 'mCurrentFocus=Window{1a2b u0 Emui:ProximityWnd}'
      echo 'mFocusedApp=ActivityRecord{2b3c u0 com.ss.android.lark/.main.app.MainActivity}'
    elif [[ "$CASE" == usb && ! -f "$FIXTURE/tap" ]]; then
      echo 'mCurrentFocus=Window{1a2b u0 com.android.settings}'
      echo 'mFocusedApp=ActivityRecord{2b3c u0 com.ss.android.lark/.main.app.MainActivity}'
      echo '  Window #0 Window{1a2b u0 com.android.settings}:'
      echo '    mOwnerUid=1000 showForAllUsers=false package=com.android.settings appop=SYSTEM_ALERT_WINDOW'
      echo '    mAttrs={(0,40) ty=SYSTEM_ALERT}'
    elif [[ "$CASE" == usb || -f "$FIXTURE/app" ]]; then
      echo 'mCurrentFocus=Window{1a2b u0 com.ss.android.lark/.main.app.MainActivity}'
    else
      echo 'mCurrentFocus=Window{1a2b u0 com.huawei.android.launcher/.Launcher}'
    fi
    ;;
  'shell dumpsys power')
    if [[ -f "$FIXTURE/asleep" ]]; then echo 'mWakefulness=Dozing'; else echo 'mWakefulness=Awake'; fi ;;
  'shell am start '*) touch "$FIXTURE/app" ;;
  'shell am force-stop '*)
    if [[ "$CASE" == close_failure ]]; then exit 8; fi
    rm -f -- "$FIXTURE/app" ;;
  'exec-out uiautomator dump /dev/tty')
    if [[ "$CASE" == guide ]]; then
      /bin/cat "$FIXTURE/guide.xml"
      exit 0
    fi
    printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?><hierarchy><node package="com.android.settings" enabled="true" text="USB 连接方式" resource-id="android:id/alertTitle"/><node package="com.android.settings" enabled="true" text="传输文件" class="android.widget.CheckedTextView" resource-id="com.android.settings:id/text1" bounds="[20,40][120,100]"/></hierarchy>' ;;
  'shell input tap 70 70')
    printf 'tap\n' >> "$FIXTURE/tap"
    touch "$FIXTURE/app" ;;
  'shell input tap '*)
    print "$*" >> "$FIXTURE/tap" ;;
  'shell pidof '*) [[ -f "$FIXTURE/app" ]] || exit 1; echo 123 ;;
  'shell input keyevent KEYCODE_SLEEP')
    if [[ "$CASE" == cleanup ]]; then echo 'adb: device offline' >&2; exit 8; fi
    touch "$FIXTURE/asleep"
    ;;
  'exec-out screencap -p')
    if [[ "$CASE" == guide && -f "$FIXTURE/app" && ! -f "$FIXTURE/tap" ]]; then
      touch "$FIXTURE/guide"
      /bin/cat "$FIXTURE/covered.png"
      exit 0
    fi
    if [[ "$CASE" == slow_baseline && ! -f "$FIXTURE/app" ]]; then /bin/sleep 3.2; fi
    if [[ "$CASE" == cleanup ]]; then echo 'image unavailable' >&2; exit 9; fi
    if [[ "$CASE" == disconnected && -f "$FIXTURE/app" && ! -f "$FIXTURE/asleep" ]]; then
      echo 'adb: device not found' >&2; exit 7
    fi
    if [[ "$CASE" == bad_early && -f "$FIXTURE/app" && ! -f "$FIXTURE/opened_evidence" ]]; then
      touch "$FIXTURE/opened_evidence"
    elif [[ "$CASE" == bad_early && -f "$FIXTURE/app" ]]; then
      n=0
      [[ ! -f "$FIXTURE/bad" ]] || n="$(<"$FIXTURE/bad")"
      if (( n < 2 )); then
        print $(( n + 1 )) > "$FIXTURE/bad"
        printf 'invalid PNG'
        exit 0
      fi
    fi
    if [[ "$CASE" == write_failure ]]; then
      for directory in "$FIXTURE"/logs/runs/*/*(/N); do
        [[ -e "$directory/screenshots" ]] || touch "$directory/screenshots"
      done
    fi
    if [[ ( "$CASE" == slow_frames || "$CASE" == bad_late ) && -f "$FIXTURE/app" ]]; then
      n=0
      [[ ! -f "$FIXTURE/frame_count" ]] || n="$(<"$FIXTURE/frame_count")"
      print $(( n + 1 )) > "$FIXTURE/frame_count"
      # The just-opened scene and late validation need more than the old budgets.
      if [[ "$CASE" == slow_frames ]] && (( n == 0 || n == 2 )); then /bin/sleep 2.2; fi
      if [[ "$CASE" == bad_late ]] && (( n >= 2 )); then
        printf 'invalid PNG'
        exit 0
      fi
    fi
    /bin/cat "$FIXTURE/fixture.png"
    ;;
esac
'''
MAIL = r'''#!/bin/zsh
print submitted >> "$FIXTURE/mail_called"
if [[ "$CASE" == ok && -e "$FIXTURE/app" ]]; then exit 81; fi
[[ "$1" == --report && -n "$3" && -n "$4" ]] || exit 83
print -r -- "$3" "$4" > "$FIXTURE/report"
shift 4
(( $# <= 4 )) || exit 84
for shot in "$@"; do [[ -s "$shot" && "$shot" == "$FIXTURE/"* ]] || exit 85; done
"$FIXTURE_PYTHON" -c 'import fcntl, sys; fcntl.flock(open(sys.argv[1], "a"), fcntl.LOCK_EX | fcntl.LOCK_NB)' "$FIXTURE/data/sequence.lock" || exit 82

if [[ "$CASE" == mail ]]; then
  echo 'Not authorized to send Apple events to Mail: example@example.test (-1743)' >&2
  exit 6
fi
if [[ "$CASE" == mail_timeout ]]; then
  echo 'AppleEvent timed out (-1712)' >&2
  exit 7
fi
if [[ "$CASE" == missing_attachments ]]; then
  echo 'Mail 草稿附件未通过核对 (-2701)' >&2
  exit 1
fi
if [[ "$CASE" == wrong_count ]]; then
  echo 'attachments_verified=1'
  exit 0
fi
echo "attachments_verified=$#"
exit 0
'''


class ForegroundTest(unittest.TestCase):
    def setUp(self):
        self.activity = "com.ss.android.lark/.main.app.MainActivity"
        self.engine = FOREGROUND["Recovery"]("adb", "SERIAL", self.activity, Path("unused.png"), observation=0, poll=0)
        focus = FOREGROUND["Focus"]
        self.launcher = focus(token="1", name="com.huawei.android.launcher/.Launcher", owner="com.huawei.android.launcher")
        self.feishu = focus(token="2", name=self.activity, owner="com.ss.android.lark")
        self.engine.call = Mock()
        self.engine.save_evidence = Mock(return_value=True)

    def test_restarts_once_if_launcher_remains_after_launch(self):
        self.engine.read_focus = Mock(side_effect=[self.launcher, self.launcher, self.launcher, self.feishu, self.feishu])
        self.engine.run()
        self.assertEqual([entry.args[2] for entry in self.engine.call.call_args_list], ["start", "force-stop", "start"])

    def test_waits_for_slow_start_without_restarting(self):
        self.engine.observation = 1
        self.engine.read_focus = Mock(side_effect=[self.launcher, FOREGROUND["Focus"](), self.feishu])
        self.engine.run()
        self.engine.call.assert_called_once_with("shell", "am", "start", "-n", self.activity)

    def test_settings_alert_without_exact_usb_dialog_is_not_tapped(self):
        self.engine.read_focus = Mock(return_value=FOREGROUND["Focus"](
            token="3", name="com.android.settings", owner="com.android.settings", kind="SYSTEM_ALERT"))
        self.engine.call.return_value = '<?xml version="1.0"?><hierarchy><node text="允许 USB 调试吗？"/></hierarchy>'
        with self.assertRaises(FOREGROUND["CheckError"]) as error:
            self.engine.run()
        self.assertEqual(error.exception.code, "system_dialog")
        self.engine.call.assert_called_once_with("exec-out", "uiautomator", "dump", "/dev/tty", timeout=5)

    def test_valid_png_after_focus_changes_is_only_kept_as_evidence(self):
        self.engine.read_focus = Mock(side_effect=[self.feishu, self.launcher])
        self.engine.awake = Mock(return_value=True)
        self.engine.capture_png = Mock(return_value=(b"validated PNG", "2026-12-25T09:00:00.000+08:00"))
        self.engine.keep_capture = Mock()
        self.assertFalse(self.engine.verify_capture("shot_early"))
        self.engine.keep_capture.assert_called_once_with(
            "evidence_shot_early", b"validated PNG", "2026-12-25T09:00:00.000+08:00", evidence=True,
        )


@unittest.skipUnless(sys.platform == "darwin", "Zsh and Mail fixtures require macOS")
class DiagnosticTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="Feishu Alarm ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for folder in ("scripts", "tools/platform-tools", "bin", "data"):
            (self.root / folder).mkdir(parents=True)
        self.script = self.root / "scripts" / SCRIPT.name
        shutil.copy2(SCRIPT, self.script)
        shutil.copy2(SCRIPT.with_name("feishu-foreground.py"), self.script.with_name("feishu-foreground.py"))
        shutil.copy2(SCRIPT.with_name("feishu_foreground.py"), self.script.with_name("feishu_foreground.py"))
        shutil.copy2(SCRIPT.with_name("feishu_capture.py"), self.script.with_name("feishu_capture.py"))
        shutil.copy2(SCRIPT.with_name("feishu_vision.py"), self.script.with_name("feishu_vision.py"))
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
        self.ocr = self.enterContext(patch("alarm_app.report.recognize", return_value=[]))
        self.enterContext(patch.object(scheduler, "LOG_FILE", self.root / "logs/alarm-scheduler.log"))
        self.enterContext(patch.dict(os.environ, {"FIXTURE": str(self.root), "CASE": "ok", "FEISHU_ALARM_DRY_RUN": "0",
                                                 "FIXTURE_PYTHON": sys.executable,
                                                 "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}))

    def run_case(self, case, screenshots=False, email=False, recipient="example@example.test", wait=None):
        with patch.dict(os.environ, {"CASE": case}):
            result = sequence.run_sequence(wait or (12 if screenshots or email else 1), "测试闹钟", settings={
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

    def test_baseline_can_exceed_three_seconds(self):
        summary, _ = self.run_case("slow_baseline")
        baseline = summary["steps"]["evidence_baseline"]
        self.assertEqual(baseline["status"], "ok")
        self.assertGreater(baseline["duration_ms"], 3000)
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")

    def test_guide_recovers_before_both_verified_frames_and_report(self):
        from PIL import Image
        from scripts.feishu_vision import Label
        Image.new("RGB", (400, 800), "gray").save(self.root / "covered.png")
        (self.root / "guide.xml").write_text(
            '<hierarchy>' + ''.join(
                f'<node package="com.huawei.hwdockbar" enabled="true" text="{name}" bounds="{bounds}"/>'
                for name, bounds in [("一步小窗", "[100,480][300,520]"),
                                     ("稍后提示", "[40,700][160,740]"),
                                     ("下一步", "[240,700][360,740]")]) + '</hierarchy>')
        self.ocr.side_effect = lambda _: [
            Label("消息", .3, .20), Label("假勤", .25, .3), Label("消息", .1, .98),
            Label("上班极速打卡成功", .4, .33), Label(datetime.now().strftime("%H:%M"), .91, .30)]
        s, _ = self.run_case("guide", email=True)
        self.assertEqual((self.root / "tap").read_text(), "shell input tap 100 720\n")
        self.assertEqual(s["report_level"], "recovered")
        self.assertEqual(s["report_attachments"], ["shot_early", "shot_late", "evidence_before_guide"])
        self.assertEqual(s["captures"]["verified"], 2)
        self.ocr.assert_called_once_with((self.root / "fixture.png").read_bytes())
        self.assertIn("上班极速打卡成功", (self.root / "report").read_text())
        self.assertIn("小窗引导已关闭", (self.root / "report").read_text())
        self.assertEqual(s["steps"]["screen"]["status"], "ok")

    def test_scheduled_run_shares_id_with_dispatch_and_does_not_repeat(self):
        class Clock(datetime):
            @classmethod
            def now(cls):
                return cls(2026, 12, 23, 8, 58, 5)

        alarm = dict(store.default_alarm(), hour=8, minute=58, once_at="2026-12-23T08:58")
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
        self.assertEqual(summary["steps"]["evidence_failure"]["status"], "failed")
        self.assertTrue((self.root / summary["steps"]["evidence_baseline"]["artifact"]["path"]).is_file())

    def test_proximity_records_focus_and_activity(self):
        summary, _ = self.run_case("proximity", email=True)
        error = summary["first_failure"]
        self.assertEqual(error["code"], "proximity")
        self.assertIn("焦点=Emui:ProximityWnd", error["observed"])
        self.assertIn("当前 Activity=com.ss.android.lark/.main.app.MainActivity", error["observed"])
        self.assertTrue((self.root / summary["steps"]["evidence_failure"]["artifact"]["path"]).is_file())
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")

    def test_usb_dialog_selects_transfer_once_and_resumes_same_run(self):
        summary, events = self.run_case("usb", email=True)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual((self.root / "tap").read_text(), "tap\n")
        self.assertEqual([e["code"] for e in events if e["status"] == "progress"], ["usb_transfer", "usb_ready"])
        self.assertIn("短暂断连后已恢复", next(e["observed"] for e in events if e["code"] == "usb_ready"))
        self.assertEqual(sum(e["status"] == "submitted" for e in events), 1)
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        for step in ("evidence_baseline", "evidence_before_usb", "evidence_after_recovery"):
            self.assertTrue((self.root / summary["steps"][step]["artifact"]["path"]).is_file())
        self.assertGreater(summary["steps"]["open"]["duration_ms"], 0)

    def test_screenshot_write_failure_reports_with_evidence_but_finishes_phone_actions(self):
        summary, _ = self.run_case("write_failure", email=True)
        self.assertEqual(summary["first_failure"]["code"], "shot_write")
        self.assertEqual(summary["steps"]["shot_late"]["status"], "failed")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertTrue(summary["steps"]["evidence_baseline"]["artifact"]["path"].startswith("screen_shot/"))
        self.assertIn("现场图", (self.root / "report").read_text())

    def test_mail_submit_failure_preserves_system_error(self):
        summary, _ = self.run_case("mail", email=True)
        error = summary["first_failure"]
        self.assertEqual((error["step"], error["code"], error["exit_code"]), ("mail", "mail_permission", 6))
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
        summary, events = self.run_case("ok", email=True)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")
        self.assertIn("收件未确认", summary["steps"]["mail"]["observed"])
        self.assertIn("已核对 Mail 草稿附件 2 张", summary["steps"]["mail"]["observed"])
        self.assertEqual(summary["report_attachments"], ["shot_early", "shot_late"])
        self.assertIn("两次独立截图的画面相同", (self.root / "report").read_text())
        self.assertEqual((self.root / "mail_called").read_text(), "submitted\n")
        release = next(i for i, e in enumerate(events) if e["step"] == "release")
        mail = next(i for i, e in enumerate(events) if e["step"] == "mail")
        self.assertLess(release, mail)

    def test_mail_missing_attachments_does_not_claim_success_or_resend(self):
        summary, _ = self.run_case("missing_attachments", email=True)
        self.assertEqual(summary["status"], "verification_failed")
        self.assertEqual(summary["steps"]["mail"]["code"], "mail_attachments")
        self.assertEqual(summary["captures"]["verified"], 2)
        self.assertEqual(summary["phone_status"], "ok")
        self.assertEqual((self.root / "mail_called").read_text(), "submitted\n")

    def test_mail_wrong_count_remains_unconfirmed(self):
        summary, _ = self.run_case("wrong_count", email=True)
        self.assertEqual(summary["status"], "verification_failed")
        self.assertEqual(summary["steps"]["mail"]["code"], "mail_unconfirmed")
        self.assertEqual(summary["outcomes"]["mail"], "unknown")
        self.assertEqual((self.root / "mail_called").read_text(), "submitted\n")

    def test_mail_timeout_does_not_resend(self):
        summary, _ = self.run_case("mail_timeout", email=True)
        self.assertEqual(summary["steps"]["mail"]["code"], "mail_unconfirmed")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertEqual((self.root / "mail_called").read_text(), "submitted\n")

    def test_first_invalid_png_does_not_skip_second_shot(self):
        summary, events = self.run_case("bad_early", email=True)
        steps = summary["steps"]
        self.assertEqual(steps["shot_early"]["code"], "shot_invalid")
        self.assertEqual(steps["shot_late"]["status"], "ok")
        self.assertEqual(steps["screen"]["status"], "ok")
        self.assertEqual(steps["mail"]["status"], "submitted")
        self.assertEqual(sum(e["step"] == "shot_early" and e["status"] == "progress" for e in events), 1)
        self.assertNotIn("evidence_before_close", steps)

    def test_evidence_is_saved_even_with_both_options_off(self):
        summary, _ = self.run_case("ok")
        self.assertTrue((self.root / summary["last_evidence"]["path"]).is_file())
        self.assertTrue((self.root / summary["steps"]["evidence_opened"]["artifact"]["path"]).is_file())
        self.assertEqual(summary["steps"]["shot_early"]["status"], "skipped")

    def test_late_shot_failure_does_not_add_a_capture_before_close(self):
        summary, events = self.run_case("bad_late", email=True)
        steps = summary["steps"]
        self.assertEqual(steps["shot_early"]["status"], "ok")
        self.assertEqual(steps["shot_late"]["code"], "shot_invalid")
        wait_finished = next(i for i, e in enumerate(events) if e["step"] == "wait" and e["status"] == "ok")
        self.assertEqual(events[wait_finished + 1]["step"], "close")
        self.assertEqual(steps["screen"]["status"], "ok")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")

    def test_absent_device_does_not_claim_a_screenshot(self):
        summary, _ = self.run_case("no_device")
        self.assertEqual(summary["steps"]["evidence_baseline"]["code"], "shot_no_device")
        self.assertNotIn("last_evidence", summary)

    def test_short_stay_does_not_fabricate_a_pair(self):
        summary, _ = self.run_case("ok", email=True, wait=1)
        self.assertIn("last_evidence", summary)
        self.assertEqual(summary["steps"]["shot_early"]["code"], "shot_window")
        self.assertEqual(summary["steps"]["shot_late"]["status"], "skipped")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")

    def test_short_window_sends_one_verification_image(self):
        summary, _ = self.run_case("ok", email=True, wait=8)
        self.assertEqual(summary["steps"]["shot_early"]["status"], "ok")
        self.assertEqual(summary["steps"]["shot_late"]["code"], "shot_window")
        self.assertEqual(summary["first_failure"]["step"], "shot_late")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")

    def test_real_clock_separates_validation_frames(self):
        (self.root / "bin/sleep").unlink()
        summary, events = self.run_case("slow_frames", email=True, wait=30)
        steps = summary["steps"]
        opened = datetime.fromisoformat(steps["open"]["at"])
        for step, target in (("shot_early", 4), ("shot_late", 25), ("close", 30)):
            started = next(e for e in events if e["step"] == step and e["status"] == "started")
            seconds = (datetime.fromisoformat(started["at"]) - opened).total_seconds()
            self.assertGreaterEqual(seconds, target - 0.1, step)
            self.assertLess(seconds, target + 0.8, step)
        self.assertEqual(steps["evidence_opened"]["status"], "ok")
        self.assertGreater(steps["evidence_opened"]["duration_ms"], 2000)
        self.assertEqual(steps["shot_late"]["status"], "ok")
        self.assertGreater(steps["shot_late"]["duration_ms"], 2000)
        self.assertEqual(steps["mail"]["status"], "submitted")

    def test_close_failure_still_attempts_sleep(self):
        summary, _ = self.run_case("close_failure", email=True)
        self.assertEqual(summary["steps"]["close"]["status"], "failed")
        self.assertEqual(summary["steps"]["screen"]["status"], "ok")
        self.assertEqual(summary["steps"]["mail"]["status"], "submitted")

    def test_diagnostic_path_failure_is_reported_without_aborting_phone_actions(self):
        (self.root / "logs").touch()
        result = sequence.run_sequence(1, "测试闹钟", settings={
            "debug_screenshots": False, "email_enabled": False, "email_to": "example@example.test",
        })
        self.assertTrue(result.ok)
        self.assertTrue(result.logging_error)
        self.assertTrue((self.root / "asleep").exists())

    def test_attached_images_only_come_from_this_run(self):
        from alarm_app import report
        from hashlib import sha256
        from scripts.feishu_capture import SNAPSHOTS
        from PIL import Image
        with run_log.RunLog("审核", "manual") as j:
            j.summary.update(email_enabled=True)
            j.event("open", "ok")
            directory = j.directory / "screenshots"
            directory.mkdir()
            for i, key in enumerate((*report.VERIFY, *report.CONTEXT[:4])):
                path = directory / SNAPSHOTS[key].name
                Image.new("RGB", (30, 30), (10, i, 50)).save(path)
                j.event(key, "ok", artifact={"path": path.relative_to(self.root).as_posix(),
                                            "captured_at": run_log.now_text(),
                                            "sha256": sha256(path.read_bytes()).hexdigest()})
            report.classify(j.summary, "ok")
            self.assertEqual(j.summary["report_attachments"], list(report.VERIFY))
            report.classify(j.summary, "failed")
            self.assertEqual(len(j.summary["report_attachments"]), 4)
            j.summary["steps"]["shot_early"]["artifact"]["path"] = "logs/runs/other/verification-early.png"
            (directory / SNAPSHOTS["shot_late"].name).write_bytes(b"broken")
            report.classify(j.summary, "ok")
            self.assertEqual(j.summary["captures"]["verified"], 0)
            self.assertFalse(set(report.VERIFY) & set(j.summary["report_attachments"]))

    def test_no_phone_text_report(self):
        s, _ = self.run_case("no_device", email=True)
        self.assertEqual(s["report_level"], "failed")
        self.assertEqual(s["report_attachments"], [])
        self.assertEqual(s["outcomes"]["mail"], "submitted")
        self.assertIn("未检测到手机", (self.root / "report").read_text())

    def test_multiple_and_unauthorized(self):
        for case in ("unauthorized", "multiple_devices"):
            s, _ = self.run_case(case, email=True)
            self.assertEqual(s["first_failure"]["code"], case)
            self.assertFalse((self.root / "app").exists())
            self.assertEqual(s["report_attachments"], [])

    def test_missed_once_notice_without_device_or_replay(self):
        alarm = dict(store.default_alarm(), hour=8, minute=58, once_at="2026-12-23T08:58")
        store.save_alarms([alarm])
        store.save_settings(dict(email_enabled=True, email_to="alarm@example.test"))
        with patch.object(scheduler, "datetime", wraps=datetime) as clock, patch.object(scheduler, "run_sequence") as run:
            clock.now.return_value = datetime(2026, 12, 24, 8, 58)
            scheduler.tick()
            scheduler.tick()
            run.assert_not_called()
        self.assertFalse(store.load_alarms()[0]["enabled"])
        self.assertEqual((self.root / "mail_called").read_text().count("submitted"), 1)
        self.assertIn("没有补跑", (self.root / "report").read_text())

    def test_recheck_cancel_delete_and_reschedule(self):
        alarm = dict(store.default_alarm(), hour=8, minute=58, days=[1, 2, 3, 4, 5])
        slot = datetime(2026, 12, 25, 8, 58)
        store.save_alarms([alarm])
        self.assertTrue(scheduler.is_current(alarm, slot))
        for changed in ([], [dict(alarm, enabled=False)], [dict(alarm, hour=10)],
                        [dict(alarm, days=[6, 7])]):
            store.save_alarms(changed)
            self.assertFalse(scheduler.is_current(alarm, slot))

    def test_screen_failure_still_reports(self):
        s, _ = self.run_case("cleanup", email=True)
        self.assertEqual(s["steps"]["screen"]["status"], "failed")
        self.assertEqual(s["outcomes"]["phone"], "failed")
        self.assertEqual(s["outcomes"]["mail"], "submitted")
        self.assertEqual(s["report_level"], "partial")

    def test_cancelled_after_lock_does_not_start_or_send(self):
        with patch.object(sequence.subprocess, "Popen") as launched:
            result = sequence.run_sequence(30, "取消", before_start=lambda: False)
        self.assertIsNone(result)
        launched.assert_not_called()

    def test_failed_once_is_consumed(self):
        store.save_alarms([dict(store.default_alarm(), hour=8, minute=58, once_at="2026-12-23T08:58")])
        with patch.object(scheduler, "datetime", wraps=datetime) as clock, patch.dict(os.environ, CASE="no_device"):
            clock.now.return_value = datetime(2026, 12, 23, 8, 58, 3)
            scheduler.tick()
            clock.now.return_value = datetime(2026, 12, 24, 8, 58, 3)
            scheduler.tick()
        self.assertFalse(store.load_alarms()[0]["enabled"])
        self.assertEqual(len(list(self.root.glob("logs/runs/*/*/summary.json"))), 1)

    def test_healthy_service_does_not_restart(self):
        from alarm_app import install_background as bg
        with patch.object(bg.subprocess, "run", return_value=Mock(returncode=0, stdout=f"state = running {bg.SCHEDULER}")) as run:
            bg.install_and_start()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1], "print")

    def test_timeout_releases_after_cleanup(self):
        (self.root / "bin/sleep").unlink()
        read = sequence.read_process
        with patch.object(sequence, "read_process", lambda p, j, timeout: read(p, j, 4)):
            s, _ = self.run_case("ok", email=True, wait=30)
        self.assertEqual(s["first_failure"]["code"], "timeout")
        self.assertTrue((self.root / "asleep").exists())
        self.assertFalse((self.root / "app").exists())
        self.assertEqual(s["outcomes"]["mail"], "submitted")

    def test_terminal_event_recovered_as_completed(self):
        with run_log.RunLog("测试闹钟", "manual") as journal:
            journal.event("screen", "ok", observed="Dozing")
            journal._append({"at": run_log.now_text(), "step": "finished", "status": "ok", "exit_code": 0})
        run_log.recover_interrupted()
        self.assertEqual(run_log.read_summary(journal.run_id)["status"], "ok")
