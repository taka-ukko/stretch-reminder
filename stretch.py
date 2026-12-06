import argparse
import ctypes
import time
import tkinter as tk
from ctypes import wintypes

DEFAULT_INTERVAL_MINUTES = 60
DEFAULT_BREAK_SECONDS = 120
DEFAULT_LONG_BREAK_MINUTES = 20
QUIT_CONFIRM_SECONDS = 10
FONT = "Segoe UI"
TICK_MS = 1000

DESKTOP_SWITCHDESKTOP = 0x100
ERROR_ALREADY_EXISTS = 183
MUTEX_NAME = "StretchReminderSingleInstance"

user32 = ctypes.windll.user32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.SwitchDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds():
    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    user32.GetLastInputInfo(ctypes.byref(info))
    return (kernel32.GetTickCount() - info.dwTime) // 1000


def already_running():
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.get_last_error() == ERROR_ALREADY_EXISTS


def is_locked():
    desktop = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not desktop:
        return True
    locked = not user32.SwitchDesktop(desktop)
    user32.CloseDesktop(desktop)
    return locked


def grab_focus(window):
    window.update_idletasks()
    foreground_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    own_thread = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(foreground_thread, own_thread, True)
    user32.SetForegroundWindow(user32.GetParent(window.winfo_id()))
    user32.AttachThreadInput(foreground_thread, own_thread, False)
    window.focus_force()


def next_occurrence(clock_text):
    hours, minutes = map(int, clock_text.split(":"))
    now = time.localtime()
    target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hours, minutes, 0, 0, 0, -1))
    return target if target > time.time() else target + 24 * 3600


def format_duration(total_seconds):
    hours, remainder = divmod(int(total_seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


class StretchWindow(tk.Tk):
    def __init__(self, interval_seconds, break_seconds, long_break_seconds):
        super().__init__()
        self.interval_seconds = interval_seconds
        self.break_seconds = break_seconds
        self.long_break_seconds = long_break_seconds
        self.long_break_at = None
        self.committed = False
        self.active_seconds = 0
        self.current_break_seconds = 0
        self.dismissable = False
        self.on_break = False

        self.title("Stretch Reminder")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.clock = tk.Label(self, font=(FONT, 36), padx=60, pady=10)
        self.next_break = tk.Label(self, font=(FONT, 14))
        self.break_message = tk.Label(self, text="Get up and stretch", font=(FONT, 28), pady=20)
        self.dismiss_button = tk.Button(self, font=(FONT, 16), padx=30, pady=10, command=self.end_break)
        self.long_break = tk.Label(self, font=(FONT, 14))
        self.commit_frame = tk.Frame(self)
        tk.Label(self.commit_frame, text="Long break at (HH:MM)", font=(FONT, 14)).pack()
        self.commit_entry = tk.Entry(self.commit_frame, font=(FONT, 18), width=6, justify="center")
        self.commit_entry.pack(pady=10)
        self.commit_entry.bind("<Return>", lambda _: self.commit())
        tk.Button(self.commit_frame, text="Commit", font=(FONT, 14), command=self.commit).pack(pady=(0, 20))
        self.clock.pack()
        self.commit_frame.pack()
        self.commit_entry.focus_set()
        self.tick()

    @property
    def locked_in(self):
        return self.on_break or not self.committed

    def commit(self):
        try:
            self.long_break_at = next_occurrence(self.commit_entry.get())
        except (ValueError, OverflowError):
            self.commit_entry.delete(0, tk.END)
            return
        self.committed = True
        self.commit_frame.pack_forget()
        self.next_break.pack()
        self.long_break.pack(pady=(0, 20))
        self.long_break.config(text=f"Long break at {time.strftime('%H:%M', time.localtime(self.long_break_at))}")

    def tick(self):
        self.clock.config(text=time.strftime("%H:%M:%S"))
        if self.locked_in and self.state() == "iconic":
            self.deiconify()
        if self.on_break:
            self.tick_break()
        elif self.committed:
            self.tick_active()
        self.after(TICK_MS, self.tick)

    def tick_active(self):
        if not is_locked():
            self.active_seconds += TICK_MS / 1000
        self.next_break.config(text=f"Next break in {format_duration(self.interval_seconds - self.active_seconds)}")
        if self.long_break_at and time.time() >= self.long_break_at:
            self.long_break_at = None
            self.long_break.pack_forget()
            self.start_break(self.long_break_seconds)
        elif self.active_seconds >= self.interval_seconds:
            self.start_break(self.break_seconds)

    def tick_break(self):
        if self.dismissable:
            return
        remaining = max(0, self.current_break_seconds - idle_seconds())
        self.dismissable = remaining == 0
        if self.dismissable:
            self.dismiss_button.config(text="Dismiss", state="normal")
        else:
            self.dismiss_button.config(text=f"Dismiss in {format_duration(remaining)}", state="disabled")

    def start_break(self, seconds):
        self.on_break = True
        self.dismissable = False
        self.current_break_seconds = seconds
        self.next_break.config(text="Break time")
        self.break_message.pack()
        self.dismiss_button.pack(pady=(0, 30))
        self.tick_break()
        self.attributes("-topmost", True)
        self.deiconify()
        self.center()
        grab_focus(self)

    def end_break(self):
        self.on_break = False
        self.active_seconds = 0
        self.break_message.pack_forget()
        self.dismiss_button.pack_forget()
        self.attributes("-topmost", False)

    def center(self):
        self.update_idletasks()
        x = (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2
        y = (self.winfo_screenheight() - self.winfo_reqheight()) // 2
        self.geometry(f"+{x}+{y}")

    def close(self):
        if self.locked_in:
            QuitConfirm(self)
        else:
            self.destroy()


class QuitConfirm(tk.Toplevel):
    def __init__(self, root):
        super().__init__(root)
        self.root = root
        self.remaining = QUIT_CONFIRM_SECONDS
        self.title("Quit?")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.transient(root)
        self.grab_set()
        tk.Label(self, text="Quit without stretching?", font=(FONT, 16), padx=30, pady=15).pack()
        buttons = tk.Frame(self)
        buttons.pack(pady=(0, 15))
        self.quit_button = tk.Button(buttons, font=(FONT, 12), width=12, state="disabled", command=root.destroy)
        self.quit_button.pack(side="left", padx=5)
        tk.Button(buttons, text="Cancel", font=(FONT, 12), width=12, command=self.destroy).pack(side="left", padx=5)
        self.tick()

    def tick(self):
        if self.remaining > 0:
            self.quit_button.config(text=f"Quit in {self.remaining}")
            self.remaining -= 1
            self.after(TICK_MS, self.tick)
        else:
            self.quit_button.config(text="Quit", state="normal")


def main():
    if already_running():
        return

    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_MINUTES, help="minutes between breaks")
    parser.add_argument("--break-seconds", type=int, default=DEFAULT_BREAK_SECONDS, help="idle seconds before dismiss unlocks")
    parser.add_argument("--long-break", type=float, default=DEFAULT_LONG_BREAK_MINUTES, help="idle minutes before long break dismiss unlocks")
    args = parser.parse_args()

    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    StretchWindow(args.interval * 60, args.break_seconds, int(args.long_break * 60)).mainloop()


if __name__ == "__main__":
    main()
