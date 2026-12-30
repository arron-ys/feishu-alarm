#!/usr/bin/env python3
"""飞书闹钟的 桌面窗口。"""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import (
    Canvas, Frame, Label, PhotoImage, Scrollbar, StringVar, Text, Tk, Toplevel, TclError, messagebox,
)

ROOT = Path(__file__).resolve().parent.parent
APP_ICON = ROOT / "飞书闹钟.app" / "Contents" / "Resources" / "AppIcon.png"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alarm_app.runtime import WINDOWS, HIDDEN
from alarm_app.appearance import ACCENT, BG, CARD, EDGE, FONT, MUTED, TAB_BG, TEXT, Action, Skin
from alarm_app.run_log import STEPS, latest_summary, read_summary, run_directory
from alarm_app.sequence import run_sequence
from alarm_app.report import artifact_path
from alarm_app.store import (
    HOLD_SECONDS, clone_alarm, default_alarm, format_time,
    load_alarms, load_latest_result, load_settings, next_occurrence, save_alarms, save_manual_result, save_settings,
)
from alarm_app.editor import AlarmEditor
from alarm_app.views import AlarmCard, GuideLink, Header, SettingsPanel


class AlarmApp:
    def __init__(self) -> None:
        self.root = Tk()
        self.root.title("飞书闹钟")
        self.root.geometry("420x720")
        self.root.minsize(400, 640)
        self.root.configure(bg=BG)
        if WINDOWS:
            icon = Path(__file__).with_name("assets") / "app.ico"
            if icon.is_file():
                self.root.iconbitmap(default=str(icon))
        if sys.platform == "darwin":
            self.root.tk.call("tk", "appname", "飞书闹钟")
            try:
                self._app_icon = PhotoImage(master=self.root, file=str(APP_ICON))
                self.root.iconphoto(True, self._app_icon)
            except TclError as error:
                logging.getLogger(__name__).warning("应用图标未加载：%s", error)
            try:
                self.root.update_idletasks()
                self.root.tk.call("tk::unsupported::MacWindowStyle", "appearance", ".", "darkaqua")
            except TclError:
                pass
        self.skin = Skin(self.root)
        self.alarms, self.settings = load_alarms(), load_settings()
        self.email_var = StringVar(master=self.root, value=self.settings["email_to"])
        self.page = ""
        self._manual_busy = False
        self._detail_run_id = None
        self._messages = queue.SimpleQueue()
        if self.root.tk.call("tk", "windowingsystem") in ("aqua", "win32"):
            # Tk can remap an unchanged page without exposing its children.
            # Canvas window items (cards, details) map later than their parent.
            self.root.bind("<Map>", self._on_map, add="+")
        self._build()
        self.refresh()
        self.show_page("alarms")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._tick_after = self.root.after(350, self._tick_ui)

    def _build(self):
        self.tabbar = Frame(self.root, bg=TAB_BG, height=58)
        self.tabbar.pack(side="bottom", fill="x")
        self.tabbar.pack_propagate(False)
        Frame(self.tabbar, bg="#34415a", height=1).pack(fill="x")
        nav = Frame(self.tabbar, bg=TAB_BG)
        nav.pack(fill="both", expand=True, padx=22, pady=(4, 6))
        nav.columnconfigure((0, 1), weight=1, uniform="tabs")
        nav.rowconfigure(0, weight=1)
        self.tabs = {}
        for col, (key, title, icon) in enumerate((("alarms", "闹钟", "clock"), ("settings", "设置", "settings"))):
            tab = Action(nav, self.skin, title, lambda k=key: self.show_page(k), icon, "tab")
            tab.grid(row=0, column=col, sticky="nsew", padx=(0, 4) if col == 0 else (4, 0))
            self.tabs[key] = tab
        self.pages = {key: Frame(self.root, bg=BG) for key in ("alarms", "settings", "guide")}

        alarms = self.pages["alarms"]
        self.header = Header(alarms, self.skin, on_details=self.show_run_details)
        self.header.pack(side="top", fill="x")
        footer = Frame(alarms, bg=BG)
        footer.pack(side="bottom", fill="x", padx=22, pady=(10, 16))
        self.add_button = Action(footer, self.skin, "添加闹钟", self.add_alarm, "plus", "primary")
        self.add_button.pack(fill="x", pady=(0, 8))
        self.run_button = Action(footer, self.skin, "立即执行一次", self.run_now, "play")
        self.run_button.pack(fill="x")

        self.scroller = Canvas(alarms, width=1, height=1, bg=BG, highlightthickness=0, yscrollincrement=1)
        self.scroller.pack(fill="both", expand=True, padx=22)
        self.list_frame = Frame(self.scroller, bg=BG)
        self.list_window = self.scroller.create_window(0, 0, window=self.list_frame, anchor="nw")
        self.scroller.bind("<Configure>", self._size_list)
        self.list_frame.bind("<Configure>", lambda _: self._scroll_region())
        self.root.bind("<MouseWheel>", self._wheel)
        self.root.bind("<Prior>", lambda _: self._page_list(-1))
        self.root.bind("<Next>", lambda _: self._page_list(1))

        settings = self.pages["settings"]
        Header(settings, self.skin, settings=True).pack(fill="x")
        self.settings_panel = SettingsPanel(settings, self.skin, self.settings, self.email_var,
                                            self.set_debug_screenshots, self.set_email_enabled,
                                            self.save_email_address)
        self.settings_panel.pack(fill="x", padx=22)
        if WINDOWS:
            from alarm_app.windows_panel import WindowsPanel
            self.windows = WindowsPanel(settings, self)
            self.windows.pack(fill="x", padx=22, pady=(12, 0))
        self.guide_link = GuideLink(settings, self.skin, lambda: self.show_page("guide"))
        self.guide_link.pack(fill="x", padx=22, pady=(14, 0))

        guide = self.pages["guide"]
        content = Frame(guide, bg=BG)
        content.pack(fill="both", expand=True, padx=22, pady=14)
        self.back_button = Action(content, self.skin, "返回设置", lambda: self.show_page("settings"), "settings")
        self.back_button.pack(fill="x")
        Label(content, text="使用说明", font=(FONT, -30, "bold"), bg=BG, fg=TEXT).pack(anchor="w", pady=(12, 10))
        for heading, lines in (
            ("USB 连接", (
                "闲时可拔线。请在「下一响」前用 USB 数据线\n接回手机，执行期间保持连接。",
                "到点未连接会导致执行失败，接回后不补跑。",
                "如手机提示 USB 调试授权，请点「允许」。",
            )),
            ("华为手机 · 防误触模式", (
                "请保持手机顶部无遮挡，避免提示挡住飞书。",
                "在「设置 → 辅助功能」关闭「防误触模式」。",
            )),
            ("华为手机 · 智慧多窗", (
                "为避免「一步小窗」挡住飞书，在手机设置中\n搜索「智慧多窗」，关闭「智慧多窗应用栏」。",
                "也可从「系统」或「辅助功能」进入智慧多窗。",
            )),
        ):
            instructions = Frame(content, bg=CARD, padx=16, pady=9, highlightthickness=1, highlightbackground=EDGE)
            instructions.pack(fill="x", pady=(0, 10))
            Label(instructions, text=heading, bg=CARD, fg=TEXT,
                  font=(FONT, -17, "bold")).pack(anchor="w", pady=(0, 4))
            for line in lines:
                Label(instructions, text=line, justify="left", wraplength=316, anchor="w", bg=CARD, fg=MUTED, pady=0,
                      font=(FONT, -14)).pack(anchor="w", pady=2)
        self.editor = AlarmEditor(self.root, self.skin, self._save_editor, self._cancel_editor)
        self.pages["editor"] = self.editor
        self.root.bind("<Escape>", self._escape)

    def _escape(self, event):
        if self.page == "editor":
            self._cancel_editor()
        elif self.page == "guide":
            self.show_page("settings")

    def _on_map(self, event):
        widget = event.widget

        def repaint():
            if widget.winfo_exists() and widget.winfo_ismapped():
                widget.event_generate("<Expose>", width=widget.winfo_width(), height=widget.winfo_height())

        self.root.after_idle(repaint)

    def show_page(self, key):
        if self.page == key:
            return
        if self.page:
            if self.page == "settings":
                self.save_email_address()
            self.pages[self.page].pack_forget()
        if key == "editor":
            self.tabbar.pack_forget()
        elif self.page == "editor":
            self.tabbar.pack(side="bottom", fill="x")
        self.page = key
        self.pages[key].pack(fill="both", expand=True)
        for name, tab in self.tabs.items():
            tab.selected = name == ("settings" if key == "guide" else key)
            tab.redraw()
        if key == "guide":
            self.back_button.focus_set()

    def _size_list(self, event):
        self.scroller.itemconfigure(self.list_window, width=event.width)
        self._scroll_region()

    def _scroll_region(self):
        height = max(self.scroller.winfo_height(), self.list_frame.winfo_reqheight())
        self.scroller.configure(scrollregion=(0, 0, self.scroller.winfo_width(), height))

    def _wheel(self, event):
        if self.page == "alarms" and str(event.widget).startswith(str(self.scroller)):
            amount = event.delta if sys.platform == "darwin" else event.delta / 120
            self.scroller.yview_scroll(-round(amount*12), "units")

    def _page_list(self, n):
        if self.page == "alarms":
            self.scroller.yview_scroll(n, "pages")

    def refresh(self, reload=False):
        if reload:
            self.alarms = load_alarms()
        for child in self.list_frame.winfo_children():
            child.destroy()
        if not self.alarms:
            Label(self.list_frame, text="还没有闹钟", font=(FONT, -14), bg=BG, fg=MUTED).pack(pady=44)
        for alarm in self.alarms:
            card = AlarmCard(self.list_frame, self.skin, alarm, self.set_enabled, self.edit_alarm, self.delete_alarm)
            card.pack(fill="x", pady=(0, 11))
        self._refresh_header()

    def _refresh_header(self):
        now = datetime.now()
        upcoming = next_occurrence(self.alarms, now)
        heading = "暂无已启用的闹钟"
        if upcoming:
            when = upcoming.planned
            date = "今天" if when.date() == now.date() else f"{when.month:02d}月{when.day:02d}日"
            heading = date + " " + when.strftime("%H:%M:%S" if upcoming.minutes else "%H:%M")
        if WINDOWS and self.windows.started:
            state = self.windows.state.get().split(" · ")[-1]
            if state not in ("运行中", "执行中"):
                heading = "后台" + state
        if self._manual_busy:
            self._detail_run_id = None
            self.header.update_status((heading, "手动执行", "执行中"))
            return
        last = load_latest_result()
        journal = latest_summary()
        if journal and journal["finished_at"] >= str(last.get("finished_at") or ""):
            last = {**last, **journal} if last.get("run_id") == journal.get("run_id") else journal
        self._detail_run_id = last.get("run_id") if journal and last.get("run_id") == journal.get("run_id") else None
        stamp = str(last.get("finished_at") or "")
        try:
            finished = datetime.fromisoformat(stamp)
            stamp = finished.strftime("%H:%M" if finished.date() == datetime.now().date() else "%m-%d %H:%M")
        except ValueError:
            pass
        label = " · ".join(i for i in (stamp, last.get("label")) if i)
        result = ""
        if last:
            result = (last.get("verification_error") or "成功") if last.get("ok") else "失败"
            result = {"ok": "成功", "missed": "未触发", "busy": "设备忙", "interrupted": "中断"}.get(last.get("status"), result)
            if last.get("status") == "verification_failed":
                mail_code = last.get("steps", {}).get("mail", {}).get("code")
                result = ("截图失败" if last.get("exit_code") == 10 else
                          "发信结果未确认" if mail_code == "mail_unconfirmed" else "发信失败")
            if last.get("status") == "cancelled":
                result = "已取消"
            elif last.get("status") == "ok":
                result = {"recovered": "已恢复", "partial": "部分异常"}.get(last.get("report_level"), result)
            if last.get("logging_error"):
                result = "日志未保存"
        self.header.update_status((heading, label, result), details=bool(self._detail_run_id))

    def show_run_details(self):
        run_id = self._detail_run_id
        if not run_id:
            return
        summary = read_summary(run_id)
        if not summary:
            messagebox.showwarning("执行详情", "找不到这次的诊断日志。", parent=self.root)
            return
        detail = Toplevel(self.root)
        detail.title("执行详情")
        detail.transient(self.root)
        detail.geometry("455x520")
        detail.minsize(410, 360)
        detail.configure(bg=BG)
        detail.bind("<Escape>", lambda _: detail.destroy())
        Label(detail, text=summary["label"], bg=BG, fg=TEXT, font=(FONT, 21, "bold")).pack(anchor="w", padx=20, pady=(18, 10))
        footer = Frame(detail, bg=BG)
        footer.pack(side="bottom", fill="x", padx=20, pady=12)
        Action(footer, self.skin, ("在资源管理器中显示日志" if WINDOWS else "在 Finder 中显示日志"), lambda: self.reveal_run_log(run_id, detail), "book").pack(fill="x")
        content = Frame(detail, bg=CARD)
        content.pack(fill="both", expand=True, padx=20)
        scroll = Scrollbar(content)
        scroll.pack(side="right", fill="y")
        body = Text(content, wrap="word", bg=CARD, fg=TEXT, font=(FONT, 13), borderwidth=0, highlightthickness=0,
                    padx=12, pady=12, yscrollcommand=scroll.set)
        body.pack(fill="both", expand=True)
        scroll.configure(command=body.yview)
        if summary.get("float_minutes"):
            body.insert("end", f"原定时间  {summary['original_at']}（±{summary['float_minutes']} 分钟）\n")
        plan_label = "随机计划" if summary.get("float_minutes") else "计划时间"
        for title, key in ((plan_label, "planned_at"), ("触发记录", "requested_at"), ("结束时间", "finished_at")):
            if summary.get(key) and (key != "requested_at" or summary["status"] != "missed"):
                value = datetime.fromisoformat(summary[key]).strftime("%Y-%m-%d %H:%M:%S")
                body.insert("end", f"{title}  {value}\n")
        if state := summary.get("outcomes"):
            words = {"ok": "完成", "failed": "失败", "unknown": "未确认", "submitted": "已提交，收件未确认",
                     "skipped": "未发送", "missed": "未触发", "interrupted": "中断", "busy": "设备忙",
                     "not_started": "未开始", "cancelled": "已取消"}
            shots = state["screenshots"]
            body.insert("end", f"\n手机操作  {words.get(state['phone'], '未确认')}\n")
            body.insert("end", f"验证图  {shots['verified']}/2    现场图  {shots['evidence']} 张\n")
            body.insert("end", f"执行报告  {words.get(state['mail'], '未确认')}\n")
        failure = summary.get("first_failure")
        if failure:
            body.tag_configure("failure", foreground="#ffc3cc", font=(FONT, 13, "bold"))
            body.insert("end", f"\n首先出现的问题  {STEPS[failure['step']]}\n", "failure")
            body.insert("end", f"{failure['observed']}\n{failure['next_check']}\n")
        for kind, title in (("verification", "验证截图"), ("evidence", "现场截图")):
            pictures = [(key, step["artifact"]) for key, step in summary["steps"].items()
                        if step.get("artifact", {}).get("kind") == kind]
            if pictures:
                body.insert("end", "\n" + title + "\n")
            for key, item in sorted(pictures, key=lambda pair: pair[1]["captured_at"]):
                path = artifact_path(run_id, key, item)
                stamp = datetime.fromisoformat(item["captured_at"]).strftime("%H:%M:%S")
                body.insert("end", f"{stamp}  {STEPS[key]}  ")
                if path:
                    body.tag_configure(key, foreground=ACCENT, underline=True)
                    body.tag_bind(key, "<Button-1>", lambda _, p=path: os.startfile(p) if WINDOWS else subprocess.Popen(["/usr/bin/open", str(p)]))
                    body.insert("end", "查看\n", key)
                else:
                    body.insert("end", "文件不可用\n")
        if summary.get("progress"):
            body.insert("end", "\n尝试与恢复\n")
            for entry in summary["progress"]:
                body.insert("end", f"{entry['at'][11:19]}  {entry['observed']}\n")
        outcomes = {"ok": "完成", "failed": "失败", "missed": "未触发", "busy": "设备忙", "skipped": "跳过",
                    "submitted": "已提交", "interrupted": "中断", "started": "结果未知", "unknown": "未确认"}
        body.insert("end", "\n执行步骤\n")
        for key, name in STEPS.items():
            step = summary["steps"].get(key)
            if step:
                body.insert("end", f"{name}  {outcomes[step['status']]}\n{step.get('observed', '')}\n")
                if artifact := step.get("artifact"):
                    shot_time = datetime.fromisoformat(artifact["captured_at"]).strftime("%H:%M:%S.%f")[:-3]
                    body.insert("end", f"截图时间：{shot_time}\n{artifact['path']}\n")
                body.insert("end", "\n")
        body.configure(state="disabled")

    def reveal_run_log(self, run_id, parent):
        path = run_directory(run_id) / "summary.json"
        if path.is_file():
            if WINDOWS:
                subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "explorer.exe"), "/select,", str(path)], **HIDDEN)
            else:
                subprocess.Popen(["/usr/bin/open", "-R", str(path)])
        else:
            messagebox.showwarning("执行详情", "找不到这次的诊断日志。", parent=parent)

    def _tick_ui(self):
        try:
            notice = self._messages.get_nowait()
        except queue.Empty:
            pass
        else:
            self._manual_busy = False
            self._refresh_header()
            if notice:
                messagebox.showwarning("立即执行", notice, parent=self.root)
        latest = load_alarms()
        if latest != self.alarms:
            self.alarms = latest
            self.refresh()
        else:
            self._refresh_header()
        self._tick_after = self.root.after(1000, self._tick_ui)

    def set_debug_screenshots(self, enabled):
        self.settings["debug_screenshots"] = enabled
        save_settings(self.settings)

    def set_email_enabled(self, enabled):
        self.settings["email_enabled"] = enabled
        self.settings["email_to"] = self.email_var.get().strip()
        self.email_var.set(self.settings["email_to"])
        save_settings(self.settings)
        self.settings_panel.set_email_enabled(enabled)

    def save_email_address(self):
        email = self.email_var.get().strip()
        self.email_var.set(email)
        if email != self.settings["email_to"]:
            self.settings["email_to"] = email
            save_settings(self.settings)

    def close(self):
        self.save_email_address()
        self.root.after_cancel(self._tick_after)
        self.root.destroy()

    def set_enabled(self, alarm_id: str, enabled: bool) -> None:
        try:
            alarms = load_alarms(strict=True)
        except (OSError, ValueError, TypeError, KeyError):
            messagebox.showerror("无法保存", "无法读取已有闹钟。", parent=self.root)
            return
        for alarm in alarms:
            if alarm["id"] == alarm_id:
                if enabled and not alarm["days"] and not alarm["enabled"]:
                    alarm.update(once_at=None, once_result=None)
                alarm["enabled"] = enabled
        save_alarms(alarms)
        self.refresh(reload=True)

    def add_alarm(self) -> None:
        self._open_editor(default_alarm(), is_new=True)

    def edit_alarm(self, alarm: dict) -> None:
        self._open_editor(clone_alarm(alarm), is_new=False)

    def delete_alarm(self, alarm: dict) -> None:
        if not messagebox.askyesno("删除闹钟", f"删除 {format_time(alarm)} 这个闹钟？"):
            return
        try:
            alarms = [item for item in load_alarms(strict=True) if item["id"] != alarm["id"]]
        except (OSError, ValueError, TypeError, KeyError):
            messagebox.showerror("无法保存", "无法读取已有闹钟。", parent=self.root)
            return
        save_alarms(alarms)
        self.refresh(reload=True)

    def _open_editor(self, alarm: dict, is_new: bool) -> None:
        self.editor.begin(alarm, is_new)
        self.show_page("editor")
        self.editor.hour.entry.focus_set()
        self.editor.hour.entry.selection_range(0, "end")

    def _cancel_editor(self):
        self.show_page("alarms")
        self.add_button.focus_set()

    def _save_editor(self, draft, is_new):
        try:
            alarms = load_alarms(strict=True)
        except (OSError, ValueError, TypeError, KeyError):
            messagebox.showerror("无法保存", "无法读取已有闹钟，请检查本机闹钟文件。", parent=self.root)
            return
        if is_new:
            alarms.append(draft)
        else:
            prior = next((item for item in alarms if item["id"] == draft["id"]), None)
            if not prior:
                messagebox.showwarning("无法保存", "这条闹钟已被删除。", parent=self.root)
                self._cancel_editor()
                return
            if any(prior[k] != draft[k] for k in ("hour", "minute", "days")):
                prior.update(once_at=None, once_result=None)
            for key in ("hour", "minute", "days", "float_minutes", "label"):
                prior[key] = draft[key]
        try:
            save_alarms(alarms)
        except OSError as exc:
            messagebox.showerror("无法保存", f"请检查本机存储空间和写入权限。\n{exc}", parent=self.root)
            return
        self._cancel_editor()
        self.refresh(reload=True)

    def run_now(self):
        if self._manual_busy:
            return
        settings = load_settings()
        prompt = "立即在手机上执行一次？\n本次将尝试保存现场截图。"
        if settings["email_enabled"] and settings["email_to"]:
            prompt += "\n执行后将尝试发送报告，异常时可能附上手机现场画面。"
        elif settings["email_enabled"]:
            prompt += "\n未填写收件邮箱，不会发送执行报告。"
        elif settings["debug_screenshots"]:
            prompt += "\n飞书打开后还会尝试保存两张验证截图。"
        if not messagebox.askyesno("立即执行", prompt, parent=self.root):
            return
        self._manual_busy = True
        self._refresh_header()

        def worker():
            notice = None
            try:
                result = run_sequence(HOLD_SECONDS, "手动执行", settings=settings)
            except OSError:
                notice = "无法启动手机任务，请检查项目目录的访问权限。"
            else:
                if result is None or result.busy:
                    notice = "已有任务在执行，请稍后再试。"
                else:
                    try:
                        save_manual_result(result.summary("手动执行"))
                        if result.logging_error:
                            notice = "诊断日志未完整保存，请检查项目目录权限和可用空间。"
                    except OSError:
                        notice = "本次执行结果无法保存，请检查项目目录的访问权限。"
            self._messages.put(notice)

        threading.Thread(target=worker).start()

    def run(self):
        self.root.mainloop()


def main() -> None:
    if WINDOWS:
        from windows_main import main as windows_start
        windows_start()
    else:
        AlarmApp().run()


if __name__ == "__main__":
    main()
