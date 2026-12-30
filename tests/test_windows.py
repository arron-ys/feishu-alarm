"""Cross-platform tests for the Windows path. Never invoke a real phone or SMTP service."""
from datetime import datetime
import json
import os
from pathlib import Path
import smtplib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from alarm_app import background, devices, run_log, runtime, scheduler, sequence, smtp_report, store
from alarm_app.selftest import Simulator
from alarm_app.windows_ocr import normalized
from scripts.feishu_foreground import CheckError, Recovery


class Isolated(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="飞书 测试 "))).resolve()
        data = self.root / "data"
        data.mkdir()
        self.enterContext(patch.multiple(store, ROOT=self.root, DATA_DIR=data, ALARMS_FILE=data / "alarms.json",
                                         SETTINGS_FILE=data / "settings.json", STATE_FILE=data / "scheduler-state.json"))
        self.enterContext(patch.multiple(scheduler, LOG_FILE=self.root / "scheduler.log", DATA_DIR=data,
                                         PID_FILE=data / "scheduler.pid"))
        self.enterContext(patch.dict(os.environ, FEISHU_ALARM_DRY_RUN="0"))


class FilesTest(Isolated):
    def test_path_independent_of_install_and_cwd(self):
        with patch.object(runtime, "WINDOWS", True), patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            self.assertEqual(runtime.user_root(), self.root / "FeishuAlarm")

    def test_replace_failure_preserves_settings_and_removes_temp(self):
        store.save_settings({"debug_screenshots": False})
        original = store.SETTINGS_FILE.read_bytes()
        with patch.object(runtime.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            store.save_settings({})
        self.assertEqual(store.SETTINGS_FILE.read_bytes(), original)
        self.assertEqual(list(store.DATA_DIR.glob(".pending-*")), [])

    def test_process_contention_timeout_and_abnormal_release(self):
        lock = self.root / "sequence.lock"
        script = """from alarm_app.runtime import acquire
import sys, time
with open(sys.argv[1], 'a+b') as handle:
    acquire(handle)
    print('locked',flush=True)
    time.sleep(20)
"""
        with subprocess.Popen([sys.executable, "-B", "-c", script, str(lock)], stdout=subprocess.PIPE,
                              cwd=runtime.RESOURCES) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), b"locked")
                self.assertTrue(runtime.in_use(lock))
                with lock.open("a+b") as handle, self.assertRaises(BlockingIOError):
                    runtime.acquire(handle, timeout=.1)
            finally:
                child.kill()
                child.wait(5)
        self.assertFalse(runtime.in_use(lock))

    def test_second_scheduler_exits_and_stale_pid_does_not_count(self):
        scheduler.PID_FILE.write_text("1111")
        with (store.DATA_DIR / "scheduler.lock").open("a+b") as handle, patch.object(scheduler, "serve") as serve:
            runtime.acquire(handle)
            self.assertEqual(scheduler.main(), 0)
            serve.assert_not_called()
        with patch.object(scheduler, "serve", return_value=0) as serve:
            scheduler.main()
            serve.assert_called_once()

    def test_pause_survives_reopen(self):
        (store.DATA_DIR / "paused").touch()
        with patch.object(background, "LoginTask") as task:
            self.assertEqual(background.control(), "已暂停")
            task.assert_not_called()

    def test_unresponsive_does_not_start_second_process(self):
        with (store.DATA_DIR / "scheduler.lock").open("a+b") as handle:
            runtime.acquire(handle)
            background.pulse("busy")
            self.assertEqual(background.health(), "执行中")
            with patch.object(time, "time", return_value=time.time()+400):
                self.assertEqual(background.health(), "响应超时")
                with patch.object(background, "LoginTask") as login, patch.object(background, "matches", return_value=True), \
                        patch.object(background, "command", return_value=("exe","args")):
                    self.assertEqual(background.control(), "响应超时")
                    login.return_value.current.return_value.Run.assert_not_called()

    def test_login_task_registration_settings(self):
        instance = object.__new__(background.LoginTask)
        instance.sid, instance.name, instance.service, instance.folder = "SID", "task", Mock(), Mock()
        instance.user = r"PC\User"
        instance.register("C:/应用 程序/Alarm.exe", "--scheduler")
        spec = instance.service.NewTask.return_value
        self.assertEqual(spec.Principal.LogonType, 3)
        instance.folder.RegisterTaskDefinition.assert_called_once_with("task",spec,6,instance.user,None,3)
        self.assertEqual(spec.Settings.MultipleInstances, 2)
        self.assertFalse(spec.Settings.DisallowStartIfOnBatteries)
        self.assertFalse(spec.Settings.StopIfGoingOnBatteries)
        self.assertEqual(spec.Settings.ExecutionTimeLimit, "PT0S")
        self.assertEqual(spec.Actions.Create.return_value.Arguments, "--scheduler")

    def test_moved_requires_explicit_repair(self):
        with patch.object(background, "LoginTask") as login, patch.object(background, "matches", return_value=False), \
                patch.object(background, "command", return_value=("new.exe","args")):
            self.assertEqual(background.control(), "后台路径已变化")
            login.return_value.register.assert_not_called()


