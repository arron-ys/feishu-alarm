"""End-to-end installation checks on a clean hosted runner with no phone or recipient."""
from pathlib import Path
import os
import subprocess
import sys
import time

if (sys.platform != "win32" or os.getenv("GITHUB_ACTIONS") != "true"
        or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
    raise SystemExit("Hosted Windows CI only")

import win32con
import win32gui
import win32process

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from alarm_app import background, runtime, store


def wait_for(predicate, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.25)
    raise TimeoutError("Timed out waiting for " + predicate.__name__)


def check(exe, mode):
    task = background.LoginTask()
    if mode == "removed":
        assert task.current() is None, "Login task left behind"
        assert not runtime.in_use(store.DATA_DIR / "scheduler.lock")
        assert (store.DATA_DIR / "platform-tools.json").is_file()
        print("Task removed on uninstall; user settings retained")
        return

    if mode == "fresh":
        assert task.current() is None and not store.ROOT.exists(), "Expected a clean CI account"
        store.ensure_data_dir()
        # Disable real USB discovery even if a runner image happens to contain an SDK.
        runtime.write_json(store.DATA_DIR / "platform-tools.json", {"path":str(store.ROOT / "absent")})
    else:
        assert list((store.ROOT / "backups").glob("*/platform-tools.json"))
        assert (store.DATA_DIR / "upgrading").exists()

    assert not store.ALARMS_FILE.exists()
    if mode == "fresh":
        assert not store.SETTINGS_FILE.exists()
    else:
        assert not store.load_settings()["email_enabled"]
    app = subprocess.Popen([str(exe)], cwd=exe.parent)

    def started():
        if app.poll() is not None:
            raise RuntimeError(f"Unexpected app exit {app.returncode}")
        return background.health() == "运行中"

    wait_for(started)
    assert background.matches(task.current(), str(exe), "--scheduler")
    pid = (store.DATA_DIR / "scheduler.pid").read_text()
    subprocess.run([str(exe)], timeout=12, check=True)
    assert app.poll() is None

    def close(hwnd, _):
        if win32gui.GetWindowText(hwnd) == "飞书闹钟" and win32process.GetWindowThreadProcessId(hwnd)[1] == app.pid:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)

    win32gui.EnumWindows(close, None)
    assert app.wait(timeout=15) == 0
    time.sleep(6)
    assert background.health() == "运行中"
    assert (store.DATA_DIR / "scheduler.pid").read_text() == pid
    print(mode + ": installed EXE registered, single instance, scheduler alive after window exit")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), sys.argv[2])
