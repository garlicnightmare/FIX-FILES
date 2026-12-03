"""Capture the Blender top-level window without activating or restoring it.

When Blender is minimized Windows cannot draw its window, so this raises
BlenderCaptureUnavailable("minimized"); callers may fall back to get_cached_result().
"""
import base64
import ctypes
from ctypes import wintypes
import io
import ntpath
import os
import threading
import time

from PIL import Image

BLENDER_EXE = r"D:\blender\blender.exe"
MAX_JPEG_BYTES = 480 * 1024
PW_RENDERFULLCONTENT = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
BI_RGB = 0
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class BlenderCaptureUnavailable(RuntimeError):
    """Blender cannot be captured right now. `reason` says why:
    not_running, minimized, no_window, blank_frame or render_failed."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


BLENDER_WINDOW_CLASS = "GHOST_WindowClass"
_LAST_GOOD = {"result": None, "at": 0.0}
_LAST_GOOD_LOCK = threading.Lock()


def _remember(result):
    with _LAST_GOOD_LOCK:
        _LAST_GOOD["result"] = result
        _LAST_GOOD["at"] = time.time()


def get_cached_result(max_age):
    """Return the last good capture if it is at most `max_age` seconds old."""
    with _LAST_GOOD_LOCK:
        result, at = _LAST_GOOD["result"], _LAST_GOOD["at"]
    if result is None or time.time() - at > max_age:
        return None
    return dict(result)


def _norm(path):
    return ntpath.normcase(ntpath.normpath(path)) if path else ""


def choose_window(candidates, target_path=None):
    """Pick the Blender window to capture from a list of top-level windows.

    Each candidate is a dict: hwnd, rect (l, t, r, b), title, class_name,
    image (full exe path, "" if Windows would not tell us), visible, minimized.
    Matching is by exe name as well as exact path, so a different install
    folder still works; if the exe path is unreadable (for example Blender is
    running elevated) Blender's own window class is used instead.
    """
    target = _norm(target_path or BLENDER_EXE)

    def is_blender(c):
        image = _norm(c.get("image", ""))
        if image:
            return image == target or ntpath.basename(image) == "blender.exe"
        return (c.get("class_name") == BLENDER_WINDOW_CLASS
                and "blender" in (c.get("title") or "").lower())

    matches = [c for c in candidates if is_blender(c)]
    if not matches:
        raise BlenderCaptureUnavailable(
            "not_running", "Blender does not appear to be running")

    def area(c):
        left, top, right, bottom = c["rect"]
        return (right - left) * (bottom - top)

    def usable(c):
        left, top, right, bottom = c["rect"]
        width, height = right - left, bottom - top
        return (c.get("visible") and not c.get("minimized")
                and 160 <= width <= 10000 and 120 <= height <= 10000)

    good = [c for c in matches if usable(c)]
    if good:
        return max(good, key=lambda c: (_norm(c.get("image", "")) == target, area(c)))
    if any(c.get("minimized") for c in matches):
        raise BlenderCaptureUnavailable(
            "minimized", "Blender is minimized, so its window cannot be captured")
    raise BlenderCaptureUnavailable(
        "no_window", "Blender is running but has no visible main window yet")


def _apis():
    user32, kernel32, gdi32 = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.gdi32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    user32.GetWindowDC.argtypes = [wintypes.HWND]
    user32.GetWindowDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    return user32, kernel32, gdi32


def _process_image(kernel32, pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return _norm(buf.value)
    finally:
        kernel32.CloseHandle(handle)


def _enumerate_windows(user32, kernel32):
    windows = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return True
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, len(class_buf))
        image = _process_image(kernel32, pid.value)
        # Only look closer at windows that could be Blender.
        if not (image.endswith("blender.exe") or class_buf.value == BLENDER_WINDOW_CLASS):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(min(max(length + 1, 2), 1024))
        user32.GetWindowTextW(hwnd, title, len(title))
        windows.append({
            "hwnd": hwnd,
            "rect": (rect.left, rect.top, rect.right, rect.bottom),
            "title": title.value or "Blender",
            "class_name": class_buf.value,
            "image": image,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "minimized": bool(user32.IsIconic(hwnd)),
        })
        return True

    user32.EnumWindows(visit, 0)
    return windows


def _find_window(user32, kernel32):
    chosen = choose_window(_enumerate_windows(user32, kernel32))
    left, top, right, bottom = chosen["rect"]
    rect = wintypes.RECT(left, top, right, bottom)
    return chosen["hwnd"], rect, chosen["title"]


def _capture(hwnd, rect, user32, gdi32):
    width, height = rect.right - rect.left, rect.bottom - rect.top
    source_dc = user32.GetWindowDC(hwnd)
    if not source_dc:
        raise RuntimeError("Could not acquire Blender window DC")
    mem_dc = gdi32.CreateCompatibleDC(source_dc)
    if not mem_dc:
        user32.ReleaseDC(hwnd, source_dc)
        raise RuntimeError("Could not create capture DC")
    info = BITMAPINFO()
    info.bmiHeader = BITMAPINFOHEADER(
        ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, BI_RGB,
        width * height * 4, 0, 0, 0, 0
    )
    bits = ctypes.c_void_p()
    bitmap = gdi32.CreateDIBSection(mem_dc, ctypes.byref(info), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
    if not bitmap or not bits.value:
        gdi32.DeleteDC(mem_dc); user32.ReleaseDC(hwnd, source_dc)
        raise RuntimeError("Could not allocate Blender capture bitmap")
    previous = gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT):
            raise BlenderCaptureUnavailable("render_failed", "Windows could not render the Blender window")
        raw = ctypes.string_at(bits.value, width * height * 4)
        return Image.frombytes("RGB", (width, height), raw, "raw", "BGRX")
    finally:
        gdi32.SelectObject(mem_dc, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, source_dc)


def capture_blender_window():
    user32, kernel32, gdi32 = _apis()
    hwnd, rect, title = _find_window(user32, kernel32)
    image = _capture(hwnd, rect, user32, gdi32)
    low, high = image.convert("L").resize((32, 32)).getextrema()
    if low == high:
        raise BlenderCaptureUnavailable(
            "blank_frame", "Blender returned a blank image (window is probably not drawing)")
    image.thumbnail((1600, 1000), Image.Resampling.LANCZOS)
    encoded = None
    for quality in (82, 72, 62, 52, 42, 32):
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=quality, optimize=True)
        candidate = out.getvalue()
        if len(candidate) <= MAX_JPEG_BYTES:
            encoded = candidate
            break
    if encoded is None:
        raise RuntimeError("Blender capture exceeds the image size limit")
    source_width = int(rect.right - rect.left)
    source_height = int(rect.bottom - rect.top)
    desktop_geometry = {
        "image_source_width": source_width,
        "image_source_height": source_height,
        "virtual_left": int(rect.left),
        "virtual_top": int(rect.top),
        "virtual_width": source_width,
        "virtual_height": source_height,
        "image_width": int(image.width),
        "image_height": int(image.height),
    }

    result = {
        "image_b64": base64.b64encode(encoded).decode("ascii"),
        "media_type": "image/jpeg",
        "width": image.width,
        "height": image.height,
        "desktop_geometry": desktop_geometry,
        "window_title": title[:300],
        "captured_at": int(time.time()),
    }
    _remember(result)
    return result
