"""タスクバーのボタンだけでツールを操作するための部品。

  - ボタンを左クリック → on_click
  - ボタンを右クリック → ジャンプリストに並べたコマンド → on_command(コマンド名)
  - set_state(色) → ボタンの右下に色の丸を付ける (None で消す)

中身の無いウィンドウを最小化したまま置いておき、「元に戻す」の要求をクリックとみなす。
ジャンプリストの項目はプログラムの起動しかできないため、このファイルを
`--send` 付きで起動し、動いているツールのウィンドウへメッセージを送らせる。

音声入力ツール (speech_to_text) と読み上げツール (text_to_speech) に同じものを置いている。
直すときは両方をそろえること。
"""
import ctypes
import os
import struct
import sys
import threading
from ctypes import wintypes

WM_CLOSE = 0x0010
WM_SETICON = 0x0080
WM_SYSCOMMAND = 0x0112
WM_COMMAND_FROM_LIST = 0x8001   # WM_APP + 1: ジャンプリストからのコマンド (wParam = 番号)
WM_APPLY_STATE = 0x8002         # WM_APP + 2: 色の丸を付け直す
WM_REBUILD_LIST = 0x8003        # WM_APP + 3: ジャンプリストを作り直す
SC_RESTORE = 0xF120
SC_MAXIMIZE = 0xF030

# クリックの前に使っていたウィンドウとして覚えない、タスクバーまわりのウィンドウ
SHELL_CLASSES = {
    "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "XamlExplorerHostIslandWindow",
    "TopLevelWindowForOverflowXamlIsland", "TaskListThumbnailWnd", "NotifyIconOverflowWindow",
    "Windows.UI.Core.CoreWindow", "ForegroundStaging", "MultitaskingViewFrame",
}


def send_command(window_class, number):
    """動いているツールへコマンドを送る。ツールが動いていなければ False。"""
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    hwnd = user32.FindWindowW(window_class, None)
    if not hwnd:
        return False
    # 設定画面などを前面に出せるよう、クリックで得た前面化の権利をツールに渡す
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    user32.AllowSetForegroundWindow(pid)
    return bool(user32.PostMessageW(hwnd, WM_COMMAND_FROM_LIST, number, 0))


