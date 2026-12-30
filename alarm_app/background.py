"""Windows per-user logon task. Calendar decisions stay in scheduler.tick()."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from alarm_app import store
from alarm_app.runtime import RESOURCES, acquire, in_use, write_json
from alarm_app.run_log import read_json


def paused():
    return (store.DATA_DIR / "paused").exists()


def pulse(state):
    write_json(store.DATA_DIR / "scheduler-heartbeat.json",
               dict(pid=os.getpid(), at=time.time(), state=state))


def health():
    if paused():
        return "已暂停"
    if not in_use(store.DATA_DIR / "scheduler.lock"):
        return "未运行"
    heartbeat = read_json(store.DATA_DIR / "scheduler-heartbeat.json")
    busy = heartbeat.get("state") == "busy"
    if time.time() - heartbeat.get("at", 0) > (360 if busy else 18):
        return "响应超时"
    if heartbeat.get("state") == "error":
        return "排程检查失败"
    return "执行中" if busy else "运行中"


def command():
    exe = Path(sys.executable).resolve()
    args = ["--scheduler"]
    if not getattr(sys, "frozen", False):
        args.insert(0, str(RESOURCES / "windows_main.py"))
        if exe.with_name("pythonw.exe").exists():
            exe = exe.with_name("pythonw.exe")
    if any(p.is_relative_to(Path(tempfile.gettempdir()).resolve()) for p in (exe, RESOURCES)):
        raise OSError("请先把整个程序目录解压到固定位置，再启动后台。")
    return str(exe), subprocess.list2cmdline(args)


class LoginTask:
    def __init__(self):
        import win32api
        import win32security
        from win32com.client import dynamic
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        self.sid = win32security.ConvertSidToStringSid(sid)
        user, domain, _ = win32security.LookupAccountSid(None, sid)
        self.user = f"{domain}\\{user}" if domain else user
        self.name = "FeishuAlarm-" + self.sid
        self.service = dynamic.Dispatch("Schedule.Service")
        self.service.Connect()
        self.folder = self.service.GetFolder("\\")

    def current(self):
        import pywintypes
        try:
            return self.folder.GetTask(self.name)
        except pywintypes.com_error as exc:
            detail = exc.excepinfo and exc.excepinfo[-1]
            if 0x80070002 in {n & 0xffffffff for n in (exc.hresult, detail) if n is not None}:
                return None
            raise

    def register(self, exe, args):
        spec = self.service.NewTask(0)
        spec.RegistrationInfo.Description = "飞书闹钟 · 登录后检查定时任务"
        spec.Principal.UserId = self.user
        spec.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
        spec.Principal.RunLevel = 0
        trigger = spec.Triggers.Create(9)  # TASK_TRIGGER_LOGON
        trigger.UserId = self.user
        action = spec.Actions.Create(0)
        action.Path = exe
        action.Arguments = args
        action.WorkingDirectory = str(Path(exe).parent)
        options = spec.Settings
        options.MultipleInstances = 2  # TASK_INSTANCES_IGNORE_NEW
        options.DisallowStartIfOnBatteries = False
        options.StopIfGoingOnBatteries = False
        options.RunOnlyIfNetworkAvailable = False
        options.RunOnlyIfIdle = False
        options.ExecutionTimeLimit = "PT0S"
        options.RestartInterval = "PT1M"
        options.RestartCount = 3
        options.StartWhenAvailable = True
        return self.folder.RegisterTaskDefinition(self.name, spec, 6, self.user, None, 3)

    def remove(self):
        if self.current() is not None:
            self.folder.DeleteTask(self.name, 0)


@contextmanager
def maintenance():
    store.ensure_data_dir()
    with (store.DATA_DIR / "background-control.lock").open("a+b") as handle:
        acquire(handle, timeout=8)
        yield


def matches(task, exe, args):
    actions = task.Definition.Actions
    return (actions.Count == 1 and Path(actions.Item(1).Path) == Path(exe)
            and actions.Item(1).Arguments == args)


def stop_and_wait():
    (store.DATA_DIR / "paused").touch()
    end = time.monotonic() + 15
    while in_use(store.DATA_DIR / "scheduler.lock") or in_use(store.DATA_DIR / "sequence.lock"):
        if time.monotonic() >= end:
            raise OSError("仍有任务在收尾。请稍后重试。")
        time.sleep(.2)


def control(action="ensure"):
    """Called in a COM-initialized thread. Never restart a busy task or steal its lock."""
    with maintenance():
        if action == "ensure" and paused():
            return "已暂停"
        task = LoginTask()
        current = task.current()
        if action in ("pause", "remove", "upgrade", "uninstall"):
            if action in ("upgrade", "uninstall"):
                if current is not None and not matches(current, *command()):
                    return "其他目录负责定时"
                if in_use(store.DATA_DIR / "window.lock") or in_use(store.DATA_DIR / "sequence.lock"):
                    raise OSError("请先结束当前任务并关闭飞书闹钟窗口。")
            if action == "upgrade" and not paused():
                (store.DATA_DIR / "upgrading").touch()
            stop_and_wait()
            if action == "upgrade":
                backup = store.ROOT / "backups" / time.strftime("%Y%m%d-%H%M%S")
                backup.mkdir(parents=True, exist_ok=True)
                for path in store.DATA_DIR.glob("*.json"):
                    shutil.copy2(path, backup / path.name)
            if action in ("remove", "uninstall"):
                (store.DATA_DIR / "upgrading").unlink(missing_ok=True)
                task.remove()
            return "已暂停"
        exe, args = command()
        moved = current is not None and not matches(current, exe, args)
        if moved and action != "repair":
            return "后台路径已变化"
        if moved:
            stop_and_wait()
        if not current or moved or not current.Enabled or action == "repair":
            current = task.register(exe, args)
        if action in ("resume", "repair") and paused():
            # No missed-run notifications for the period deliberately paused.
            stop_and_wait()
            state = store.load_state()
            state.pop("observed_schedule", None)
            store.save_state(state)
            (store.DATA_DIR / "paused").unlink(missing_ok=True)
        if not in_use(store.DATA_DIR / "scheduler.lock"):
            # Task Scheduler can keep the previous worker in Running for a
            # moment after it drops the lock. IgnoreNew would lose this start.
            until = time.monotonic() + 5
            while current.State == 4 and time.monotonic() < until:
                if in_use(store.DATA_DIR / "scheduler.lock"):
                    return health()
                time.sleep(.15)
            current.Run("")
            until = time.monotonic() + 8
            while time.monotonic() < until and health() in ("未运行", "响应超时"):
                time.sleep(.2)
        return health()