class ConnectionTest(Isolated):
    def test_classify_usb(self):
        for row, code in (("", "disconnected"), ("foo unauthorized", "unauthorized"), ("foo offline", "offline"),
                          ("a device\nb device","multiple_devices"), ("abc:5555 device","wireless"),
                          ("emulator-5554 device","wireless")):
            with self.subTest(row=row), self.assertRaises(CheckError) as caught:
                devices.parse_devices("List of devices attached\n"+row)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(devices.parse_devices("List of devices attached\nfoo device usb:1 model:P50E"),
                         ("foo","P50E",True))

    def test_windows_usb_identity_must_match(self):
        listing = "List of devices attached\nA device transport_id:3"
        with patch.object(devices, "locate", return_value="adb"), patch.object(devices, "query", side_effect=[listing, "B"]):
            with self.assertRaises(CheckError):
                devices.select()
        with patch.object(devices, "locate", return_value="adb"), patch.object(devices, "query", side_effect=[listing, "A"]):
            self.assertEqual(devices.select()[1], "A")

    def test_missing_dll(self):
        with patch.object(devices, "WINDOWS", True):
            (self.root / "adb.exe").touch()
            with self.assertRaises(CheckError):
                devices.component(self.root)

    def test_read_only_diagnostic_and_lock(self):
        with patch.object(devices, "select", return_value=("adb", "test", "phone")), \
                patch.object(devices, "query", return_value="package:example") as query:
            self.assertIn("已安装飞书", devices.diagnose())
            query.assert_called_once_with("adb", "-s", "test", "shell", "pm", "path", devices.PACKAGE)
            with (store.DATA_DIR / "sequence.lock").open("a+b") as lock:
                runtime.acquire(lock)
                self.assertIn("正在执行", devices.diagnose())
                self.assertEqual(query.call_count, 1)


