"""
Typsichere Windows-API-Aufrufe.

Ohne argtypes/restype behandelt ctypes jeden Rückgabewert als 32-Bit-int. Handles und
Device Contexts sind auf 64-Bit-Windows aber Zeiger und würden abgeschnitten. Deshalb
eigene DLL-Instanzen mit vollständigen Signaturen (eigene Instanzen, damit die
Einstellungen von pyautogui & Co. auf ctypes.windll unberührt bleiben).
"""

import ctypes
import time
from ctypes import wintypes
from typing import Optional, Tuple

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_dwmapi = ctypes.WinDLL("dwmapi")
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32")
_ole32 = ctypes.WinDLL("ole32")
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


def _sig(func, argtypes, restype):
    func.argtypes = argtypes
    func.restype = restype
    return func


_FindWindowW = _sig(_user32.FindWindowW, [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND)
_GetWindowRect = _sig(_user32.GetWindowRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
_GetClientRect = _sig(_user32.GetClientRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
_ClientToScreen = _sig(_user32.ClientToScreen, [wintypes.HWND, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL)
_IsWindow = _sig(_user32.IsWindow, [wintypes.HWND], wintypes.BOOL)
_GetForegroundWindow = _sig(_user32.GetForegroundWindow, [], wintypes.HWND)
_GetWindowThreadProcessId = _sig(_user32.GetWindowThreadProcessId,
                                 [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
_SetWindowPos = _sig(_user32.SetWindowPos, [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, wintypes.UINT], wintypes.BOOL)
_HWND_TOPMOST = wintypes.HWND(-1)
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
_DwmSetWindowAttribute = _sig(_dwmapi.DwmSetWindowAttribute,
                              [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], ctypes.c_long)

# 64-Bit: GetWindowLongPtrW, 32-Bit-Python kennt nur GetWindowLongW
_GetWindowLong = _sig(getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW),
                      [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t)
_SetWindowLong = _sig(getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW),
                      [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t)
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020  # Mausklicks gehen durch das Fenster hindurch
WS_EX_TOOLWINDOW = 0x00000080   # kein Eintrag in der Taskleiste / Alt+Tab
WS_EX_NOACTIVATE = 0x08000000   # nimmt dem Spiel nie den Fokus

# DWM-Fensterattribute (ab Windows 11)
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_ROUND = 2
_SetForegroundWindow = _sig(_user32.SetForegroundWindow, [wintypes.HWND], wintypes.BOOL)
_GetCursorPos = _sig(_user32.GetCursorPos, [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL)
_GetAsyncKeyState = _sig(_user32.GetAsyncKeyState, [ctypes.c_int], ctypes.c_short)
_SetCursorPos = _sig(_user32.SetCursorPos, [ctypes.c_int, ctypes.c_int], wintypes.BOOL)
_mouse_event = _sig(_user32.mouse_event,
                    [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t], None)
_GetSystemMetrics = _sig(_user32.GetSystemMetrics, [ctypes.c_int], ctypes.c_int)
_GetDC = _sig(_user32.GetDC, [wintypes.HWND], wintypes.HDC)
_ReleaseDC = _sig(_user32.ReleaseDC, [wintypes.HWND, wintypes.HDC], ctypes.c_int)
_GetPixel = _sig(_gdi32.GetPixel, [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.DWORD)
_OpenProcess = _sig(_kernel32.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
_CloseHandle = _sig(_kernel32.CloseHandle, [wintypes.HANDLE], wintypes.BOOL)
_GetProcessTimes = _sig(_kernel32.GetProcessTimes, [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4,
                        wintypes.BOOL)
_QueryFullProcessImageNameW = _sig(
    _kernel32.QueryFullProcessImageNameW,
    [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)



class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> "_GUID":
        import uuid
        raw = uuid.UUID(text).bytes_le
        return cls.from_buffer_copy(raw)


_SHGetKnownFolderPath = _sig(_shell32.SHGetKnownFolderPath,
                             [ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
                              ctypes.POINTER(ctypes.c_wchar_p)], ctypes.c_long)
_CoTaskMemFree = _sig(_ole32.CoTaskMemFree, [ctypes.c_void_p], None)
FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"

# mouse_event-Flags
MOUSE_LEFT_DOWN, MOUSE_LEFT_UP = 0x0002, 0x0004
MOUSE_RIGHT_DOWN, MOUSE_RIGHT_UP = 0x0008, 0x0010
_MOUSE_WHEEL = 0x0800
WHEEL_DELTA = 120  # Eine Raste des Mausrads

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_CLR_INVALID = 0xFFFFFFFF


def find_window(title: str) -> Optional[int]:
    return _FindWindowW(None, title) or None


def get_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    rect = wintypes.RECT()
    if not _GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def get_client_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Innenbereich eines Fensters (ohne Rahmen/Titelleiste) in Bildschirmkoordinaten: (x, y, Breite, Höhe)."""
    rect = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    if not _GetClientRect(hwnd, ctypes.byref(rect)) or not _ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    return origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top


def known_folder_path(folder_id: str) -> Optional[str]:
    """Pfad eines Windows-Ordners (z.B. FOLDERID_DOWNLOADS, auch wenn er verschoben wurde)."""
    path = ctypes.c_wchar_p()
    if _SHGetKnownFolderPath(ctypes.byref(_GUID.parse(folder_id)), 0, None, ctypes.byref(path)) != 0:
        return None
    try:
        return path.value
    finally:
        _CoTaskMemFree(path)


def set_foreground_window(hwnd: int) -> bool:
    return bool(_SetForegroundWindow(hwnd))


def window_pid(hwnd: int) -> int:
    """Prozess-ID des Fensters, 0 wenn es das Fenster nicht gibt."""
    pid = wintypes.DWORD(0)
    _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def get_cursor_pos() -> Tuple[int, int]:
    point = wintypes.POINT()
    _GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def set_cursor_pos(x: int, y: int) -> None:
    _SetCursorPos(int(x), int(y))


def mouse_button_down() -> bool:
    """Ist gerade eine Maustaste (links/rechts/Mitte) gedrückt – egal über welchem Fenster?"""
    return any(_GetAsyncKeyState(key) & 0x8000 for key in (0x01, 0x02, 0x04))


def escape_down() -> bool:
    """Ist die Escape-Taste gerade gedrückt – egal welches Fenster den Fokus hat?"""
    return bool(_GetAsyncKeyState(0x1B) & 0x8000)


def mouse_event(flags: int) -> None:
    _mouse_event(flags, 0, 0, 0, 0)


def mouse_wheel(delta: int) -> None:
    """Mausrad drehen: positiv = nach oben, negativ = nach unten (WHEEL_DELTA pro Raste)."""
    _mouse_event(_MOUSE_WHEEL, 0, 0, delta & 0xFFFFFFFF, 0)  # DWORD: negative Werte als Zweierkomplement


def is_window(hwnd: int) -> bool:
    return bool(_IsWindow(hwnd))


def get_foreground_window() -> Optional[int]:
    return _GetForegroundWindow() or None


def set_ex_style(hwnd: int, flags: int, enabled: bool = True) -> None:
    """Erweiterte Fensterstile setzen oder entfernen (z.B. WS_EX_NOACTIVATE | WS_EX_TRANSPARENT)."""
    style = _GetWindowLong(hwnd, GWL_EXSTYLE)
    _SetWindowLong(hwnd, GWL_EXSTYLE, style | flags if enabled else style & ~flags)


def raise_topmost(hwnd: int) -> bool:
    """Fenster ganz nach vorne (vor alle anderen "immer oben"-Fenster), ohne Fokus zu nehmen."""
    return bool(_SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE))


def set_dwm_attribute(hwnd: int, attribute: int, value: int) -> bool:
    """Setzt ein DWM-Fensterattribut (DWORD). False, wenn Windows es nicht kennt (z.B. Windows 10)."""
    data = wintypes.DWORD(value)
    return _DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0


_SystemParametersInfoW = _sig(_user32.SystemParametersInfoW,
                              [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT], wintypes.BOOL)
_SPI_GETWORKAREA = 0x0030


def work_area() -> Optional[Tuple[int, int, int, int]]:
    """(links, oben, rechts, unten) des Hauptbildschirms ohne Taskleiste; None bei Fehler."""
    rect = wintypes.RECT()
    if not _SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_MonitorFromPoint = _sig(_user32.MonitorFromPoint, [wintypes.POINT, wintypes.DWORD], wintypes.HANDLE)
_GetMonitorInfoW = _sig(_user32.GetMonitorInfoW, [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)], wintypes.BOOL)
_MONITOR_DEFAULTTONEAREST = 2


def monitor_work_area(x: int, y: int) -> Optional[Tuple[int, int, int, int]]:
    """(links, oben, rechts, unten) des Monitors, auf dem der Punkt liegt (sonst der nächste), ohne Taskleiste."""
    monitor = _MonitorFromPoint(wintypes.POINT(int(x), int(y)), _MONITOR_DEFAULTTONEAREST)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if not monitor or not _GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    rect = info.rcWork
    return rect.left, rect.top, rect.right, rect.bottom


def screen_size() -> Tuple[int, int]:
    """(Breite, Höhe) des Hauptbildschirms."""
    return _GetSystemMetrics(0), _GetSystemMetrics(1)   # SM_CXSCREEN, SM_CYSCREEN


def virtual_screen_rect() -> Tuple[int, int, int, int]:
    """(x, y, Breite, Höhe) des gesamten Desktops über alle Monitore."""
    return (_GetSystemMetrics(76), _GetSystemMetrics(77),   # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
            _GetSystemMetrics(78), _GetSystemMetrics(79))   # SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN


def get_pixel(x: int, y: int) -> Optional[Tuple[int, int, int]]:
    """RGB-Farbe eines Bildschirmpixels, None bei Fehler."""
    hdc = _GetDC(None)
    if not hdc:
        return None
    try:
        color = _GetPixel(hdc, int(x), int(y))
    finally:
        _ReleaseDC(None, hdc)
    if color == _CLR_INVALID:
        return None
    return color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF


def process_image_name(pid: int) -> Optional[str]:
    """Vollständiger Pfad der .exe eines Prozesses, None falls nicht abfragbar."""
    handle = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if _QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value
        return None
    finally:
        _CloseHandle(handle)  # genau einmal schließen


def process_age(pid: int) -> Optional[float]:
    """Seit wie vielen Sekunden läuft der Prozess? None falls nicht abfragbar."""
    handle = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]  # Start, Ende, Kernel, Benutzer
        if not _GetProcessTimes(handle, *map(ctypes.byref, times)):
            return None
        started = (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) / 1e7 - 11644473600  # ab 1601 → ab 1970
        return time.time() - started
    finally:
        _CloseHandle(handle)
