"""Windows entry point for source, installer and portable builds."""
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile


def main():
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 11 x64 上运行此入口。")
    args = sys.argv[1:]
    if args == ["--self-test"]:
        # This path never registers a task, opens ADB or reads existing user data.
        with tempfile.TemporaryDirectory(prefix="Feishu Alarm 测试 ") as temp:
            os.environ["LOCALAPPDATA"] = temp
            from alarm_app.selftest import check
            return check(Path(temp))
    from alarm_app import store
    from alarm_app.runtime import acquire
    store.ensure_data_dir()
    if args == ["--scheduler"]:
        from alarm_app import scheduler
        return scheduler.main()
    if args in (["--upgrade"], ["--uninstall"]):
        from alarm_app import background
        background.control(args[0][2:])
        return 0
    if args:
        return 2
    with (store.DATA_DIR / "window.lock").open("a+b") as lock:
        try:
            acquire(lock, wait=False)
        except BlockingIOError:
            import ctypes
            window = ctypes.windll.user32.FindWindowW("TkTopLevel", "飞书闹钟")
            if window:
                ctypes.windll.user32.ShowWindow(window, 9)
                ctypes.windll.user32.SetForegroundWindow(window)
            return 0
        from alarm_app.gui import AlarmApp
        app = AlarmApp()
        marker = store.DATA_DIR / "upgrading"
        if marker.exists():
            marker.unlink()
            (store.DATA_DIR / "paused").unlink(missing_ok=True)
        app.windows.begin()
        app.run()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        result = main()
    except Exception as exc:
        if len(sys.argv) == 1 and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "无法打开飞书闹钟，请检查安装和本机数据目录。\n" + type(exc).__name__,
                                             "飞书闹钟", 16)
        elif os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_TEMP"):
            import traceback
            (Path(os.environ["RUNNER_TEMP"]) / "feishu-ci.json").write_text(traceback.format_exc(), encoding="utf-8")
        elif sys.stderr:
            import traceback
            traceback.print_exc()
        result = 1
    raise SystemExit(result)