class PhoneTest(Isolated):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sequence, "WINDOWS", True))
        self.enterContext(patch("alarm_app.report.recognize", return_value=[]))
        self.select = self.enterContext(patch.object(devices, "select", return_value=("adb", "TEST-PRIVATE", "model")))
        self.sim = Simulator()
        self.calls, self.now = [], 0
        self.enterContext(patch.object(time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(time, "sleep", side_effect=self.advance))
        self.enterContext(patch.object(Recovery, "call", side_effect=self.call))
        self.fault = ""

    def advance(self, delay):
        self.now += delay

    def call(self, *args, **kwargs):
        request = " ".join(args)
        self.calls.append((request,self.now))
        if request == "exec-out screencap -p":
            if self.fault == "baseline" and not self.sim.opened:
                self.advance(5)
                raise CheckError("adb_timeout", "超时")
            if self.fault == "early" and self.sim.opened and self.sim.captures == 2 and self.now < 20:
                return b"not png"
        if request.startswith("shell am force-stop") and self.fault == "close":
            raise CheckError("adb_command", "未确认关闭")
        if request == "shell dumpsys window" and self.fault == "disconnect" and self.sim.opened:
            raise CheckError("disconnected", "手机断开")
        if request == "shell dumpsys window policy" and self.fault == "secure":
            return "showing=true\nsecure=true"
        return self.sim.call(*args, **kwargs)

    def execute(self, fault="", verify=True, email=False):
        self.fault = fault
        result = sequence.run_sequence(30, "测试", settings={"debug_screenshots":verify, "email_enabled":email,
                                                           "email_to":"user@example.test"})
        summary = run_log.read_summary(result.run_id)
        self.assertNotIn("TEST-PRIVATE", json.dumps(summary))
        self.select.assert_called_once()
        return summary

    def test_timing_and_independent_images(self):
        out = self.execute()
        self.assertEqual(out["status"],"ok")
        self.assertEqual(out["captures"]["verified"], 2)
        self.assertEqual(out["report_attachments"], ["shot_early", "shot_late"])
        frames = [t for cmd,t in self.calls if cmd.startswith("exec-out")]
        self.assertEqual([t-frames[1] for t in frames[2:]], [4,25])
        self.assertEqual(next(t for cmd,t in self.calls if "force-stop" in cmd) - frames[1],30)
        self.assertTrue(self.sim.asleep)

    def test_capture_timeout_does_not_block_open(self):
        out = self.execute("baseline")
        self.assertEqual(out["steps"]["evidence_baseline"]["code"], "adb_timeout")
        self.assertEqual(out["captures"]["verified"], 2)

    def test_bad_early_still_tries_late(self):
        out = self.execute("early")
        self.assertEqual(out["steps"]["shot_early"]["code"], "shot_invalid")
        self.assertEqual(out["steps"]["shot_late"]["status"], "ok")
        self.assertEqual(out["captures"]["verified"], 1)

    def test_disconnect_no_retarget(self):
        out = self.execute("disconnect")
        self.assertEqual(out["steps"]["open"]["code"], "disconnected")
        self.assertEqual(self.sim.starts,1)
        self.assertTrue(self.sim.asleep)

    def test_secure_lockscreen_is_not_dismissed(self):
        out = self.execute("secure")
        self.assertEqual(out["first_failure"]["code"],"keyguard")
        self.assertEqual(self.sim.starts,0)
        self.assertFalse(any("dismiss" in cmd or "swipe" in cmd for cmd,_ in self.calls))

    def test_cleanup_independent(self):
        out = self.execute("close")
        self.assertEqual(out["steps"]["close"]["status"],"failed")
        self.assertTrue(self.sim.asleep)

    def test_evidence_always(self):
        out = self.execute(verify=False)
        self.assertEqual(out["captures"]["status"], "disabled")
        self.assertEqual(self.sim.captures,2)

    def test_mail_only_after_unlock(self):
        def send(*args, **kwargs):
            self.assertFalse(runtime.in_use(store.DATA_DIR / "sequence.lock"))
            self.assertEqual(len(list(args[0].iter_attachments())), 2)
            return {}
        with patch.object(smtp_report, "credentials", return_value=({"sender":"app@example.test"}, "example")), \
                patch.object(smtp_report, "connect") as connection:
            connection.return_value.send_message.side_effect = send
            out = self.execute(email=True)
            connection.return_value.send_message.assert_called_once()
        self.assertEqual(out["outcomes"]["mail"], "submitted")

    def test_unconfirmed_submission_no_repeat(self):
        with patch.object(smtp_report, "credentials", return_value=({"sender":"app@example.test"}, "example")), \
                patch.object(smtp_report, "connect") as connection:
            connection.return_value.send_message.side_effect = smtplib.SMTPServerDisconnected()
            out = self.execute(email=True)
            connection.return_value.send_message.assert_called_once()
        self.assertEqual(out["outcomes"]["mail"], "unknown")
        self.assertEqual(self.sim.starts, 1)

    def test_scheduled_once_and_no_replay(self):
        now = datetime.now().replace(second=0, microsecond=0)
        store.save_alarms([dict(store.default_alarm(), hour=now.hour, minute=now.minute,
                                once_at=now.isoformat(timespec="minutes"))])
        with patch.object(scheduler, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            scheduler.tick()
            scheduler.tick()
        self.assertEqual(self.sim.starts, 1)
        self.assertFalse(store.load_alarms()[0]["enabled"])
        self.assertEqual(run_log.latest_summary()["status"],"ok")


class ReportTest(Isolated):
    def test_normalized_ocr_bounds_and_confidence(self):
        points = [[0,20],[100,20],[100,60],[0,60]]
        labels = normalized([(points,"假勤",.98),(points,"噪声",.5)],100,200)
        self.assertEqual([(x.text,x.x,x.y) for x in labels],[("假勤",.5,.2)])

    def test_tls_before_login_and_fail_closed(self):
        with patch.object(smtplib, "SMTP") as smtp:
            smtp.return_value.starttls.side_effect = smtplib.SMTPNotSupportedError()
            with self.assertRaises(smtplib.SMTPNotSupportedError):
                smtp_report.connect(dict(mode="STARTTLS",host="smtp.example.test",port=587,sender="x@example.test"),"test")
            smtp.return_value.login.assert_not_called()

    def test_system_credential_only(self):
        cred = Mock()
        config = dict(mode="SSL/TLS",host="smtp.example.test",port=465,sender="x@example.test")
        with patch.dict(sys.modules,win32cred=cred):
            smtp_report.save(config,"SYNTHETIC_SECRET")
            self.assertNotIn("SYNTHETIC_SECRET",json.dumps(smtp_report.account()))
            cred.CredWrite.assert_called_once()
            saved = cred.CredWrite.call_args.args[0]
            self.assertIsInstance(saved["CredentialBlob"], str)
            for blob in ("SYNTHETIC_SECRET", "SYNTHETIC_SECRET".encode("utf-16le")):
                cred.CredRead.return_value = {**saved, "CredentialBlob": blob}
                self.assertEqual(smtp_report.credentials()[1], "SYNTHETIC_SECRET")
            self.assertNotEqual(smtp_report.identifier(config),smtp_report.identifier(dict(config,host="other.test")))

    def test_text_only_and_missing_credential(self):
        journal = Mock(summary={"report_attachments":[]})
        with patch.object(smtp_report, "credentials", side_effect=OSError):
            self.assertFalse(smtp_report.submit(journal,"user@example.test","测试","正文",[]))
        with patch.object(smtp_report, "credentials", return_value=({"sender":"app@example.test"},"example")), \
                patch.object(smtp_report, "connect") as client:
            client.return_value.send_message.return_value = {}
            self.assertTrue(smtp_report.submit(journal,"user@example.test","测试","正文",[]))
            self.assertFalse(list(client.return_value.send_message.call_args.args[0].iter_attachments()))
