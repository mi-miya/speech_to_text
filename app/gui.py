import tkinter as tk
from tkinter import ttk, messagebox
import threading
import sys
import os
import ctypes
from ctypes import wintypes
from .logger import logger

WIDGET_SIZE = 60
SCREEN_MARGIN = 20

# ウィンドウを丸く見せるための透過色。円の外側をこの色で塗り、Windows に
# 透明として扱わせる。円や文字に使わない、ほぼ黒の色にしておく
TRANSPARENT = "#010101"
# 読み上げツール（「読」）とそろえた、ボタンの文字と書体
LABEL = "書"
LABEL_FONT = ("Yu Gothic UI", -22, "bold")


def _get_work_area():
    """タスクバーを除いた作業領域 (left, top, right, bottom) を返す。

    取得に失敗した場合は None を返す。
    """
    try:
        SPI_GETWORKAREA = 0x0030
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception as e:
        logger.warning(f"Failed to get work area: {e}")
    return None


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def work_area_at(x, y):
    """(x, y) に最も近いモニターの、タスクバーを除いた範囲を返す。取得できなければ None。"""
    try:
        user32 = ctypes.WinDLL("user32")
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]
        info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
        monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 2)  # MONITOR_DEFAULTTONEAREST
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        r = info.rcWork
        return r.left, r.top, r.right, r.bottom
    except OSError:
        return None


