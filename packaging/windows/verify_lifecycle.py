"""Exercise a real per-user scheduled task on a disposable Windows CI runner only."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
import time

if sys.platform != "win32" or (sys.argv[1:] != ["--worker"] and (
        os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted")):
    raise SystemExit("Requires an ephemeral GitHub Windows runner")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
data = ROOT / "build" / "定时 验证"
os.environ["LOCALAPPDATA"] = str(data)
os.environ["FEISHU_ALARM_DRY_RUN"] = "0"

from alarm_app import background, devices, run_log, scheduler, store
from alarm_app.gui import AlarmApp
from alarm_app.selftest import Simulator
from scripts.feishu_foreground import Recovery


class PreviewTask(background.LoginTask):
    def __init__(self):
        super().__init__()
        self.name = "FeishuAlarm-CI-" + os.environ["GITHUB_RUN_ID"]


def worker():
    simulator = Simulator()
    devices.select = lambda: ("fake", "TEST", "USB")
    Recovery.call = simulator.call
    return scheduler.main()


def integration():
    assert not data.exists()
    data.mkdir(parents=True)
    background.LoginTask = PreviewTask
    background.command = lambda: (sys.executable, subprocess.list2cmdline([str(Path(__file__).resolve()), "--worker"]))
    task = PreviewTask()
    assert task.current() is None
    try:
        assert background.control() == "运行中", "Task not started"
        pid = scheduler.PID_FILE.read_text()
        assert background.control() == "运行中"
        assert scheduler.PID_FILE.read_text() == pid
        print("Registered; two launches share one scheduler", flush=True)
        app = AlarmApp()
        app.root.update()
        due = (datetime.now() + timedelta(seconds=68)).replace(second=0, microsecond=0)
        draft = dict(store.default_alarm(), hour=due.hour, minute=due.minute, label="临时预约",
                     once_at=due.isoformat(timespec="minutes"))
        app.add_alarm()
        app._save_editor(draft, True)
        app.close()
        assert datetime.now() < due
        print("Window closed before appointment", flush=True)
        end = time.monotonic() + 140
        while time.monotonic() < end:
            if run_log.latest_summary() and not store.load_alarms(strict=True)[0]["enabled"]:
                break
            time.sleep(.5)
        outcome = run_log.latest_summary()
        assert outcome.get("status") == "ok", outcome.get("status")
        assert outcome["source"] == "scheduled" and outcome["captures"]["verified"] == 2
        assert len(list(run_log.log_root().glob("*/*/summary.json"))) == 1
        assert not store.load_alarms(strict=True)[0]["enabled"]
        assert scheduler.PID_FILE.read_text() == pid
        print("One scheduled run, 2 verified frames, one-shot disabled", flush=True)
        assert background.control("pause") == "已暂停"
        assert background.control() == "已暂停"
        assert background.control("resume") == "运行中"
        time.sleep(6)
        assert len(list(run_log.log_root().glob("*/*/summary.json"))) == 1
        print("Pause persisted; resume did not replay", flush=True)
    finally:
        try:
            background.stop_and_wait()
        finally:
            task.remove()
    assert task.current() is None
    print("CI task removed", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        raise SystemExit(worker())
    integration()
