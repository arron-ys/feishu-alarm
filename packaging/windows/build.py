"""Build on native Windows x64. Only explicit product assets enter the bundle."""
from importlib.metadata import distributions
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if sys.platform != "win32" or platform.machine().upper() not in {"AMD64", "X86_64"}:
    raise SystemExit("Windows x64 required")
if Path.cwd() != ROOT:
    raise SystemExit("Run from the repository root")

assets = ROOT / "alarm_app/assets"
build = ROOT / "build"
build.mkdir(exist_ok=True)
icon = build / "app.ico"
with Image.open(ROOT / "飞书闹钟.app/Contents/Resources/AppIcon.png") as image:
    image.save(icon, sizes=[(s,s) for s in (16,24,32,48,64,128,256)])
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
    "--noupx", "--name", "FeishuAlarm", "--icon", str(icon),
    "--add-data", f"{icon};alarm_app/assets",
    "--add-data", f"{assets / 'mobius.png'};alarm_app/assets",
    "--add-data", f"{assets / 'icons.png'};alarm_app/assets",
    "--collect-all", "rapidocr_onnxruntime", "--collect-binaries", "onnxruntime",
    "--hidden-import", "win32timezone", "--hidden-import", "win32com.client.dynamic",
    "--hidden-import", "win32cred", "--hidden-import", "win32security",
    "windows_main.py"], check=True)
bundle = ROOT / "dist/FeishuAlarm"
notices = bundle / "licenses"
notices.mkdir(exist_ok=True)
shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", notices / "Python.txt")
for package in distributions():
    for file in package.files or []:
        if file.name.lower().startswith(("license", "notice", "copying", "thirdpartynotices")):
            target = notices / package.metadata["Name"] / str(file).replace("..", "_")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(file), target)
for name in ["tcl", "tk"]:
    for file in (Path(sys.base_prefix) / "tcl").glob(name + "*/license.terms"):
        shutil.copyfile(file, notices / (name + ".txt"))
shutil.copyfile("packaging/windows/NOTICE.txt", bundle / "NOTICE.txt")
(bundle / "build.txt").write_text("Source: "+subprocess.check_output(["git","rev-parse","HEAD"],text=True)
        +sys.version+"\n"+subprocess.check_output([sys.executable,"-m","pip","freeze"],text=True),encoding="utf-8")
if len(list(bundle.rglob("*.onnx"))) < 3:
    raise SystemExit("OCR models missing")
for part in bundle.rglob("*"):
    if part.name in {"alarms.json","settings.json","sender.json","alarm-plans.json","adb.exe","adbkey","events.jsonl",
                     "summary.json","scheduler-state.json","latest.json","screen_shot","日志","验证证据",".git"}:
        raise SystemExit("Unexpected runtime data or tool in package")
