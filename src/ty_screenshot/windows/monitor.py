import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass

from .d3d import GUID

user32 = C.WinDLL("user32", use_last_error=True)
user32.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
user32.MonitorFromWindow.restype = W.HMONITOR
user32.MonitorFromPoint.argtypes = [W.POINT, W.DWORD]
user32.MonitorFromPoint.restype = W.HMONITOR
user32.GetAncestor.argtypes = [W.HWND, W.UINT]
user32.GetAncestor.restype = W.HWND
user32.WindowFromPoint.argtypes = [W.POINT]
user32.WindowFromPoint.restype = W.HWND
user32.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user32.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user32.SetWindowDisplayAffinity.argtypes = [W.HWND, W.DWORD]


class MonitorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT),
                ("flags", W.DWORD), ("device", W.WCHAR * 32)]


class Luid(C.Structure):
    _fields_ = [("low", W.DWORD), ("high", W.LONG)]


class Source(C.Structure):
    _fields_ = [("adapter", Luid), ("id", W.UINT), ("mode", W.UINT), ("status", W.UINT)]


class Rational(C.Structure):
    _fields_ = [("num", W.UINT), ("den", W.UINT)]


class Target(C.Structure):
    _fields_ = [("adapter", Luid), ("id", W.UINT), ("mode", W.UINT),
                ("technology", W.UINT), ("rotation", W.UINT), ("scaling", W.UINT),
                ("refresh", Rational), ("scanline", W.UINT), ("available", W.BOOL), ("status", W.UINT)]


class PathInfo(C.Structure):
    _fields_ = [("source", Source), ("target", Target), ("flags", W.UINT)]


class ModeInfo(C.Structure):
    _fields_ = [("type", W.UINT), ("id", W.UINT), ("adapter", Luid), ("data", C.c_uint64 * 6)]


class Header(C.Structure):
    _fields_ = [("type", W.UINT), ("size", W.UINT), ("adapter", Luid), ("id", W.UINT)]


class SourceName(C.Structure):
    _fields_ = [("header", Header), ("name", W.WCHAR * 32)]


class WhiteLevel(C.Structure):
    _fields_ = [("header", Header), ("raw", W.ULONG)]


class AdvancedColor(C.Structure):
    _fields_ = [("header", Header), ("flags", W.UINT), ("encoding", W.UINT), ("bits", W.UINT)]


@dataclass
class Monitor:
    handle: int
    name: str
    rect: tuple[int, int, int, int]
    white_nits: float
    hdr: bool


def _display_data(name):
    for _ in range(3):
        npath, nmode = W.UINT(), W.UINT()
        if user32.GetDisplayConfigBufferSizes(2, C.byref(npath), C.byref(nmode)):
            break
        paths, modes = (PathInfo * npath.value)(), (ModeInfo * nmode.value)()
        status = user32.QueryDisplayConfig(2, C.byref(npath), paths, C.byref(nmode), modes, None)
        if status == 122:
            continue
        if status:
            break
        for path in paths[:npath.value]:
            source = SourceName(Header(1, C.sizeof(SourceName), path.source.adapter, path.source.id))
            if user32.DisplayConfigGetDeviceInfo(C.byref(source)) or source.name != name:
                continue
            white = WhiteLevel(Header(11, C.sizeof(WhiteLevel), path.target.adapter, path.target.id))
            color = AdvancedColor(Header(9, C.sizeof(AdvancedColor), path.target.adapter, path.target.id))
            white_error = user32.DisplayConfigGetDeviceInfo(C.byref(white))
            color_error = user32.DisplayConfigGetDeviceInfo(C.byref(color))
            if white_error or color_error or not white.raw:
                raise OSError("SDR白レベルまたはHDR状態を取得できません。")
            return white.raw * .08, bool(color.flags & 2)
    raise OSError(f"表示設定を取得できません: {name}")


def monitors():
    result = []
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)

    def append(handle, dc, rect, data):
        info = MonitorInfo()
        info.size = C.sizeof(info)
        user32.GetMonitorInfoW.argtypes = [W.HMONITOR, C.POINTER(MonitorInfo)]
        if not user32.GetMonitorInfoW(handle, C.byref(info)):
            return True
        white, hdr = _display_data(info.device)
        r = info.monitor
        result.append(Monitor(handle, info.device, (r.left, r.top, r.right, r.bottom), white, hdr))
        return True

    # Exceptions cannot escape a ctypes callback; capture them explicitly.
    errors = []

    def safe_append(*args):
        try:
            return append(*args)
        except Exception as error:
            errors.append(error)
            return False

    callback = callback_type(safe_append)
    user32.EnumDisplayMonitors(None, None, callback, 0)
    if errors:
        raise errors[0]
    if not result:
        raise OSError("モニターが見つかりません。")
    return result


def monitor_for_window(hwnd):
    target = user32.MonitorFromWindow(hwnd, 2)
    available = monitors()
    return next((m for m in available if m.handle == target), available[0])


def window_at(x, y, excluded_pid):
    hwnd = user32.WindowFromPoint(W.POINT(x, y))
    hwnd = user32.GetAncestor(hwnd, 2)
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
    if not hwnd or pid.value == excluded_pid:
        return None
    rect = W.RECT()
    # Extended frame bounds avoid the invisible resize border of modern windows.
    dwm = C.WinDLL("dwmapi")
    dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
    if dwm.DwmGetWindowAttribute(hwnd, 9, C.byref(rect), C.sizeof(rect)):
        user32.GetWindowRect(hwnd, C.byref(rect))
    return hwnd, (rect.left, rect.top, rect.right, rect.bottom)


def visible_windows(excluded_pid):
    """Z-ordered hit regions gathered before displaying our capture overlay."""
    result = []
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user32.IsWindowVisible.argtypes = [W.HWND]
    user32.IsIconic.argtypes = [W.HWND]
    user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    user32.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
    user32.GetWindowLongPtrW.restype = C.c_ssize_t
    dwm = C.WinDLL("dwmapi")
    dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]

    def append(hwnd, data):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        # Click-through overlays (including accessibility/cursor overlays) are
        # visually above apps but must not win screenshot hit testing.
        if user32.GetWindowLongPtrW(hwnd,-20) & 0x20:  # WS_EX_TRANSPARENT
            return True
        pid = W.DWORD()
        user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        name = C.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, len(name))
        # NVIDIA's invisible on-screen control surface can cover almost the
        # entire monitor (3839x2160 on a 3840x2160 display). It is not a content
        # window: WGC returns black for it. Let desktop hit testing fall through
        # to the real monitor snapshot rather than recapturing this surface.
        if pid.value == excluded_pid or name.value in (
                "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                "CEF-OSC-WIDGET"):
            return True
        cloaked = W.DWORD()
        dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(cloaked), C.sizeof(cloaked))
        if cloaked.value:
            return True
        rect = W.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, 9, C.byref(rect), C.sizeof(rect)):
            user32.GetWindowRect(hwnd, C.byref(rect))
        if rect.right > rect.left and rect.bottom > rect.top:
            result.append((hwnd, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    callback = callback_type(append)
    user32.EnumWindows(callback, 0)
    return result
