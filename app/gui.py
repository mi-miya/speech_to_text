import queue
import threading
import tkinter as tk
from pathlib import Path

from .logger import logger
from .taskbar import TaskbarButton

APP_DIR = Path(__file__).resolve().parent.parent
APP_ID = "VoiceTools.SpeechToText"
ICON_PATH = str(APP_DIR / "icon.ico")

# タスクバーのボタンに付ける丸の色。待機中は付けない
STATE_COLORS = {
    "RECORDING": "#E53935",     # 赤
    "TRANSCRIBING": "#FDD835",  # 黄
    "LOADING": "#FB8C00",       # 橙
}


def build_commands(keep_mic_open):
    """右クリックのメニューの項目。チェック欄は作れないため、オンのときは文字で示す。"""
    mark = "✓ " if keep_mic_open else ""
    return [
        ("settings", "設定..."),
        ("keep_mic_open", mark + "常時通話モード (Bluetooth イヤホン用)"),
        None,
        ("restart", "再起動"),
        ("exit", "終了"),
    ]


class AppWindow:
    """画面には何も出さず、タスクバーのボタン（「書」）から操作を受け付ける。"""

    def __init__(self, on_click_callback, on_exit_callback, on_settings_callback,
                 on_restart_callback, on_keep_mic_open_callback, keep_mic_open=False):
        self.root = tk.Tk()
        self.root.title("音声入力ツール")
        self.root.withdraw()
        self.keep_mic_open = keep_mic_open
        self._on_keep_mic_open = on_keep_mic_open_callback
        self._actions = {
            "settings": on_settings_callback,
            "keep_mic_open": self._toggle_keep_mic_open,
            "restart": on_restart_callback,
            "exit": on_exit_callback,
        }

        # ボタンは別スレッドで動くため、Tk を使う操作はここに積んで mainloop 側で行う
        self._commands = queue.SimpleQueue()
        self.button = TaskbarButton(
            APP_ID, "音声入力ツール",
            icon=ICON_PATH,
            launcher=str(APP_DIR / "launch.vbs"),
            commands=build_commands(keep_mic_open),
            on_click=lambda: threading.Thread(target=on_click_callback).start(),
            on_command=self._commands.put,
            on_close=lambda: self._commands.put("exit"),
            log=logger.info,
        )
        self.button.start()
        self._poll_commands()

    def _poll_commands(self):
        # 操作の途中で例外が出ても受け付けが止まらないよう、次の予約を先に入れておく
        self.root.after(50, self._poll_commands)
        while not self._commands.empty():
            self._actions[self._commands.get()]()

    def _toggle_keep_mic_open(self):
        self._on_keep_mic_open(not self.keep_mic_open)

    def set_keep_mic_open(self, enabled):
        """メニューの表示を、いまの設定に合わせる"""
        self.keep_mic_open = enabled
        self.button.set_commands(build_commands(enabled))

    def set_state(self, state):
        """状態をボタンの丸の色で示す。どのスレッドから呼んでもよい"""
        self.button.set_state(STATE_COLORS.get(state))

    def run(self):
        self.root.mainloop()

    def quit(self):
        self.root.quit()