def keep_visible(x, y, size):
    """アイコン全体が見える位置に直す。タスクバーの裏や画面の外だと、つかめなくなるため。"""
    area = work_area_at(x + size // 2, y + size // 2)
    if area is None:
        return x, y
    left, top, right, bottom = area
    return max(left, min(x, right - size)), max(top, min(y, bottom - size))


class FloatingWidget:
    def __init__(self, on_click_callback, on_exit_callback, on_settings_callback=None,
                 on_restart_callback=None, on_keep_mic_open_callback=None, keep_mic_open=False):
        self.root = tk.Tk()
        self.on_click_callback = on_click_callback
        self.on_exit_callback = on_exit_callback
        self.on_settings_callback = on_settings_callback
        self.on_restart_callback = on_restart_callback
        self.on_keep_mic_open_callback = on_keep_mic_open_callback
        self.keep_mic_open_var = tk.BooleanVar(master=self.root, value=keep_mic_open)

        # Window configuration
        self.root.overrideredirect(True)  # Frameless
        self.root.attributes('-topmost', True)  # Always on top
        self.root.attributes('-alpha', 0.8)  # Transparency
        x, y = self._initial_position()
        self.root.geometry(f"{WIDGET_SIZE}x{WIDGET_SIZE}+{x}+{y}")
        # 円の外側（四角いウィンドウの角）を透明にして、丸いボタンだけを見せる
        self.root.configure(bg=TRANSPARENT)
        self.root.wm_attributes("-transparentcolor", TRANSPARENT)

        self.canvas = tk.Canvas(self.root, width=60, height=60, bg=TRANSPARENT, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)

        # Draw circle button
        self.circle = self.canvas.create_oval(5, 5, 55, 55, fill='green', outline='white', width=2)

        # 状態は円の色で示し、文字は「書」のままにする（読み上げツールの「読」と同じ）
        self.text_id = self.canvas.create_text(30, 30, text=LABEL, fill="white", font=LABEL_FONT)

        # Bind events
        # Use ButtonRelease for click to distinguish from drag
        self.canvas.bind("<ButtonPress-1>", self.start_move)
        self.canvas.bind("<ButtonRelease-1>", self.on_click)
        self.canvas.bind("<B1-Motion>", self.do_move)
        self.canvas.bind("<Button-3>", self.show_context_menu) # Right click

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="設定", command=self.show_settings)
        if self.on_keep_mic_open_callback:
            self.menu.add_checkbutton(
                label="常時通話モード (Bluetooth イヤホン用)",
                variable=self.keep_mic_open_var,
                command=lambda: self.on_keep_mic_open_callback(self.keep_mic_open_var.get()),
            )
        if self.on_restart_callback:
            self.menu.add_command(label="再起動", command=self.on_restart_callback)
        self.menu.add_separator()
        self.menu.add_command(label="終了", command=self.exit_app)

        self.start_x = 0
        self.start_y = 0
        self.win_x = 0
        self.win_y = 0
        self.has_moved = False

    def _initial_position(self):
        """初期表示位置を返す。

        前回ドラッグで移動した保存位置があればそれを使い(隠れる位置なら見える位置へ直す)、
        なければ作業領域(タスクバー除く)の左下に配置する。
        """
        from .settings import current_settings

        x, y = current_settings.widget_x, current_settings.widget_y
        if x is not None and y is not None:
            x, y = keep_visible(x, y, WIDGET_SIZE)
            logger.info(f"Restoring widget position: +{x}+{y}")
            return x, y

        work = _get_work_area()
        if work:
            return work[0] + SCREEN_MARGIN, work[3] - WIDGET_SIZE - SCREEN_MARGIN

        # フォールバック: スクリーン全体サイズ(タスクバー込み)から概算
        return SCREEN_MARGIN, self.root.winfo_screenheight() - WIDGET_SIZE - SCREEN_MARGIN * 3

    def _save_position(self, x, y):
        """ウィンドウ位置を設定ファイルに保存する"""
        try:
            from .settings import current_settings, update_settings

            if update_settings({'widget_x': x, 'widget_y': y}):
                current_settings.widget_x = x
                current_settings.widget_y = y
                logger.info(f"Widget position saved: +{x}+{y}")
        except Exception as e:
            logger.error(f"Failed to save widget position: {e}")

    def start_move(self, event):
        self.start_x = event.x_root
        self.start_y = event.y_root
        self.win_x = self.root.winfo_x()
        self.win_y = self.root.winfo_y()
        self.has_moved = False

    def do_move(self, event):
        # Calculate delta from screen coordinates to avoid jitter
        dx = event.x_root - self.start_x
        dy = event.y_root - self.start_y

        if abs(dx) > 3 or abs(dy) > 3:
            self.has_moved = True
            new_x = self.win_x + dx
            new_y = self.win_y + dy
            self.root.geometry(f"+{new_x}+{new_y}")

    def on_click(self, event):
        # Only trigger click if we haven't dragged properly
        if not self.has_moved:
            if self.on_click_callback:
                threading.Thread(target=self.on_click_callback).start()
        else:
            # ドラッグ終了時に位置を保存し、次回起動時に復元する
            x, y = keep_visible(self.root.winfo_x(), self.root.winfo_y(), WIDGET_SIZE)
            self.root.geometry(f"+{x}+{y}")
            self._save_position(x, y)

    def show_context_menu(self, event):
        self.menu.post(event.x_root, event.y_root)

    def show_settings(self):
        """設定ダイアログを表示"""
        if self.on_settings_callback:
            self.on_settings_callback()

    def exit_app(self):
        if self.on_exit_callback:
            self.on_exit_callback()

    def set_keep_mic_open(self, enabled):
        """メニューのチェックを、起動時の質問などで決まった値に合わせる"""
        self.root.after(0, lambda: self.keep_mic_open_var.set(enabled))

    def set_state(self, state, color):
        # This must be called from the main thread
        # We can use self.root.after to ensure thread safety
        self.root.after(0, lambda: self._update_ui(state, color))

    def _update_ui(self, state, color):
        try:
            # 状態（待機・録音中・文字起こし中・読み込み中）は円の色だけで示す
            self.canvas.itemconfig(self.circle, fill=color)
        except Exception as e:
            logger.error(f"GUI Error: {e}")

    def run(self):
        self.root.mainloop()

    def quit(self):
        self.root.quit()
