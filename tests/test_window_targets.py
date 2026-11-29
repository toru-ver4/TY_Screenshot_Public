"""Window enumeration must not turn invisible desktop overlays into capture targets."""
from types import SimpleNamespace

from ty_screenshot.windows import monitor


def test_window_enumeration_skips_nvidia_overlay_but_keeps_real_content(monkeypatch):
    windows = {
        1: ("CEF-OSC-WIDGET", 0x8080080, 100, (0,0,3839,2160)),
        2: ("Chrome_WidgetWin_1", 0, 200, (0,0,3839,2160)),
        3: ("WorkerW", 0, 300, (0,0,3840,2160)),
        4: ("Shell_SecondaryTrayWnd", 0, 300, (0,2100,3840,2160)),
        5: ("Qt6120QWindowIcon", 0, 999, (10,10,900,600)),
        6: ("CursorOverlay", 0x20, 400, (0,0,3840,2160)),
    }
    def visible(hwnd): return True
    def iconic(hwnd): return False
    def style(hwnd, index): return windows[hwnd][1]
    def pid(hwnd, output): output._obj.value = windows[hwnd][2]
    def name(hwnd, output, count): output.value = windows[hwnd][0]
    def enum(callback, data):
        for hwnd in windows:
            callback(hwnd,data)
    def attribute(hwnd, kind, output, size):
        if kind == 14:
            output._obj.value = 0
        else:
            rect = output._obj
            rect.left,rect.top,rect.right,rect.bottom = windows[hwnd][3]
        return 0
    fake_user = SimpleNamespace(IsWindowVisible=visible, IsIconic=iconic,
        GetWindowLongPtrW=style, GetWindowThreadProcessId=pid,
        GetClassNameW=name, EnumWindows=enum)
    monkeypatch.setattr(monitor,"user32",fake_user)
    original_dll = monitor.C.WinDLL
    monkeypatch.setattr(monitor.C,"WinDLL",lambda dll:SimpleNamespace(DwmGetWindowAttribute=attribute)
                        if dll == "dwmapi" else original_dll(dll))
    # A real content window with exactly the same dimensions stays selectable;
    # excluding by size would incorrectly reject legitimate app windows.
    assert monitor.visible_windows(999) == [(2,(0,0,3839,2160))]
