"""Windows-only settings. Keep COM, ADB and TLS calls off the Tk thread."""
import os
import queue
import threading
from tkinter import Entry, Frame, Label, StringVar, Toplevel, filedialog, messagebox, ttk
import webbrowser

from alarm_app import background, devices, smtp_report, store
from alarm_app.appearance import ACCENT, BG, FIELD, FONT, MUTED, TEXT, Action


def title(parent, text):
    Label(parent, text=text, bg=BG, fg=TEXT, font=(FONT, -18, "bold")).pack(anchor="w", pady=(12, 6))


def note(parent, text):
    Label(parent, text=text, wraplength=330, justify="left", bg=BG, fg=MUTED,
          font=(FONT, -13)).pack(anchor="w", pady=4)


class WindowsPanel(Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app, self.skin = app, app.skin
        self.state = StringVar(self, "待检查")
        self.device = StringVar(self, "待检查")
        self.detail = StringVar(self, "")
        self.pending = False
        self.polls = 0
        self.results = queue.SimpleQueue()
        self.started = False
        Label(self, textvariable=self.state, fg=ACCENT, font=(FONT, -13), bg=BG).pack(anchor="w", pady=(0, 6))
        actions = Frame(self, bg=BG)
        actions.pack(fill="x")
        actions.columnconfigure((0, 1), weight=1, uniform="settings")
        for i, (label, action, icon) in enumerate((("设备与后台", self.tools, "settings"), ("发件账户", self.sender, "mail"))):
            Action(actions, self.skin, label, action, icon).grid(row=0, column=i, sticky="ew", padx=3)

    def begin(self):
        self.started = True
        self.check()
        self.after(150, self.poll)

    def poll(self):
        try:
            kind, value, extra = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.pending = False
            if kind == "control":
                self.state.set("定时后台 · " + value)
                self.detail.set(extra)
                if value not in ("运行中", "执行中", "已暂停") and extra:
                    messagebox.showwarning("定时后台", extra, parent=self.app.root)
                if not self.device.get().startswith("正在"):
                    self.check("device")
            elif kind == "device":
                self.device.set(value)
            else:
                messagebox.showinfo("发件账户", value, parent=self.app.root)
        self.polls += 1
        if self.polls % 25 == 0 and not self.pending and self.state.get().endswith(
                ("运行中", "执行中", "未运行", "响应超时", "排程检查失败")):
            try:
                self.state.set("定时后台 · " + background.health())
            except OSError:
                self.state.set("定时后台 · 未就绪")
        self.after(200, self.poll)

    def check(self, action="ensure", folder=None):
        if self.pending:
            return
        self.pending = True
        if action == "device":
            self.device.set("正在检查 USB 连接…")
        elif action != "login":
            self.state.set("定时后台 · 正在检查…")

        def work():
            if action == "device":
                try:
                    if folder:
                        devices.configure(folder)
                    result = devices.diagnose()
                except (OSError, devices.CheckError) as exc:
                    result = str(exc)
                self.results.put(("device", result, ""))
                return
            if action == "login":
                try:
                    smtp_report.connect(*smtp_report.credentials()).close()
                    result = "加密连接和登录成功，未发送邮件。"
                except Exception:
                    result = "登录失败，请检查服务器、加密方式和授权码。"
                self.results.put(("login", result, ""))
                return
            try:
                import pythoncom
                pythoncom.CoInitialize()
                try:
                    result = background.control(action)
                finally:
                    pythoncom.CoUninitialize()
                extra = {"后台路径已变化": "后台仍指向其他目录。请在「设备与后台」中确认是否修复。",
                         "未运行": "定时后台未启动。请检查任务计划程序或尝试修复。",
                         "响应超时": "后台未及时响应，请检查本机日志。"}.get(result, "")
            except Exception as exc:
                result = "未就绪"
                info = getattr(exc, "excepinfo", None)
                number = info[-1] if info else getattr(exc, "hresult", None)
                code = f"0x{number & 0xffffffff:08X}" if isinstance(number, int) else "系统错误"
                extra = str(exc) if isinstance(exc, OSError) else (
                    f"无法管理登录任务（{code}）。请检查任务计划程序和账户权限。")
            self.results.put(("control", result, extra))

        threading.Thread(target=work, daemon=action in ("login", "device")).start()

    def dialog(self, heading):
        window = Toplevel(self)
        window.title(heading)
        window.transient(self.app.root)
        window.configure(bg=BG)
        window.resizable(False, False)
        window.bind("<Escape>", lambda _: window.destroy())
        frame = Frame(window, bg=BG, width=350)
        frame.pack(padx=20, pady=(4, 16))
        frame.columnconfigure(0, minsize=350)
        Frame(frame, width=350, height=1, bg=BG).pack()
        return window, frame

    def pair(self, frame, choices):
        row = Frame(frame, bg=BG)
        row.pack(fill="x", pady=4)
        for i, (name, action) in enumerate(choices):
            row.columnconfigure(i, weight=1, uniform="pair")
            Action(row, self.skin, name, action, "").grid(row=0, column=i, sticky="ew", padx=2)

    def tools(self):
        win, frame = self.dialog("设备与后台")
        title(frame, "USB 手机")
        Label(frame, textvariable=self.device, bg=BG, fg=ACCENT, font=(FONT, -13),
              wraplength=340, justify="left").pack(anchor="w", pady=5)

        def choose():
            folder = filedialog.askdirectory(parent=win, title="选择可信的 Platform-Tools 目录")
            if folder:
                self.check("device", folder)

        self.pair(frame, [("重新检测", lambda: self.check("device")), ("选择 ADB 目录", choose)])
        self.pair(frame, [("获取官方 Platform-Tools", lambda: webbrowser.open(devices.DOWNLOAD))])
        title(frame, "定时后台")
        Label(frame, textvariable=self.state, bg=BG, fg=ACCENT, font=(FONT, -13)).pack(anchor="w")
        Label(frame, textvariable=self.detail, bg=BG, fg=MUTED, font=(FONT, -12),
              wraplength=340, justify="left").pack(anchor="w")
        note(frame, "关窗后仍可定时执行。请保持登录和电脑唤醒。暂停后需手动恢复，错过的闹钟不补跑。")

        def confirm(action, prompt):
            if messagebox.askyesno("定时后台", prompt, parent=win):
                self.check(action)

        self.pair(frame, [("暂停定时", lambda: confirm("pause", "暂停所有定时任务？当前任务会先收尾。")),
                          ("恢复定时", lambda: self.check("resume"))])
        self.pair(frame, [("修复并启动", lambda: confirm("repair", "用当前程序重新注册并启动登录任务？")),
                          ("解除自启", lambda: confirm("remove", "暂停定时并移除本账户的登录任务？"))])
        self.pair(frame, [("打开本机数据目录", lambda: os.startfile(store.ROOT))])
        self.check("device")

    def sender(self):
        win, frame = self.dialog("发件账户")
        title(frame, "发件账户")
        config = smtp_report.account()
        fields = {}
        for key, name in (("sender", "发件邮箱"), ("host", "SMTP 服务器"), ("port", "端口"),
                          ("mode", "加密方式"), ("secret", "SMTP 授权码")):
            note(frame, name)
            var = fields[key] = StringVar(frame, config.get(key, {"port": 465, "mode": "SSL/TLS"}.get(key, "")))
            if key == "mode":
                ttk.Combobox(frame, textvariable=var, values=("SSL/TLS", "STARTTLS"), state="readonly").pack(fill="x")
            else:
                Entry(frame, textvariable=var, bg=FIELD, fg=TEXT, relief="flat", insertbackground=TEXT,
                      show="•" if key == "secret" else "", font=(FONT, -14)).pack(fill="x", ipady=4)
        note(frame, "授权码保存在 Windows 凭据管理器。修改时需重新输入。连接检查使用已保存的账户，不会发送邮件。")

        def save():
            try:
                config = {k: fields[k].get().strip() for k in ("sender", "host", "mode")}
                config["port"] = int(fields["port"].get())
                smtp_report.save(config, fields["secret"].get())
            except ValueError:
                messagebox.showerror("无法保存", "请检查发件邮箱、服务器、端口和授权码。", parent=win)
            except Exception:
                messagebox.showerror("无法保存", "无法保存账户或系统凭据。", parent=win)
            else:
                fields["secret"].set("")
                win.destroy()

        def clear():
            if messagebox.askyesno("移除发件账户", "删除本机发件账户和对应的 SMTP 授权码？", parent=win):
                try:
                    smtp_report.forget(smtp_report.account())
                    (store.DATA_DIR / "sender.json").unlink(missing_ok=True)
                except Exception:
                    messagebox.showerror("移除失败", "请检查凭据管理器和本机数据目录。", parent=win)
                else:
                    win.destroy()

        self.pair(frame, [("检查连接", lambda: self.check("login")), ("保存", save)])
        if config:
            self.pair(frame, [("移除账户", clear)])
