"""One bounded, read-only Feishu navigation session. Run with python -m scripts.feishu_reader."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import fcntl
from io import BytesIO
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import Image

from alarm_app import store
from scripts.reader_page import CHAT, PACKAGE, Page, Stop
from scripts.reader_history import History

# The foreground helper is also a standalone script with a sibling import.
sys.path.insert(0, str(Path(__file__).parent.resolve()))
try:
    fg = runpy.run_path(str(Path(__file__).with_name("feishu-foreground.py")))
finally:
    sys.path.pop(0)
CheckError = fg["CheckError"]
CaptureError = fg["CaptureError"]
ACTIVITY = PACKAGE + "/.main.app.MainActivity"
LIMIT = 240


def target(listing):
    rows = [line.split() for line in listing.splitlines()[1:] if line.strip()]
    if len(rows) != 1 or len(rows[0]) < 2:
        raise Stop("需要唯一一台 USB 手机。")
    serial, state, *info = rows[0]
    if state != "device" or not any(field.startswith("usb:") for field in info):
        raise Stop("USB 手机未就绪或未授权。")
    return serial


@contextmanager
def exclusive():
    store.ensure_data_dir()
    with (store.DATA_DIR / "sequence.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("手机正在执行其他任务。") from None
        now = datetime.now()
        alarms = json.loads(store.ALARMS_FILE.read_text()) if store.ALARMS_FILE.exists() else []
        due = store.next_enabled_alarm(alarms, now - timedelta(minutes=1))
        if due and due[1] <= now + timedelta(seconds=LIMIT + 30):
            raise Stop("临近正式闹钟，未操作手机。")
        yield


class Reader:
    def __init__(self, directory):
        adb = store.ROOT / "tools/platform-tools/adb"
        if not adb.exists():
            adb = shutil.which("adb")
        if not adb:
            raise Stop("未找到 ADB。")
        listing = subprocess.check_output([adb, "devices", "-l"], text=True, timeout=5)
        self.phone = fg["Recovery"](adb, target(listing), ACTIVITY, directory, total=LIMIT)
        self.directory = directory
        self.number = 0
        self.sleep_after = self.close_after = False

    def shell(self, *args):
        return self.phone.call("shell", *map(str, args))

    def clock(self):
        return self.shell("date '+%F %T %z'; getprop persist.sys.timezone").strip().splitlines()

    def start(self):
        p = self.phone
        p.save_evidence("evidence_baseline", timeout=4)
        stamp, self.zone = self.clock()
        self.date = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S %z")
        print(self.date, self.zone, self.directory)
        if not p.awake(p.deadline):
            self.sleep_after = True
            self.shell("input", "keyevent", "KEYCODE_WAKEUP")
            time.sleep(1)
            p.save_evidence("evidence_opened", timeout=4)
        policy = self.shell("dumpsys", "window", "policy")
        if re.search(r"(?m)^\s*showing=true\b", policy):
            if not re.search(r"(?m)^\s*secure=false\b", policy):
                raise Stop("需要在手机上解锁。")
            self.shell("wm", "dismiss-keyguard")
            time.sleep(.6)
            policy = self.shell("dumpsys", "window", "policy")
        if not re.search(r"(?m)^\s*showing=false\b", policy) or not p.awake(p.deadline):
            raise Stop("未确认亮屏解锁。")
        focus = p.read_focus()
        if not p.has_feishu_focus(focus) and focus.owner not in fg["LAUNCHERS"] and not focus.usb_candidate:
            raise Stop("初始页面不是桌面或飞书。" + focus.describe())
        self.close_after = not p.has_feishu_focus(focus)
        p.run()
        self.observe()

    def guard(self):
        p = self.phone
        focus = p.read_focus()
        if not p.awake(p.deadline) or not p.has_feishu_focus(focus) or not focus.regular_app:
            raise Stop("飞书不在前台或有遮挡。" + focus.describe())
        return focus

    def dump(self):
        try:
            return self.phone.call("exec-out", "uiautomator", "dump", "/dev/tty", timeout=7)
        except CheckError as exc:
            if exc.code not in {"adb_timeout", "adb_command"}:
                raise
            return ""

    def observe(self):
        p = self.phone
        for attempt in range(2):
            self.number += 1
            folder = self.directory / f"{self.number:02d}"
            time.sleep(.8)
            focus = self.guard()
            raw = self.dump()
            data, stamp = p.capture_png(p.deadline)
            path = fg["save_png"](data, folder, "evidence_opened")
            print(stamp, path, flush=True)
            (folder / "screen.xml").write_text(raw)
            if self.guard() != focus:
                raise Stop("采集时页面切换。")
            with Image.open(BytesIO(data)) as image:
                self.image = image.convert("RGB")
            loading = not raw or ('text="加载中' in raw and "ProgressBar" in raw)
            if loading and not attempt:
                continue
            if loading:
                raise Stop("页面仍在加载或无法获取界面层级。")
            self.focus = focus
            self.page = Page(raw, self.image.size, focus.name.partition("/")[2])
            return

    def step(self, action):
        # Re-evaluate the selector, including the group title, just before input.
        expected = action(self.page)
        if self.guard() != self.focus:
            raise Stop("原窗口已变化。")
        fresh = Page(self.dump(), self.image.size, self.page.activity)
        if action(fresh) != expected or self.guard() != self.focus:
            raise Stop("目标或窗口在操作前发生变化。")
        self.shell("input", *expected)
        self.observe()

    def open_tab(self, name):
        if not self.page.tab(name)[1]:
            self.step(lambda p: ("tap", *p.tab(name)[0].center))
        if not self.page.tab(name)[1]:
            raise Stop("未进入目标标签。")

    def calendar(self):
        self.open_tab("日历")
        # First locate the beginning, then scan forward. The axis is drawn on
        # a canvas. The visual reader checks the actual endpoints and gaps.
        for older in (True, False):
            for _ in range(8):
                area = self.page.today(self.date)
                axis = (0, self.image.height // 3, self.image.width // 7, area.bottom)
                before = self.image.crop(axis)
                self.step(lambda p: p.today(self.date).swipe(older))
                self.page.today(self.date)
                if before == self.image.crop(axis):
                    break
            else:
                raise Stop("未确认时间轴边界。")
        stamp, zone = self.clock()
        if (stamp[:10] != self.date.date().isoformat() or zone != self.zone
                or stamp.split()[-1] != self.date.strftime("%z")):
            raise Stop("采集期间手机日期或时区变化。")
        print("请核对当日列、全天区和各张图的起止刻度。")

    def open_group(self, name):
        if self.page.activity == CHAT:
            self.page.thread(name)
            return
        self.open_tab("消息")
        for index in range(5):
            if self.page.conversation(name):
                def select(page):
                    title = page.conversation(name)
                    if not title:
                        raise Stop("会话行已消失。")
                    return "tap", *title.center
                self.step(select)
                self.page.thread(name)
                return
            if index == 4:
                break
            before = self.image
            self.step(lambda p: p.inbox().swipe(False))
            if before == self.image:
                break
        raise Stop("已查看的消息列表内未找到完整匹配，未打开其他会话。")

    def chat(self, name, count):
        self.open_group(name)

        def viewport():
            box = self.page.thread(name)
            return self.image.crop((box.left, box.top, box.right, box.bottom))

        # Opening a group can restore an old scroll position.
        for _ in range(6):
            before = viewport()
            self.step(lambda p: p.thread(name).swipe(False))
            if before == viewport() and not self.page.find("back_to_bottom_drawable"):
                break
        else:
            raise Stop("未确认群聊底部。")
        history = History()
        for index in range(14):
            if not history.add(viewport(), self.page.thread(name), self.page):
                break
            print("已定位气泡", len(history.starts), flush=True)
            if len(history.starts) >= count or index == 13:
                break
            self.step(lambda p: p.thread(name).swipe(True))
        path = self.directory / "recent.png"
        print("待核对消息数", history.save(path, count), path, flush=True)

    def finish(self):
        p = self.phone
        errors = []
        if self.close_after and p.launched:
            p.deadline = time.monotonic() + 7
            try:
                self.shell("am", "force-stop", PACKAGE)
                time.sleep(.6)
                if p.has_feishu_focus(p.read_focus()):
                    raise Stop("未确认退出飞书。")
                print("飞书已离开前台")
            except (Stop, CheckError) as exc:
                errors.append(str(exc))
        if self.sleep_after:
            p.deadline = time.monotonic() + 7
            try:
                self.shell("input", "keyevent", "KEYCODE_SLEEP")
                time.sleep(.8)
                if not re.search(r"(?m)^\s*mWakefulness=(Dozing|Asleep)\s*$", self.shell("dumpsys", "power")):
                    raise Stop("未确认熄屏。")
                print("已熄屏")
            except (Stop, CheckError) as exc:
                errors.append(str(exc))
        if errors:
            raise Stop("收尾异常。" + " ".join(errors))


@contextmanager
def session():
    with exclusive():
        base = store.ROOT / "logs" / "reader"
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=base))
        reader = Reader(directory)
        try:
            reader.start()
            yield reader
        except (Stop, CheckError, CaptureError, OSError, ValueError):
            reader.phone.save_evidence("evidence_failure", timeout=4)
            raise
        finally:
            original = sys.exc_info()[1]
            try:
                reader.finish()
            except Stop as exc:
                if original is None:
                    raise
                print(exc, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="从手机采集可供视觉核对的飞书画面。")
    tasks = parser.add_subparsers(dest="task", required=True)
    tasks.add_parser("calendar")
    chat = tasks.add_parser("chat")
    chat.add_argument("name")
    chat.add_argument("--count", type=int, default=10, choices=range(1, 31))
    args = parser.parse_args()
    try:
        with session() as reader:
            if args.task == "calendar":
                reader.calendar()
            else:
                reader.chat(args.name, args.count)
    except (Stop, CheckError, CaptureError, OSError, subprocess.SubprocessError, ValueError) as exc:
        print("已停止。", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
