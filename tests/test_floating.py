"""Real scheduling and logging with an isolated clock, filesystem and dry-run phone."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from alarm_app import report, run_log, scheduler, store


class FloatingTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(store, ROOT=directory, DATA_DIR=directory,
                                       ALARMS_FILE=directory / "alarms.json",
                                       SETTINGS_FILE=directory / "settings.json",
                                       STATE_FILE=directory / "state.json"))
        self.enterContext(patch.object(scheduler, "LOG_FILE", directory / "scheduler.log"))
        self.enterContext(patch.dict(os.environ, FEISHU_ALARM_DRY_RUN="1"))
        self.base = datetime(2026, 12, 25, 18, 42)
        self.alarm = dict(store.default_alarm(), hour=18, minute=42, days=[5])
        store.save_alarms([self.alarm])

    def tick(self, now):
        with patch.object(scheduler, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            return scheduler.tick()

    def summary(self, base):
        return run_log.read_summary(run_log.scheduled_id(self.alarm["id"], base))

    def test_old_settings_and_all_ranges(self):
        store.SETTINGS_FILE.write_text('{"email_to":"alarm@example.com","email_enabled":true}')
        settings = store.load_settings()
        self.assertTrue(settings["float_enabled"])
        self.assertEqual(settings["float_minutes"], 5)
        now = self.base - timedelta(hours=2)
        for minutes in (5, 10, 15, 20, 30):
            self.alarm["float_minutes"] = minutes
            store.save_alarms([self.alarm])
            with patch.object(store, "_draw_offset", side_effect=lambda lo, hi: hi) as draw:
                plan = store.next_occurrence([self.alarm], now)
                self.assertEqual(plan.planned, self.base + timedelta(minutes=minutes))
                self.assertEqual(draw.call_args.args, (-minutes * 60, minutes * 60))
        self.assertEqual(store.load_settings()["email_to"], "alarm@example.com")

    def test_every_eligible_second_once_for_all_ranges_and_short_windows(self):
        for minutes in store.FLOAT_MINUTES:
            limit = minutes * 60
            for lower in (-limit, -1, 0, 1, 59, 60, 61, limit):
                with patch.object(store.random, "randint", side_effect=lambda lo, hi: lo) as draw:
                    store._draw_offset(lower, limit)
                    start, end = draw.call_args.args
                with patch.object(store.random, "randint", side_effect=range(start, end + 1)):
                    actual = [store._draw_offset(lower, limit) for _ in range(start, end + 1)]
                expected = [s for s in range(lower, limit + 1) if s < 0 or s >= 60]
                self.assertEqual(actual, expected)

    def test_legacy_migration_preserves_cache_and_explicit_zero(self):
        legacy = dict(self.alarm, id="legacy")
        del legacy["float_minutes"]
        store.save_settings(dict(float_minutes=10))
        store.ALARMS_FILE.write_text(json.dumps([legacy, dict(self.alarm, id="fixed", float_minutes=0)]))
        before = store.ALARMS_FILE.read_bytes()
        alarms = store.load_alarms()
        self.assertEqual([a["float_minutes"] for a in alarms], [10, 0])
        self.assertEqual(store.ALARMS_FILE.read_bytes(), before)
        now = self.base - timedelta(hours=1)
        with patch.object(store, "_draw_offset", return_value=501):
            expected = store.occurrences(alarms, now)
        path = store.DATA_DIR / "alarm-plans.json"
        plans = path.read_bytes()
        store.save_alarms(alarms)
        store.save_settings(dict(float_enabled=False))
        with patch.object(store, "_draw_offset", side_effect=AssertionError("redraw")):
            self.assertEqual(store.occurrences(store.load_alarms(), now), expected)
        self.assertEqual(path.read_bytes(), plans)
        store.ALARMS_FILE.write_text(json.dumps([legacy]))
        self.assertEqual(store.load_alarms()[0]["float_minutes"], 0)
        self.assertEqual(store.default_alarm()["float_minutes"], 5)

    def test_independent_edits_keep_sibling_and_rename_plans(self):
        now = self.base - timedelta(hours=12)
        store.save_alarms([dict(self.alarm, id="am", hour=8, float_minutes=10),
                           dict(self.alarm, id="pm", float_minutes=10)])
        def plans():
            return {(p.alarm["id"], p.original): (p.planned, p.minutes)
                    for p in store.occurrences(store.load_alarms(), now)}
        with patch.object(store, "_draw_offset", side_effect=lambda lo, hi: hi):
            old = plans()
            alarms = store.load_alarms()
            alarms[0].update(float_minutes=5)
            alarms[1].update(label="重命名")
            store.save_alarms(alarms)
            updated = plans()
        self.assertEqual(old.keys(), updated.keys())
        for key, value in updated.items():
            if key[0] == "pm":
                self.assertEqual(value, old[key])
            else:
                self.assertEqual(value, (key[1] + timedelta(minutes=5), 5))
        with patch.object(store, "_draw_offset", side_effect=AssertionError("redraw")):
            self.assertEqual(plans(), updated)
        self.tick(self.base + timedelta(minutes=10))
        self.assertEqual(run_log.read_summary(run_log.scheduled_id("pm", self.base))["float_minutes"], 10)

    def test_rechecks_changed_range_before_launch_and_missed_notice(self):
        now = self.base - timedelta(minutes=20)
        with patch.object(store, "_draw_offset", return_value=-60):
            due = self.tick(now)
        stale = store.next_occurrence(store.load_alarms(), now)
        self.assertEqual(stale.planned, due)
        store.save_alarms([dict(self.alarm, float_minutes=15)])
        self.assertFalse(scheduler.can_start(stale))
        with patch.object(scheduler, "run_sequence") as run:
            self.tick(due + timedelta(seconds=1))
            self.tick(self.base)
            run.assert_not_called()
        self.assertFalse(self.summary(self.base))

    def test_turning_off_delayed_plan_does_not_backdate(self):
        with patch.object(store, "_draw_offset", return_value=100):
            self.tick(self.base - timedelta(minutes=20))
        store.save_alarms([dict(self.alarm, float_minutes=0)])
        with patch.object(scheduler, "run_sequence") as run:
            self.assertEqual(self.tick(self.base + timedelta(seconds=3)), self.base + timedelta(days=7))
            self.tick(self.base + timedelta(seconds=100))
            run.assert_not_called()
        self.assertFalse(self.summary(self.base))

    def test_migrate_only_invalid_pending_draws(self):
        now = self.base - timedelta(hours=1)
        for seconds in (0, 7, 59):
            with patch.object(store, "_draw_offset", return_value=seconds):
                store.next_occurrence([self.alarm], now)
            with patch.object(store.random, "randint", return_value=0):
                due = store.next_fire_at(self.alarm, now)
            self.assertEqual(due, self.base + timedelta(minutes=1))
            with patch.object(store.random, "randint", side_effect=AssertionError("redraw")):
                self.assertEqual(store.next_fire_at(self.alarm, now), due)
            self.alarm["id"] += "x"

    def test_early_last_second_cannot_trigger_in_original_minute(self):
        with patch.object(store.random, "randint", return_value=-1):
            due = self.tick(self.base - timedelta(minutes=20))
        self.assertEqual(due, self.base - timedelta(seconds=1))
        plan = store.next_occurrence([self.alarm], due)
        with patch.object(scheduler, "datetime", wraps=datetime) as clock:
            clock.now.return_value = self.base
            self.assertFalse(scheduler.can_start(plan))
        with patch.object(scheduler, "run_sequence") as run:
            self.tick(self.base)
            self.tick(self.base + timedelta(seconds=59))
            run.assert_not_called()
        self.assertEqual(self.summary(self.base)["status"], "missed")

    def test_independent_days_and_alarms_share_persisted_times(self):
        alarms = [dict(self.alarm, id=name, days=[5, 6]) for name in ("A", "B")]
        now = self.base - timedelta(hours=1)
        with patch.object(store.random, "randint", side_effect=range(-120, 0)):
            plans = store.occurrences(alarms, now)
        self.assertEqual(len(set(p.planned for p in plans)), len(plans))
        with patch.object(store.random, "randint", side_effect=AssertionError("redraw")):
            self.assertEqual(store.occurrences(alarms, now), plans)
            self.assertEqual(store.next_enabled_alarm(alarms, now)[1], self.base - timedelta(seconds=120))

    def test_delayed_draw_survives_original_time_and_fires_once(self):
        due = self.base + timedelta(seconds=79)
        with patch.object(store, "_draw_offset", return_value=79):
            self.assertEqual(self.tick(self.base - timedelta(hours=1)), due)
        self.tick(self.base + timedelta(seconds=59))
        self.assertFalse(self.summary(self.base))
        self.assertEqual(store.next_fire_at(self.alarm, self.base), due)
        self.tick(due)
        self.tick(due + timedelta(seconds=1))
        self.tick(due + timedelta(seconds=10))
        summary = self.summary(self.base)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["original_at"], "2026-12-25 18:42:00")
        self.assertEqual(summary["planned_at"], "2026-12-25 18:43:19")
        self.assertEqual(scheduler.LOG_FILE.read_text().count("到点执行"), 1)
        summary.update(report_level="ok", captures={"verified": 0, "excluded": []}, report_attachments=[])
        body = report.compose(summary)[1]
        for fragment in ["原定时间", "18:42", "随机计划", "18:43:19", "实际触发"]:
            self.assertIn(fragment, body)

    def test_early_draw_and_range_change_do_not_repeat(self):
        due = self.base - timedelta(seconds=181)
        with patch.object(store.random, "randint", return_value=-181):
            self.tick(self.base - timedelta(hours=1))
        self.tick(due - timedelta(seconds=1))
        self.assertFalse(self.summary(self.base))
        self.tick(due + timedelta(seconds=2))
        store.save_alarms([dict(self.alarm, float_minutes=0)])
        self.tick(self.base)
        self.assertEqual(scheduler.LOG_FILE.read_text().count("到点执行"), 1)
        self.assertEqual(self.summary(self.base)["planned_at"], "2026-12-25 18:38:59")

    def test_missed_random_slot_no_replay(self):
        with patch.object(store.random, "randint", return_value=-196):
            self.tick(self.base - timedelta(minutes=20))
        self.tick(self.base)
        self.tick(self.base + timedelta(minutes=1))
        summary = self.summary(self.base)
        self.assertEqual(summary["status"], "missed")
        self.assertEqual(summary["planned_at"], "2026-12-25 18:38:44")
        self.assertEqual(scheduler.LOG_FILE.read_text().count("未触发"), 1)

    def test_midnight_both_directions(self):
        for hour, minute, seconds in [(0, 2, -217), (23, 58, 156)]:
            original = self.base.replace(hour=hour, minute=minute)
            store.save_alarms([dict(self.alarm, hour=hour, minute=minute)])
            due = original + timedelta(seconds=seconds)
            with patch.object(store, "_draw_offset", return_value=seconds):
                self.assertEqual(self.tick(original - timedelta(hours=1)), due)
            self.tick(due)
            self.tick(due + timedelta(seconds=2))
            self.assertEqual(self.summary(original)["planned_at"], str(due))
        self.assertEqual(scheduler.LOG_FILE.read_text().count("到点执行"), 2)

    def test_once_and_disabled_use_original_time(self):
        now = self.base - timedelta(hours=1)
        once = dict(self.alarm, days=[], once_at=self.base.isoformat())
        with patch.object(store.random, "randint", side_effect=AssertionError("unexpected draw")):
            self.assertEqual(store.next_fire_at(once, now), self.base)
            store.save_alarms([dict(self.alarm, float_minutes=0)])
            self.assertEqual(self.tick(now), self.base)
            self.tick(self.base)
            self.assertEqual(self.summary(self.base)["float_minutes"], 0)

    def test_new_alarm_within_window_uses_remaining_seconds(self):
        now = self.base - timedelta(seconds=30, milliseconds=200)
        with patch.object(store.random, "randint", side_effect=lambda lo, hi: lo):
            first = store.next_fire_at(self.alarm, now)
        self.assertGreater(first, now)
        self.assertLess(first - now, timedelta(seconds=1))
