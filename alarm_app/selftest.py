"""Packaged smoke check. Run with a disposable LOCALAPPDATA and synthetic USB only."""
from datetime import datetime
import json
import os
from pathlib import Path

from alarm_app import devices, scheduler, store
from alarm_app.gui import AlarmApp
from alarm_app.run_log import latest_summary
from scripts.feishu_foreground import Recovery


class Simulator:
    def __init__(self):
        self.opened = False
        self.asleep = True
        self.starts = 0
        self.captures = 0

    def call(self, *args, **kwargs):
        request = " ".join(args)
        if request == "shell dumpsys window policy":
            return "showing=false"
        if request == "shell dumpsys window":
            focus = devices.ACTIVITY if self.opened else "com.huawei.android.launcher/.Launcher"
            return "mCurrentFocus=Window{aa u0 " + focus + "}"
        if request == "shell dumpsys power":
            return "mWakefulness=" + ("Asleep" if self.asleep else "Awake")
        if request == "shell input keyevent KEYCODE_WAKEUP":
            self.asleep = False
        elif request == "shell input keyevent KEYCODE_SLEEP":
            self.asleep = True
        elif request.startswith("shell am start"):
            self.opened = True
            self.starts += 1
        elif request.startswith("shell am force-stop"):
            self.opened = False
        elif request.startswith("shell pidof"):
            return "123" if self.opened else ""
        elif request == "exec-out screencap -p":
            self.captures += 1
            return (Path(__file__).with_name("assets") / "mobius.png").read_bytes()
        else:
            raise AssertionError("Unexpected simulator command")
        return ""


def check(temp):
    if store.ROOT != (temp.resolve() / "FeishuAlarm") or store.ROOT.exists():
        return 10
    simulator = Simulator()
    devices.select = lambda: ("fake", "TEST", "USB")
    Recovery.call = simulator.call
    app = AlarmApp()
    app.root.update()
    app.add_alarm()
    app.root.update()
    # Avoid crossing a minute boundary while saving the synthetic appointment.
    import time
    if datetime.now().second >= 56:
        time.sleep(5)
    now = datetime.now()
    alarm = dict(store.default_alarm(), hour=now.hour, minute=now.minute,
                 once_at=now.isoformat(timespec="minutes"), label="临时预约")
    app._save_editor(alarm, True)
    app.close()
    scheduler.tick()
    scheduler.tick()
    summary = latest_summary()
    # A blank illustration is inconclusive even with a missing model. Exercise
    # the bundled inference engine independently with a generated text line.
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont
    from alarm_app.windows_ocr import recognize
    sample = Image.new("RGB", (440, 120), "white")
    ImageDraw.Draw(sample).text((30, 20), "12345678", fill="black", font=ImageFont.load_default(size=64))
    image = BytesIO()
    sample.save(image, format="PNG")
    started = time.monotonic()
    recognized = any(item.text == "12345678" for item in recognize(image.getvalue(), 15))
    elapsed = round(time.monotonic() - started, 2)
    if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_TEMP"):
        # Only the synthetic run has been loaded. Do not print user paths or message contents.
        info = {k: summary.get(k) for k in ("status", "captures")}
        info["steps"] = {key: [step["status"], step.get("code")] for key, step in summary.get("steps", {}).items()}
        info.update(ocr_digits=recognized, ocr_seconds=elapsed, starts=simulator.starts, captures_attempted=simulator.captures, asleep=simulator.asleep)
        (Path(os.environ["RUNNER_TEMP"]) / "feishu-ci.json").write_text(json.dumps(info), encoding="utf-8")
    if simulator.starts != 1 or simulator.captures != 4 or not simulator.asleep:
        return 11
    if summary.get("status") != "ok" or summary["captures"]["verified"] != 2:
        return 12
    reopened = AlarmApp()
    reopened.root.update()
    ok = len(reopened.alarms) == 1 and not reopened.alarms[0]["enabled"] and reopened.header.details_visible
    reopened.close()
    if not recognized:
        return 14
    return 0 if ok else 13
