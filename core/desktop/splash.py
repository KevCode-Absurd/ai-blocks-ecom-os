"""A plain Win32 window that says "Opening <brand>" a few milliseconds after the double-click (Windows only).

The real window needs .NET and WebView2, which take about half a second to load, so this one goes up first, at the
same place and size and in the same colours, and closes the moment the real window is shown. ctypes only: nothing to
import or load. Anywhere else, or if anything fails, it does nothing and the app carries on.
"""

from __future__ import annotations

import sys
import threading

WM_DESTROY, WM_PAINT, WM_CLOSE, WM_ERASEBKGND = 0x0002, 0x000F, 0x0010, 0x0014
WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
CW_USEDEFAULT = -2147483648
SW_SHOWNORMAL, SW_MAXIMIZE = 1, 3
DT_CENTER, DT_VCENTER, DT_SINGLELINE = 0x1, 0x4, 0x20


def screens() -> list[tuple[int, int, int, int]]:
    """The whole desktop (all monitors) as one rectangle in logical pixels, like the real window's coordinates."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        u = ctypes.windll.user32
        u.SetProcessDPIAware()
        hdc = u.GetDC(None)
        scale = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88) / 96.0
        u.ReleaseDC(None, hdc)
        x, y, wd, ht = (u.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        return [(int(x / scale), int(y / scale), int(wd / scale), int(ht / scale))]
    except Exception:
        return []


def _rgb(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


class Splash:
    def __init__(self, title: str, text: str, place: dict, bg: str = "#FFFFFF", fg: str = "#6B6B70", icon: str | None = None):
        self.title, self.text, self.place, self.bg, self.fg, self.icon = title, text, place, bg, fg, icon
        self.hwnd = None
        self.shown = threading.Event()
        self._thread: threading.Thread | None = None

    def open(self) -> "Splash":
        if sys.platform != "win32":
            return self
        self._thread = threading.Thread(target=self._run, name="desktop-splash", daemon=True)
        self._thread.start()
        self.shown.wait(0.5)
        return self

    def close(self) -> None:
        if self.hwnd and sys.platform == "win32":
            import ctypes
            from ctypes import wintypes as w
            ctypes.windll.user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
            ctypes.windll.user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _run(self) -> None:
        try:
            self._loop()
        except Exception:
            self.shown.set()

    def _loop(self) -> None:
        import ctypes
        from ctypes import wintypes as w
        u, g, k = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.restype = w.HWND
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        P = ctypes.POINTER
        for fn, args, res in ((u.BeginPaint, [w.HWND, ctypes.c_void_p], w.HDC), (u.EndPaint, [w.HWND, ctypes.c_void_p], w.BOOL),
                              (u.GetClientRect, [w.HWND, P(w.RECT)], w.BOOL), (u.FillRect, [w.HDC, P(w.RECT), w.HBRUSH], ctypes.c_int),
                              (u.DrawTextW, [w.HDC, w.LPCWSTR, ctypes.c_int, P(w.RECT), w.UINT], ctypes.c_int),
                              (g.SetBkMode, [w.HDC, ctypes.c_int], ctypes.c_int), (g.SetTextColor, [w.HDC, w.DWORD], w.DWORD),
                              (u.GetDC, [w.HWND], w.HDC), (u.ReleaseDC, [w.HWND, w.HDC], ctypes.c_int),
                              (g.GetDeviceCaps, [w.HDC, ctypes.c_int], ctypes.c_int), (g.DeleteObject, [w.HGDIOBJ], w.BOOL),
                              (u.ShowWindow, [w.HWND, ctypes.c_int], w.BOOL), (u.UpdateWindow, [w.HWND], w.BOOL),
                              (u.GetMessageW, [P(w.MSG), w.HWND, w.UINT, w.UINT], w.BOOL),
                              (u.TranslateMessage, [P(w.MSG)], w.BOOL), (u.DispatchMessageW, [P(w.MSG)], LRESULT),
                              (u.PostQuitMessage, [ctypes.c_int], None)):
            fn.argtypes, fn.restype = args, res
        g.CreateSolidBrush.restype = w.HBRUSH
        g.CreateFontW.restype = w.HFONT
        g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
        g.SelectObject.restype = w.HGDIOBJ
        k.GetModuleHandleW.restype = w.HMODULE
        u.SetProcessDPIAware()            # the real window does the same, so both use physical pixels alike
        hdc0 = u.GetDC(None)
        scale = g.GetDeviceCaps(hdc0, 88) / 96.0   # LOGPIXELSX
        u.ReleaseDC(None, hdc0)
        brush = g.CreateSolidBrush(_rgb(self.bg))
        font = g.CreateFontW(-int(15 * scale), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [("hdc", w.HDC), ("fErase", w.BOOL), ("rcPaint", w.RECT), ("fRestore", w.BOOL),
                        ("fIncUpdate", w.BOOL), ("rgbReserved", ctypes.c_byte * 32)]

        def proc(hwnd, msg, wp, lp):
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = u.BeginPaint(hwnd, ctypes.byref(ps))
                r = w.RECT()
                u.GetClientRect(hwnd, ctypes.byref(r))
                u.FillRect(hdc, ctypes.byref(r), brush)
                g.SetBkMode(hdc, 1)
                g.SetTextColor(hdc, _rgb(self.fg))
                old = g.SelectObject(hdc, font)
                u.DrawTextW(hdc, self.text, -1, ctypes.byref(r), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
                g.SelectObject(hdc, old)
                u.EndPaint(hwnd, ctypes.byref(ps))
                self.shown.set()
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_DESTROY:
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)   # kept alive for the window's life

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON), ("hCursor", w.HANDLE),
                        ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR),
                        ("hIconSm", w.HICON)]

        inst = k.GetModuleHandleW(None)
        icon = None
        if self.icon:
            u.LoadImageW.restype = w.HANDLE
            icon = u.LoadImageW(None, self.icon, 1, 0, 0, 0x10 | 0x40)   # IMAGE_ICON, LR_LOADFROMFILE | LR_DEFAULTSIZE
        elif getattr(sys, "frozen", False):
            u.LoadIconW.restype = w.HICON
            u.LoadIconW.argtypes = [w.HINSTANCE, w.LPVOID]
            icon = u.LoadIconW(inst, ctypes.c_void_p(1))   # the exe's own icon (PyInstaller puts it at id 1)
        u.LoadCursorW.restype = w.HANDLE
        u.LoadCursorW.argtypes = [w.HINSTANCE, w.LPVOID]
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._proc, 0, 0, inst, icon,
                         u.LoadCursorW(None, ctypes.c_void_p(32514)), brush, None, "AIBlocksSplash", icon)   # IDC_WAIT
        u.RegisterClassExW(ctypes.byref(wc))
        p = self.place or {}
        wd, ht = int(p.get("width", 1440) * scale), int(p.get("height", 900) * scale)
        if p.get("x") is not None and p.get("y") is not None:
            x, y = int(p["x"] * scale), int(p["y"] * scale)
        else:   # centred on the main screen's work area, as the real window will be
            r = w.RECT()
            u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)   # SPI_GETWORKAREA
            x, y = r.left + max(0, (r.right - r.left - wd) // 2), r.top + max(0, (r.bottom - r.top - ht) // 2)
        hwnd = u.CreateWindowExW(0, "AIBlocksSplash", self.title, WS_OVERLAPPEDWINDOW, x, y, wd, ht, None, None, inst, None)
        if not hwnd:
            self.shown.set()
            return
        self.hwnd = hwnd
        u.ShowWindow(hwnd, SW_MAXIMIZE if p.get("maximized") else SW_SHOWNORMAL)
        u.UpdateWindow(hwnd)   # paints now (WM_PAINT is sent, not queued)
        self.shown.set()
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:   # WM_CLOSE: DefWindowProc destroys, WM_DESTROY quits
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        self.hwnd = None
        g.DeleteObject(brush)
        g.DeleteObject(font)