def circle_icon_bits(color, size=32):
    """白い縁の付いた色つきの丸を、アイコンのリソース形式で作る。"""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    center, outer = (size - 1) / 2, size / 2
    inner = outer - size / 10
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            distance = ((x - center) ** 2 + (y - center) ** 2) ** 0.5
            alpha = max(0.0, min(1.0, outer - distance))
            fill = max(0.0, min(1.0, inner - distance + 0.5))
            pixels += bytes(int(255 + (c - 255) * fill) for c in (b, g, r))
            pixels.append(int(255 * alpha))
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    return header + bytes(pixels) + bytes(((size + 31) // 32) * 4 * size)


def _circle_icon(color):
    user32 = ctypes.WinDLL("user32")
    user32.CreateIconFromResourceEx.restype = wintypes.HICON
    bits = circle_icon_bits(color)
    return user32.CreateIconFromResourceEx(bits, len(bits), True, 0x00030000, 32, 32, 0)


def _set_overlay(hwnd, hicon):
    """ITaskbarList3::SetOverlayIcon を呼ぶ (pywin32 に無いため vtable から直接呼ぶ)。"""
    import pythoncom
    clsid = bytes(pythoncom.MakeIID("{56FDF344-FD6D-11D0-958A-006097C9A090}"))
    iid = bytes(pythoncom.MakeIID("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"))
    ole32 = ctypes.WinDLL("ole32")
    ptr = ctypes.c_void_p()
    if ole32.CoCreateInstance(clsid, None, 1, iid, ctypes.byref(ptr)) != 0:
        return
    vtable = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                         ctypes.POINTER(ctypes.c_void_p))
    call = ctypes.WINFUNCTYPE
    try:
        call(ctypes.c_long, ctypes.c_void_p)(vtable[3])(ptr)  # HrInit
        call(ctypes.c_long, ctypes.c_void_p, wintypes.HWND, wintypes.HICON, wintypes.LPCWSTR)(
            vtable[18])(ptr, hwnd, hicon, None)               # SetOverlayIcon
    finally:
        call(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(ptr)  # Release


class TaskbarButton:
    """タスクバーのボタン。専用のスレッドで動き、コールバックもそのスレッドから呼ぶ。

    commands は (コマンド名, 表示名) の並び。None を入れると区切り線になる。
    """

    def __init__(self, app_id, title, icon, launcher, commands, on_click, on_command, on_close,
                 log=lambda message: None):
        self.app_id = app_id
        self.window_class = app_id + ".Button"
        self.title = title
        self.icon = icon
        self.launcher = launcher
        self.on_click = on_click
        self.on_command = on_command
        self.on_close = on_close
        self.log = log
        self.hwnd = None
        self._commands = list(commands)
        self._color = None
        self._icons = {}
        self._previous = None  # クリックの前に使っていたウィンドウ
        self._ready = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="taskbar", daemon=True).start()
        self._ready.wait(5)

    def set_state(self, color):
        """右下に付ける丸の色 ("#RRGGBB")。None なら消す。どのスレッドから呼んでもよい。"""
        if color != self._color:
            self._color = color
            self._post(WM_APPLY_STATE)

    def set_commands(self, commands):
        self._commands = list(commands)
        self._post(WM_REBUILD_LIST)

    def _post(self, message):
        import win32gui
        if self.hwnd:
            win32gui.PostMessage(self.hwnd, message, 0, 0)

    # ---- ここから下は専用のスレッドで動く ----

    def _run(self):
        import pythoncom
        import win32gui
        try:
            pythoncom.CoInitialize()
            self._tag_shortcuts()
            self._create_window()
            self._watch_foreground()
            self._rebuild_list()
        except Exception as e:
            self.log(f"タスクバーのボタンを作れませんでした: {e!r}")
        finally:
            self._ready.set()
        if self.hwnd:
            win32gui.PumpMessages()

    def _create_window(self):
        import win32con
        import win32gui
        from win32com.propsys import propsys, pscon

        wc = win32gui.WNDCLASS()
        wc.lpszClassName = self.window_class
        wc.hInstance = win32gui.GetModuleHandle(None)
        self._taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
        wc.lpfnWndProc = self._window_proc
        win32gui.RegisterClass(wc)
        style = win32con.WS_OVERLAPPED | win32con.WS_SYSMENU | win32con.WS_MINIMIZEBOX
        hwnd = win32gui.CreateWindowEx(win32con.WS_EX_APPWINDOW, self.window_class, self.title,
                                       style, 0, 0, 200, 100, 0, 0, wc.hInstance, None)
        # ピン留めしたショートカットと同じ ID を付けると、同じボタンにまとまる
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(self.app_id))
        store.Commit()
        for kind, size in ((win32con.ICON_SMALL, 16), (win32con.ICON_BIG, 32)):
            handle = win32gui.LoadImage(0, self.icon, win32con.IMAGE_ICON, size, size,
                                        win32con.LR_LOADFROMFILE)
            win32gui.SendMessage(hwnd, WM_SETICON, kind, handle)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
        self.hwnd = hwnd

    def _window_proc(self, hwnd, message, wparam, lparam):
        import win32gui
        try:
            if message == WM_SYSCOMMAND and (wparam & 0xFFF0) in (SC_RESTORE, SC_MAXIMIZE):
                self._restore_foreground()
                self.on_click()
                return 0
            if message == WM_CLOSE:
                self.on_close()
                return 0
            if message == WM_COMMAND_FROM_LIST:
                names = [c[0] for c in self._commands if c]
                if wparam < len(names):
                    self.on_command(names[wparam])
                return 0
            if message == WM_REBUILD_LIST:
                self._rebuild_list()
                return 0
            if message in (WM_APPLY_STATE, self._taskbar_created):
                self._apply_state()
                return 0
        except Exception as e:
            self.log(f"タスクバーの操作に失敗しました: {e!r}")
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def _apply_state(self):
        color = self._color
        if color and color not in self._icons:
            self._icons[color] = _circle_icon(color)
        _set_overlay(self.hwnd, self._icons.get(color))

    def _watch_foreground(self):
        user32 = ctypes.WinDLL("user32")
        proc_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                       wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        self._foreground_proc = proc_type(lambda hook, event, hwnd, *rest: self._remember(hwnd))
        user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                           proc_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        user32.SetWinEventHook.restype = wintypes.HANDLE
        user32.SetWinEventHook(3, 3, None, self._foreground_proc, 0, 0, 0)  # EVENT_SYSTEM_FOREGROUND
        user32.GetForegroundWindow.restype = wintypes.HWND
        self._remember(user32.GetForegroundWindow())

    def _remember(self, hwnd):
        import win32gui
        try:
            if hwnd and hwnd != self.hwnd and win32gui.GetClassName(hwnd) not in SHELL_CLASSES:
                self._previous = hwnd
        except win32gui.error:
            pass

    def _restore_foreground(self):
        """クリックでタスクバーに移った入力先を、直前のウィンドウへ戻す。"""
        import win32gui
        try:
            if self._previous and win32gui.IsWindow(self._previous) \
                    and not win32gui.IsIconic(self._previous):
                win32gui.SetForegroundWindow(self._previous)
        except win32gui.error as e:
            self.log(f"直前のウィンドウへ戻せませんでした: {e!r}")

    def _tag_shortcuts(self):
        """このツールを起動するピン留めのショートカットに、ボタンと同じ ID を付ける。"""
        import pythoncom
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell

        folder = os.path.join(os.environ["APPDATA"], "Microsoft", "Internet Explorer",
                              "Quick Launch", "User Pinned", "TaskBar")
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            if not name.lower().endswith(".lnk"):
                continue
            path = os.path.join(folder, name)
            try:
                link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                                  pythoncom.CLSCTX_INPROC_SERVER,
                                                  shell.IID_IShellLink)
                file = link.QueryInterface(pythoncom.IID_IPersistFile)
                file.Load(path, 2)  # STGM_READWRITE
                if self.launcher.lower() not in link.GetArguments().lower():
                    continue
                store = link.QueryInterface(propsys.IID_IPropertyStore)
                if store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() == self.app_id:
                    continue
                store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(self.app_id))
                store.Commit()
                file.Save(path, True)
                shell.SHChangeNotify(0x2000, 0x5, path, None)  # SHCNE_UPDATEITEM, SHCNF_PATHW
                self.log(f"ピン留めに ID を付けました: {name}")
            except pythoncom.com_error as e:
                self.log(f"ピン留めに ID を付けられませんでした: {name} {e!r}")

    def _rebuild_list(self):
        import pythoncom
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell

        def new_link():
            return pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                              pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)

        def set_value(link, key, value):
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            store.SetValue(key, propsys.PROPVARIANTType(value))
            store.Commit()

        tasks = pythoncom.CoCreateInstance(shell.CLSID_EnumerableObjectCollection, None,
                                           pythoncom.CLSCTX_INPROC_SERVER,
                                           shell.IID_IObjectCollection)
        number = 0
        for command in self._commands:
            link = new_link()
            if command is None:
                set_value(link, pscon.PKEY_AppUserModel_IsDestListSeparator, True)
            else:
                link.SetPath(sys.executable)
                arguments = f'"{os.path.abspath(__file__)}" --send {self.window_class} {number}'
                if command[0] == "restart":
                    # メニューはツールの終了後も残る。動いていなければ、代わりに起動する
                    arguments += f' "{self.launcher}"'
                link.SetArguments(arguments)
                link.SetIconLocation(self.icon, 0)
                set_value(link, pscon.PKEY_Title, command[1])
                number += 1
            tasks.AddObject(link)

        jump_list = pythoncom.CoCreateInstance(shell.CLSID_DestinationList, None,
                                               pythoncom.CLSCTX_INPROC_SERVER,
                                               shell.IID_ICustomDestinationList)
        jump_list.SetAppID(self.app_id)
        jump_list.BeginList()
        jump_list.AddUserTasks(tasks)
        jump_list.CommitList()


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--send":
        if not send_command(sys.argv[2], int(sys.argv[3])) and len(sys.argv) > 4:
            os.startfile(sys.argv[4])
