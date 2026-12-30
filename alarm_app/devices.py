"""Read-only USB discovery and diagnostics. Never persist a device identifier."""
import os
from pathlib import Path
import re
import shutil
import subprocess

from alarm_app import store
from alarm_app.run_log import read_json
from alarm_app.runtime import HIDDEN, RESOURCES, WINDOWS, acquire, write_json
from scripts.feishu_foreground import CheckError

PACKAGE = "com.ss.android.lark"
ACTIVITY = PACKAGE + "/.main.app.MainActivity"
DOWNLOAD = "https://developer.android.com/tools/releases/platform-tools"


def component(folder):
    required = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll") if WINDOWS else ("adb",)
    if folder.is_absolute() and all((folder / name).is_file() for name in required):
        return (folder / required[0]).resolve()
    raise CheckError("adb_missing", "请选择解压后的完整 Platform-Tools 文件夹。")


def configure(folder):
    tool = component(Path(folder))
    if "Android Debug Bridge" not in query(tool, "version"):
        raise CheckError("adb_missing", "无法确认 ADB 版本，请检查所选目录。")
    store.ensure_data_dir()
    write_json(store.DATA_DIR / "platform-tools.json", {"path": str(tool.parent)})


def locate():
    preferred = read_json(store.DATA_DIR / "platform-tools.json").get("path")
    if preferred:
        return component(Path(preferred))
    folders = [Path(os.environ[v]) / "platform-tools" for v in ("ANDROID_HOME", "ANDROID_SDK_ROOT")
               if os.environ.get(v)]
    if WINDOWS:
        folders.insert(0, Path(os.environ["LOCALAPPDATA"]) / "Android/sdk/platform-tools")
    else:
        folders.insert(0, RESOURCES / "tools/platform-tools")
        folders.append(Path.home() / "Library/Android/sdk/platform-tools")
        if found := shutil.which("adb"):
            folders.append(Path(found).absolute().parent)
    for folder in folders:
        try:
            return component(folder)
        except CheckError:
            continue
    raise CheckError("adb_missing", "未找到 ADB。请下载并解压 Platform-Tools，或选择已有目录。")


def query(adb, *args):
    try:
        result = subprocess.run([str(adb), *args], capture_output=True, timeout=5, **HIDDEN)
    except subprocess.TimeoutExpired:
        raise CheckError("adb_timeout", "ADB 未在时限内响应。") from None
    except OSError:
        raise CheckError("adb_missing", "无法启动 ADB，请检查组件是否完整。") from None
    if result.returncode == 1 and args[-4:] == ("shell", "pm", "path", PACKAGE) and not result.stderr.strip():
        return ""
    if result.returncode:
        raise CheckError("adb_query", "ADB 查询失败，请检查连接并重新检测。")
    return result.stdout.decode("utf-8", "replace").strip()


def parse_devices(listing):
    lines = listing.splitlines()
    if not lines or not lines[0].startswith("List of devices attached"):
        raise CheckError("adb_query", "无法识别 ADB 返回的设备列表。")
    rows = [line.split() for line in lines[1:] if line.strip()]
    if not rows:
        raise CheckError("disconnected", "未检测到手机。请检查数据线、USB 端口、调试开关和厂商驱动。")
    if len(rows) != 1:
        models = [f[6:40] for row in rows for f in row[2:] if re.fullmatch(r"model:[\w.-]+", f)]
        detail = "（" + "、".join(models[:3]) + "）" if models else ""
        raise CheckError("multiple_devices", f"检测到 {len(rows)} 台设备{detail}，请只连接一台 USB 手机。")
    if len(rows[0]) < 2:
        raise CheckError("adb_query", "设备列表不完整，请重新检测。")
    serial, state, *info = rows[0]
    if state == "unauthorized":
        raise CheckError("unauthorized", "请在手机上确认这台电脑的 USB 调试授权。")
    if state != "device":
        raise CheckError("offline", "设备离线或尚未就绪，请重新连接。")
    if ":" in serial or serial.startswith("emulator-") or "_adb-tls-" in serial:
        raise CheckError("wireless", "当前连接不是 USB 手机，请检查数据线。")
    model = next((f[6:40] for f in info if re.fullmatch(r"model:[\w.-]+", f)), "Android")
    return serial, model, any(f.startswith("usb:") for f in info)


def select():
    adb = locate()
    serial, model, usb = parse_devices(query(adb, "devices", "-l"))
    if not usb:
        # Windows hosts may omit the USB path. Ask adb to identify the USB transport.
        try:
            usb = query(adb, "-d", "get-serialno") == serial
        except CheckError:
            usb = False
        if not usb:
            raise CheckError("wireless", "未能确认唯一的 USB 连接，未操作设备。")
    return str(adb), serial, model


def diagnose():
    store.ensure_data_dir()
    with (store.DATA_DIR / "sequence.lock").open("a+b") as lock:
        try:
            acquire(lock, wait=False)
        except BlockingIOError:
            return "手机正在执行任务，请稍后再检查。"
        try:
            adb, serial, model = select()
            value = query(adb, "-s", serial, "shell", "pm", "path", PACKAGE)
            state = "已安装飞书" if value.startswith("package:") else "未找到飞书"
            return f"{model} · USB 调试已授权 · {state}"
        except CheckError as exc:
            return exc.text
