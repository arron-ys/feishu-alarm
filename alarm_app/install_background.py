#!/usr/bin/env python3
"""安装并启动后台定时。关掉窗口后，到点仍会执行。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABEL = "com.connecthuawei.feishu.alarm"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
PYTHON = sys.executable
SCHEDULER = ROOT / "alarm_app" / "scheduler.py"
LOG = ROOT / "logs" / "alarm-scheduler.log"


def install_and_start() -> None:
    service = f"gui/{os.getuid()}/{LABEL}"
    current = subprocess.run(["launchctl", "print", service], text=True, capture_output=True)
    if current.returncode == 0 and str(SCHEDULER) in current.stdout:
        if "state = running" not in current.stdout:
            subprocess.run(["launchctl", "kickstart", service], check=True)
        return
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{PYTHON}</string>
    <string>{SCHEDULER}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{ROOT}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>{LOG}</string>
  <key>StandardErrorPath</key>
  <string>{LOG}</string>
</dict>
</plist>
""",
        encoding="utf-8",
    )
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], check=False, capture_output=True)
    subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(PLIST)], check=True)


if __name__ == "__main__":
    install_and_start()
    print("后台定时已启动。关掉窗口后，到点仍会执行。")
