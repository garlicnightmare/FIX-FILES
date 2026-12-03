import base64

import ctypes

import ctypes.wintypes

import hashlib

import io

import hmac

import json

import os

import platform

import re

import socket

import subprocess

import threading

import time

import traceback

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pathlib import Path

from PIL import Image, ImageGrab

from window_selection import (
    foreground_title_matches,
    select_window_match,
)



BIND = "172.30.50.1"

PORT = 8766

ALLOWED_CLIENT = "172.30.50.10"

BLENDER = r"D:\blender\blender.exe"

KEY_PATH = Path(__file__).with_name("observer.key")

MAX_BODY = 4096

VISION_MAX_IMAGE = 480 * 1024

VISION_SESSION_SECONDS = 60

VISION_MAX_CAPTURES = 30

VISION_SESSIONS = {}

VISION_LOCK = threading.Lock()

VISION_MAX_SESSIONS = 128


def _prune_expired_vision_sessions(now=None):
    """Remove expired or malformed visual tokens; safe to call repeatedly."""
    if now is None:
        now = time.time()
    removed = 0
    with VISION_LOCK:
        for token, session in list(VISION_SESSIONS.items()):
            expires_at = (
                session.get("expires_at") if type(session) is dict else None
            )
            if type(expires_at) not in (int, float) or expires_at <= now:
                VISION_SESSIONS.pop(token, None)
                removed += 1
    return removed

MAX_SCENE = 1024 * 1024

NONCES = {}

NONCE_LOCK = threading.Lock()





def load_key():

    key = KEY_PATH.read_text(encoding="ascii").strip()

    if not re.fullmatch(r"[0-9a-f]{64}", key):

        raise RuntimeError("Observer key file is invalid")

    return bytes.fromhex(key)





KEY = load_key()





def workstation():

    return {

        "hostname": socket.gethostname(),

        "os": platform.platform(),

        "architecture": platform.machine(),

        "processor": platform.processor(),

        "python": platform.python_version(),

    }





def blender_status():

    version = None

    version_error = None

    try:

        result = subprocess.run(

            [BLENDER, "--version"], capture_output=True, text=True,

            timeout=12, check=False,

            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),

        )

        lines = (result.stdout or result.stderr).splitlines()

        version = lines[0][:200] if lines else None

        if result.returncode != 0:

            version_error = "Blender version command returned a non-zero exit code"

    except Exception as exc:

        version_error = type(exc).__name__



    running = False

    try:

        result = subprocess.run(

            ["tasklist.exe", "/FI", "IMAGENAME eq blender.exe", "/FO", "CSV", "/NH"],

            capture_output=True, text=True, timeout=5, check=False,

            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),

        )

        running = "blender.exe" in result.stdout.lower()

    except Exception:

        pass



    return {

        "installed": os.path.isfile(BLENDER),

        "executable": BLENDER,

        "version": version,

        "version_error": version_error,

        "running": running,

    }





def blender_snapshot(operation):

    request = json.dumps(

        {"operation": operation}, separators=(",", ":")

    ).encode("utf-8") + b"\n"



    chunks = bytearray()

    with socket.create_connection(("127.0.0.1", 8767), timeout=4) as conn:

        conn.settimeout(5)

        conn.sendall(request)

        while True:

            part = conn.recv(65536)

            if not part:

                break

            chunks.extend(part)

            if len(chunks) > MAX_SCENE:

                raise ValueError("Blender snapshot exceeds size limit")

            if b"\n" in chunks:

                break



    if not chunks or b"\n" not in chunks:

        raise ValueError("Incomplete Blender response")



    raw = bytes(chunks).split(b"\n", 1)[0]

    data = json.loads(raw.decode("utf-8"))

    if type(data) is not dict or set(data) != {"ok", "operation", "result"}:

        raise ValueError("Invalid Blender response")

    if data["ok"] is not True or data["operation"] != operation:

        raise ValueError("Blender bridge rejected request")



    result = data["result"]

    if type(result) is not dict or result.get("read_only") is not True:

        raise ValueError("Invalid read-only snapshot")

    if operation == "scene_snapshot":

        if result.get("schema_version") != 1:

            raise ValueError("Unsupported scene snapshot")

        if type(result.get("objects")) is not list or len(result["objects"]) > 500:

            raise ValueError("Invalid scene object list")

    elif operation == "project_snapshot":

        if result.get("schema_version") != 3:

            raise ValueError("Unsupported project snapshot")



        required = {

            "schema_version", "captured_at", "blender_version", "project",

            "scenes", "scenes_truncated", "collections",

            "collections_truncated", "materials", "materials_truncated",

            "actions", "actions_truncated", "objects", "objects_truncated",

            "summary", "read_only"

        }

        if set(result) != required:

            raise ValueError("Invalid project snapshot fields")



        project = result["project"]

        project_fields = {

            "filepath", "filename", "is_saved", "is_dirty",

            "scene_count", "collection_count", "material_count",

            "action_count", "object_count"

        }

        if type(project) is not dict or set(project) != project_fields:

            raise ValueError("Invalid project metadata")

        if type(project["filepath"]) is not str or len(project["filepath"]) > 2048:

            raise ValueError("Invalid project filepath")

        if project["filename"] is not None and (

            type(project["filename"]) is not str or len(project["filename"]) > 255

        ):

            raise ValueError("Invalid project filename")

        if type(project["is_saved"]) is not bool or type(project["is_dirty"]) is not bool:

            raise ValueError("Invalid project flags")

        for key in ("scene_count", "collection_count", "material_count",

                    "action_count", "object_count"):

            if type(project[key]) is not int or not 0 <= project[key] <= 100000:

                raise ValueError("Invalid project count")



        caps = {

            "scenes": 50, "collections": 500, "materials": 500,

            "actions": 500, "objects": 500

        }

        for key, cap in caps.items():

            if type(result[key]) is not list or len(result[key]) > cap:

                raise ValueError("Invalid project " + key)

        for key in ("scenes_truncated", "collections_truncated",

                    "materials_truncated", "actions_truncated",

                    "objects_truncated"):

            if type(result[key]) is not bool:

                raise ValueError("Invalid project truncation flag")



        scene_fields = {

            "name", "frame_current", "frame_start", "frame_end",

            "render_engine", "resolution_x", "resolution_y",

            "resolution_percentage", "camera", "active_object",

            "object_count", "objects", "objects_truncated"

        }

        for scene in result["scenes"]:

            if type(scene) is not dict or set(scene) != scene_fields:

                raise ValueError("Invalid project scene")

            if type(scene["objects"]) is not list or len(scene["objects"]) > 500:

                raise ValueError("Invalid scene object list")

            if type(scene["objects_truncated"]) is not bool:

                raise ValueError("Invalid scene truncation flag")



        collection_fields = {"name", "parent", "children", "objects", "objects_truncated"}

        for item in result["collections"]:

            if type(item) is not dict or set(item) != collection_fields:

                raise ValueError("Invalid project collection")

            if type(item["children"]) is not list or len(item["children"]) > 100:

                raise ValueError("Invalid collection children")

            if type(item["objects"]) is not list or len(item["objects"]) > 500:

                raise ValueError("Invalid collection objects")

            if type(item["objects_truncated"]) is not bool:

                raise ValueError("Invalid collection truncation flag")



        for item in result["materials"]:

            if type(item) is not dict or set(item) != {"name", "users", "use_nodes"}:

                raise ValueError("Invalid project material")

            if type(item["name"]) is not str or len(item["name"]) > 255:

                raise ValueError("Invalid material name")

            if type(item["users"]) is not int or item["users"] < 0:

                raise ValueError("Invalid material users")

            if type(item["use_nodes"]) is not bool:

                raise ValueError("Invalid material node flag")



        for item in result["actions"]:

            if type(item) is not dict or set(item) != {

                "name", "users", "layers", "slots", "keyframes",

                "keyframes_available"

            }:

                raise ValueError("Invalid project action")

            if type(item["name"]) is not str or len(item["name"]) > 255:

                raise ValueError("Invalid action name")

            for key in ("users", "layers", "slots"):

                if type(item[key]) is not int or item[key] < 0:

                    raise ValueError("Invalid action count")

            if type(item["keyframes_available"]) is not bool:

                raise ValueError("Invalid action keyframe flag")

            if item["keyframes"] is not None and (

                type(item["keyframes"]) is not int or item["keyframes"] < 0

            ):

                raise ValueError("Invalid action keyframe count")

            if item["keyframes_available"] != (item["keyframes"] is not None):

                raise ValueError("Inconsistent action keyframe metadata")



        summary_fields = {

            "scene_count", "collection_count", "material_count",

            "action_count", "object_count", "mesh_count", "armature_count",

            "camera_count", "light_count", "objects_truncated"

        }

        summary = result["summary"]

        if type(summary) is not dict or set(summary) != summary_fields:

            raise ValueError("Invalid project summary")

        for key in summary_fields - {"objects_truncated"}:

            if type(summary[key]) is not int or summary[key] < 0:

                raise ValueError("Invalid project summary count")

        if type(summary["objects_truncated"]) is not bool:

            raise ValueError("Invalid project summary flag")



        if type(result["captured_at"]) not in (int, float):

            raise ValueError("Invalid project timestamp")

        if type(result["blender_version"]) is not str or len(result["blender_version"]) > 100:

            raise ValueError("Invalid project Blender version")

    else:

        raise ValueError("Unsupported operation")

    return result







def vision_capture(session_token):
    if type(session_token) is not str or not 20 <= len(session_token) <= 200:
        raise ValueError("Invalid visual session token")

    now = time.time()
    _prune_expired_vision_sessions(now)

    with VISION_LOCK:
        session = VISION_SESSIONS.get(session_token)
        if not session or session["expires_at"] < now:
            VISION_SESSIONS.pop(session_token, None)
            raise PermissionError("Visual session expired")
        if session["captures"] >= VISION_MAX_CAPTURES:
            raise PermissionError("Visual session capture limit reached")
        if now - session["last_capture"] < 2:
            raise PermissionError("Please wait before capturing again")
        session["last_capture"] = now
        session["captures"] += 1

    # Continuous observation: capture the Windows desktop in memory.
    # This deliberately does not call or modify Blender-specific capture.
    shot = ImageGrab.grab(all_screens=True).convert("RGB")

    source_width, source_height = shot.size
    user32 = ctypes.windll.user32

    desktop_geometry = {
        "image_source_width": source_width,
        "image_source_height": source_height,
        "virtual_left": int(user32.GetSystemMetrics(76)),
        "virtual_top": int(user32.GetSystemMetrics(77)),
        "virtual_width": int(user32.GetSystemMetrics(78)),
        "virtual_height": int(user32.GetSystemMetrics(79)),
    }

    if min(
        source_width,
        source_height,
        desktop_geometry["virtual_width"],
        desktop_geometry["virtual_height"]
    ) <= 0:
        raise RuntimeError("Invalid Windows virtual-desktop geometry")

    shot.thumbnail((1280, 720), Image.Resampling.LANCZOS)

    image_width, image_height = shot.size
    desktop_geometry["image_width"] = image_width
    desktop_geometry["image_height"] = image_height
    _validate_image_geometry(desktop_geometry)

    encoded = None
    for quality in (65, 55, 45):
        buffer = io.BytesIO()
        shot.save(buffer, format="JPEG", quality=quality, optimize=True)
        candidate = buffer.getvalue()
        buffer.close()

        if len(candidate) <= VISION_MAX_IMAGE:
            encoded = candidate
            break

    if encoded is None:
        shot.thumbnail((960, 540), Image.Resampling.LANCZOS)
        image_width, image_height = shot.size
        desktop_geometry["image_width"] = image_width
        desktop_geometry["image_height"] = image_height

        buffer = io.BytesIO()
        shot.save(buffer, format="JPEG", quality=40, optimize=True)
        encoded = buffer.getvalue()
        buffer.close()

    if not encoded or len(encoded) > VISION_MAX_IMAGE:
        raise ValueError("Screenshot exceeds the in-memory image limit")

    foreground = foreground_status()

    result = {
        "image_b64": base64.b64encode(encoded).decode("ascii"),
        "media_type": "image/jpeg",
        "width": image_width,
        "height": image_height,
        "desktop_geometry": desktop_geometry,
        "window_title": foreground.get("title", ""),
        "process_name": foreground.get("process_name") or "",
        "process_id": foreground.get("pid", 0),
        "foreground_captured_at": foreground.get("captured_at", 0.0),
        "captured_at": time.time(),
    }

    del encoded, shot
    return result

def _utf16_code_units(value):
    """Return UTF-16 code units for SendInput's 16-bit Unicode scan field."""
    if type(value) is not str:
        raise ValueError("Text must be a string")
    try:
        encoded = value.encode("utf-16-le")
    except UnicodeEncodeError:
        raise ValueError("Text contains an invalid Unicode surrogate") from None
    return [
        int.from_bytes(encoded[index:index + 2], "little")
        for index in range(0, len(encoded), 2)
    ]


# Bounded desktop control tables (restored: these were deleted from the live
# file, which made launch_app / press_key / press_chord raise NameError).
_CONTROL_KEYS = {
    "ENTER": 0x0D, "ESC": 0x1B, "TAB": 0x09, "SPACE": 0x20,
    "BACKSPACE": 0x08, "DELETE": 0x2E, "UP": 0x26, "DOWN": 0x28,
    "LEFT": 0x25, "RIGHT": 0x27, "HOME": 0x24, "END": 0x23,
    "PAGEUP": 0x21, "PAGEDOWN": 0x22,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "CTRL": 0x11, "ALT": 0x12, "SHIFT": 0x10,
}
_CONTROL_APPS = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "blender": [BLENDER],
}


def _control_int(value, low, high, name):

    if type(value) is not int or not low <= value <= high:

        raise ValueError("Invalid " + name)

    return value



def foreground_status():
    """Read the current foreground window without activating or changing it."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    wintypes = ctypes.wintypes

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [
        wintypes.HWND, wintypes.LPWSTR, ctypes.c_int
    ]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    hwnd = user32.GetForegroundWindow()
    hwnd_value = int(hwnd or 0)
    title = ""
    pid = 0
    process_name = None

    if hwnd_value:
        title_length = user32.GetWindowTextLengthW(hwnd)
        if 0 < title_length <= 2048:
            title_buffer = ctypes.create_unicode_buffer(title_length + 1)
            copied = user32.GetWindowTextW(
                hwnd, title_buffer, title_length + 1
            )
            if copied > 0:
                title = title_buffer.value[:2048]

        pid_value = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_value))
        pid = int(pid_value.value)

        if pid:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
            ]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD,
                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            process = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if process:
                try:
                    image_buffer = ctypes.create_unicode_buffer(32768)
                    image_size = wintypes.DWORD(len(image_buffer))
                    if kernel32.QueryFullProcessImageNameW(
                        process, 0, image_buffer, ctypes.byref(image_size)
                    ):
                        import ntpath
                        process_name = ntpath.basename(
                            image_buffer.value
                        )[:260]
                finally:
                    kernel32.CloseHandle(process)

    return {
        "hwnd": hwnd_value,
        "title": title,
        "pid": pid,
        "process_name": process_name,
        "captured_at": time.time(),
    }

def _desktop_window(title):
    if type(title) is not str or not title.strip() or len(title) > 120:
        raise ValueError("Invalid window title")

    # use_last_error=True is required for reliable Win32 error reporting.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    wintypes = ctypes.wintypes

    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [
        wintypes.HWND, wintypes.LPWSTR, ctypes.c_int
    ]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.BOOL
    ]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetActiveWindow.argtypes = [wintypes.HWND]
    user32.SetActiveWindow.restype = wintypes.HWND
    user32.SetFocus.argtypes = [wintypes.HWND]
    user32.SetFocus.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", POINT),
        ]

    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(MSG), wintypes.HWND,
        wintypes.UINT, wintypes.UINT, wintypes.UINT
    ]
    user32.PeekMessageW.restype = wintypes.BOOL

    matches = []
    callback_errors = []

    def callback(hwnd, unused):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if 0 < length <= 512:
                buffer = ctypes.create_unicode_buffer(length + 1)
                copied = user32.GetWindowTextW(hwnd, buffer, length + 1)
                if copied > 0 and title.casefold() in buffer.value.casefold():
                    matches.append((hwnd, buffer.value))
            return True
        except Exception as exc:
            callback_errors.append(type(exc).__name__)
            return True

    callback_ref = callback_type(callback)
    if not user32.EnumWindows(callback_ref, 0):
        raise OSError("EnumWindows failed")
    if callback_errors:
        raise RuntimeError(
            "Window enumeration callback failed: " + ",".join(callback_errors)
        )
    hwnd, matched_title = select_window_match(title, matches)
    user32.ShowWindow(hwnd, 9)

    def foreground_confirmed():
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if not user32.IsWindow(hwnd):
                return False
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.05)
        return user32.GetForegroundWindow() == hwnd

    # First attempt normal Windows activation.
    ctypes.set_last_error(0)
    user32.SetForegroundWindow(hwnd)
    if foreground_confirmed():
        return {"window_title": matched_title}

    current_thread = kernel32.GetCurrentThreadId()

    # AttachThreadInput requires both threads to have message queues.
    # PeekMessageW with PM_NOREMOVE creates the caller's queue without
    # removing or dispatching any user input.
    caller_message = MSG()
    ctypes.set_last_error(0)
    user32.PeekMessageW(ctypes.byref(caller_message), None, 0, 0, 0)
    caller_queue_error = ctypes.get_last_error()

    target_pid = wintypes.DWORD(0)
    target_thread = user32.GetWindowThreadProcessId(
        hwnd, ctypes.byref(target_pid)
    )

    foreground_hwnd = user32.GetForegroundWindow()
    foreground_pid = wintypes.DWORD(0)
    foreground_thread = (
        user32.GetWindowThreadProcessId(
            foreground_hwnd, ctypes.byref(foreground_pid)
        )
        if foreground_hwnd else 0
    )

    attached_threads = []
    attach_failures = []

    try:
        for thread_id in (foreground_thread, target_thread):
            if not thread_id or thread_id == current_thread:
                continue
            if thread_id in attached_threads:
                continue

            ctypes.set_last_error(0)
            attached = user32.AttachThreadInput(
                current_thread, thread_id, True
            )
            error_code = ctypes.get_last_error()

            if attached:
                attached_threads.append(thread_id)
            else:
                attach_failures.append(
                    f"{thread_id} (Win32 error {error_code})"
                )

        if not user32.IsWindow(hwnd):
            raise RuntimeError("Target window closed during activation")

        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
        user32.SetFocus(hwnd)

        if foreground_confirmed():
            return {"window_title": matched_title}
    finally:
        for thread_id in reversed(attached_threads):
            ctypes.set_last_error(0)
            user32.AttachThreadInput(current_thread, thread_id, False)

    detail = (
        "Windows did not grant foreground activation for window: "
        + matched_title
    )
    if attach_failures:
        detail += "; input-thread attachment failures: "
        detail += ", ".join(attach_failures)
    if caller_queue_error:
        detail += (
            f"; caller message-queue initialization error "
            f"{caller_queue_error}"
        )
    raise RuntimeError(detail)
def _validate_image_geometry(geometry):

    fields = {"image_source_width", "image_source_height", "virtual_left", "virtual_top", "virtual_width", "virtual_height", "image_width", "image_height"}

    if type(geometry) is not dict or set(geometry) != fields:

        raise ValueError("Invalid screenshot desktop geometry")

    for name, value in geometry.items():

        if type(value) is not int:

            raise ValueError("Invalid screenshot desktop geometry value")

    for name in ("image_source_width", "image_source_height", "virtual_width", "virtual_height", "image_width", "image_height"):

        if not 1 <= geometry[name] <= 32768:

            raise ValueError("Invalid screenshot desktop geometry dimensions")

    if abs(geometry["virtual_left"]) > 32768 or abs(geometry["virtual_top"]) > 32768:

        raise ValueError("Invalid virtual desktop origin")





def _perform_drag(user32, start, end):
    """Perform a bounded left-button drag and always release the button."""
    start_x, start_y = start
    end_x, end_y = end
    if not user32.SetCursorPos(start_x, start_y):
        raise RuntimeError("Drag start positioning failed")
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    steps = max(
        1,
        min(32, (max(abs(end_x - start_x), abs(end_y - start_y)) + 39) // 40),
    )
    try:
        for index in range(1, steps + 1):
            x = start_x + (end_x - start_x) * index // steps
            y = start_y + (end_y - start_y) * index // steps
            if not user32.SetCursorPos(x, y):
                raise RuntimeError("Drag cursor movement failed")
            time.sleep(0.005)
    finally:
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    return steps


def _map_image_point(x, y, geometry):

    _validate_image_geometry(geometry)

    if type(x) is not int or type(y) is not int or not 0 <= x < geometry["image_width"] or not 0 <= y < geometry["image_height"]:

        raise ValueError("Screenshot coordinate is outside the captured image")

    px = geometry["virtual_left"] + round(x * geometry["virtual_width"] / geometry["image_width"])

    py = geometry["virtual_top"] + round(y * geometry["virtual_height"] / geometry["image_height"])

    if not geometry["virtual_left"] <= px < geometry["virtual_left"] + geometry["virtual_width"]:

        raise ValueError("Mapped desktop x coordinate is outside the virtual desktop")

    if not geometry["virtual_top"] <= py < geometry["virtual_top"] + geometry["virtual_height"]:

        raise ValueError("Mapped desktop y coordinate is outside the virtual desktop")

    return px, py





def desktop_control(action, args):

    if type(action) is not str or type(args) is not dict:

        raise ValueError("Invalid desktop control request")



    if action in {"click", "move", "drag", "scroll", "type_text", "press_key", "press_chord"} and "window_title" not in args:

        raise ValueError("Input actions require an explicit foreground window title")



    if action != "switch_window" and "window_title" in args:

        expected_title = args["window_title"]

        if type(expected_title) is not str or not expected_title.strip() or len(expected_title) > 120:

            raise ValueError("Invalid target window title")

        user32 = ctypes.windll.user32

        user32.GetForegroundWindow.argtypes = []

        user32.GetForegroundWindow.restype = ctypes.wintypes.HWND

        user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]

        user32.GetWindowTextLengthW.restype = ctypes.c_int

        user32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.LPWSTR, ctypes.c_int]

        user32.GetWindowTextW.restype = ctypes.c_int

        foreground = user32.GetForegroundWindow()

        length = user32.GetWindowTextLengthW(foreground)

        buffer = ctypes.create_unicode_buffer(max(1, min(length + 1, 513)))

        user32.GetWindowTextW(foreground, buffer, len(buffer))

        if not foreground_title_matches(expected_title, buffer.value):

            raise RuntimeError("Target window is not the foreground application")

        args = {key: value for key, value in args.items() if key != "window_title"}



    user32 = ctypes.windll.user32



    if action == "click":

        if set(args) - {"x", "y", "button", "desktop_geometry"} or not {"x", "y", "desktop_geometry"} <= set(args):

            raise ValueError("Invalid click fields")

        x, y = _map_image_point(args["x"], args["y"], args["desktop_geometry"])

        button = args.get("button", "left")

        if button not in ("left", "right", "middle"):

            raise ValueError("Invalid mouse button")

        if not user32.SetCursorPos(x, y):

            raise RuntimeError("Cursor positioning failed")

        down, up = {

            "left": (0x0002, 0x0004),

            "right": (0x0008, 0x0010),

            "middle": (0x0020, 0x0040),

        }[button]

        user32.mouse_event(down, 0, 0, 0, 0)

        user32.mouse_event(up, 0, 0, 0, 0)

        return {"action": action, "accepted": True, "x": x, "y": y, "button": button}



    if action == "move":

        if set(args) != {"x", "y", "desktop_geometry"}:

            raise ValueError("Invalid move fields")

        x, y = _map_image_point(args["x"], args["y"], args["desktop_geometry"])

        if not user32.SetCursorPos(x, y):

            raise RuntimeError("Cursor move failed")

        return {"action": action, "accepted": True, "x": x, "y": y}



    if action == "drag":

        if set(args) != {"start_x", "start_y", "end_x", "end_y", "desktop_geometry"}:

            raise ValueError("Invalid drag fields")

        start = _map_image_point(args["start_x"], args["start_y"], args["desktop_geometry"])

        end = _map_image_point(args["end_x"], args["end_y"], args["desktop_geometry"])

        steps = _perform_drag(user32, start, end)

        return {
            "action": action, "accepted": True,
            "start": {"x": start[0], "y": start[1]},
            "end": {"x": end[0], "y": end[1]},
            "steps": steps,
        }



    if action == "scroll":

        if set(args) != {"amount"}:

            raise ValueError("Invalid scroll fields")

        amount = _control_int(args["amount"], -10, 10, "scroll amount")

        if amount:

            user32.mouse_event(0x0800, 0, 0, amount * 120, 0)

        return {"action": action, "accepted": True, "amount": amount}



    if action == "type_text":

        if set(args) != {"text"} or type(args["text"]) is not str:

            raise ValueError("Invalid text fields")

        value = args["text"]

        if not value or len(value) > 500:

            raise ValueError("Text must contain 1-500 characters")

                # Complete Win32 INPUT layout; no clipboard access or shell interpretation.

        class MOUSEINPUT(ctypes.Structure):

            _fields_ = [

                ("dx", ctypes.c_long), ("dy", ctypes.c_long),

                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),

                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)

            ]



        class KEYBDINPUT(ctypes.Structure):

            _fields_ = [

                ("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),

                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),

                ("dwExtraInfo", ctypes.c_void_p)

            ]



        class HARDWAREINPUT(ctypes.Structure):

            _fields_ = [

                ("uMsg", ctypes.c_ulong),

                ("wParamL", ctypes.c_ushort),

                ("wParamH", ctypes.c_ushort)

            ]



        class INPUT_UNION(ctypes.Union):

            _fields_ = [

                ("mi", MOUSEINPUT),

                ("ki", KEYBDINPUT),

                ("hi", HARDWAREINPUT)

            ]



        class INPUT(ctypes.Structure):

            _fields_ = [

                ("type", ctypes.c_ulong),

                ("union", INPUT_UNION)

            ]



        user32 = ctypes.WinDLL("user32", use_last_error=True)

        user32.SendInput.argtypes = [

            ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int

        ]

        user32.SendInput.restype = ctypes.c_uint



        expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28

        actual_size = ctypes.sizeof(INPUT)

        if actual_size != expected_size:

            raise RuntimeError(

                f"Incorrect Win32 INPUT structure size: {actual_size}; "

                f"expected {expected_size}"

            )



        sent = 0

        for code in _utf16_code_units(value):

            for flags in (0x0004, 0x0004 | 0x0002):

                item = INPUT()

                item.type = 1

                item.union.ki = KEYBDINPUT(0, code, flags, 0, None)

                ctypes.set_last_error(0)

                result = user32.SendInput(

                    1, ctypes.byref(item), ctypes.sizeof(INPUT)

                )

                if result != 1:

                    error = ctypes.get_last_error()

                    raise OSError(

                        error,

                        f"SendInput rejected Unicode keyboard input "

                        f"(sent={result}, INPUT_size={actual_size})"

                    )

                sent += 1

        return {
            "action": action, "accepted": True,
            "characters": len(value),
            "code_units": len(_utf16_code_units(value)),
            "events": sent,
        }



    if action == "press_chord":

        if set(args) != {"keys"} or type(args["keys"]) is not list or not 2 <= len(args["keys"]) <= 4:

            raise ValueError("Invalid key chord fields")

        keys = args["keys"]

        if any(type(key) is not str for key in keys) or len(set(key.upper() for key in keys)) != len(keys):

            raise ValueError("Invalid key chord members")

        normalized = [key.upper() for key in keys]

        modifiers = {"CTRL", "ALT", "SHIFT"}

        if any(key not in modifiers for key in normalized[:-1]) or normalized[-1] in modifiers:

            raise ValueError("A key chord must contain modifiers followed by one key")

        if normalized[-1] not in _CONTROL_KEYS and not (len(normalized[-1]) == 1 and normalized[-1] in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):

            raise ValueError("Chord key is not permitted")

        vk = {name: code for name, code in _CONTROL_KEYS.items()}

        for key in normalized:

            code = vk.get(key)

            if code is None:

                code = ord(key) if len(key) == 1 and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" else None

            if code is None:

                raise ValueError("Chord key is not permitted")

        pressed = []

        try:

            for key in normalized:

                code = vk.get(key, ord(key) if len(key) == 1 and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" else None)

                user32.keybd_event(code, 0, 0, 0)

                pressed.append(code)

            return {"action": action, "accepted": True, "keys": normalized}

        finally:

            for code in reversed(pressed):

                user32.keybd_event(code, 0, 0x0002, 0)



    if action == "press_key":

        if set(args) != {"key"} or type(args["key"]) is not str:

            raise ValueError("Invalid key fields")

        key = args["key"].upper()

        if key not in _CONTROL_KEYS:

            raise ValueError("Key is not on the permitted key list")

        code = _CONTROL_KEYS[key]

        user32.keybd_event(code, 0, 0, 0)

        user32.keybd_event(code, 0, 0x0002, 0)

        return {"action": action, "accepted": True, "key": key}



    if action == "launch_app":

        if set(args) != {"app"} or type(args["app"]) is not str:

            raise ValueError("Invalid app fields")

        app = args["app"].lower()

        if app not in _CONTROL_APPS:

            raise ValueError("Application is not allowlisted")

        subprocess.Popen(

            _CONTROL_APPS[app],

            close_fds=True,

            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

                         | getattr(subprocess, "CREATE_NO_WINDOW", 0)

        )

        expected_title = {

            "notepad": "Notepad",

            "calculator": "Calculator",

            "explorer": "File Explorer",

            "blender": "Blender",

        }[app]

        ready_timeout = 25.0 if app == "blender" else 12.0

        deadline = time.monotonic() + ready_timeout

        last_not_ready = None

        while time.monotonic() < deadline:

            try:

                activated = _desktop_window(expected_title)

                return {

                    "action": action, "accepted": True, "app": app,

                    "window_title": activated["window_title"],

                }

            except ValueError as exc:

                last_not_ready = exc

                time.sleep(0.25)

        raise RuntimeError(

            "Application process was started, but its window did not become ready: "

            + app

        ) from last_not_ready



    if action == "switch_window":

        if set(args) != {"title"}:

            raise ValueError("Invalid window-switch fields")

        return {"action": action, "accepted": True, **_desktop_window(args["title"])}



    raise ValueError("Unsupported desktop control action")






try:
    from blender_window_capture import BlenderCaptureUnavailable
except Exception:  # non-Windows or module missing: keep the observer importable
    class BlenderCaptureUnavailable(RuntimeError):
        reason = "unavailable"


BLENDER_STALE_LIMIT_SECONDS = 120
_BLENDER_LOG_LAST = {}


def _cached_blender_result(max_age):
    """Last good Blender frame no older than max_age seconds, else None."""
    try:
        from blender_window_capture import get_cached_result
        return get_cached_result(max_age)
    except Exception:
        return None


def _note_blender_unavailable(reason, message):
    """One short log line per reason every 5 minutes, instead of a traceback each time."""
    now = time.time()
    if now - _BLENDER_LOG_LAST.get(reason, 0) < 300:
        return
    _BLENDER_LOG_LAST[reason] = now
    try:
        with open(__file__ + ".errors.log", "a", encoding="utf-8") as log:
            log.write("\n--- " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n")
            log.write("Blender unavailable (" + reason + "): " + str(message) + "\n")
    except Exception:
        pass


def blender_window_capture():
    """Capture Blender through the isolated Win32 PrintWindow helper."""
    if os.name != "nt":
        raise RuntimeError("Windows capture unavailable")

    from blender_window_capture import capture_blender_window

    result = capture_blender_window()
    if not isinstance(result, dict) or not result.get("image_b64"):
        raise RuntimeError("Stable Blender capture returned no image")

    return result


class Handler(BaseHTTPRequestHandler):

    server_version = "JARVIS-Observer/1.2"



    def log_message(self, fmt, *args):

        return



    def reply(self, code, obj):

        data = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")

        self.send_response(code)

        self.send_header("Content-Type", "application/json")

        self.send_header("Content-Length", str(len(data)))

        self.send_header("Cache-Control", "no-store")

        self.end_headers()

        self.wfile.write(data)



    def do_GET(self):
        if self.client_address[0] != ALLOWED_CLIENT:
            self.reply(403, {"error": "forbidden"})
            return
        if self.path not in ("/v1/blender/stream", "/blender/stream"):
            self.reply(404, {"error": "not_found"})
            return

        timestamp = self.headers.get("X-Jarvis-Timestamp", "")
        nonce = self.headers.get("X-Jarvis-Nonce", "")
        signature = self.headers.get("X-Jarvis-Signature", "")
        if not timestamp.isdigit() or not re.fullmatch(r"[0-9a-f]{32,128}", nonce):
            self.reply(401, {"error": "authentication"})
            return

        now = int(time.time())
        if abs(now - int(timestamp)) > 60:
            self.reply(401, {"error": "expired"})
            return

        body = b""
        signed = timestamp.encode() + b"\n" + nonce.encode() + b"\n" + body
        expected = hmac.new(KEY, signed, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            self.reply(401, {"error": "authentication"})
            return

        with NONCE_LOCK:
            for old, expiry in list(NONCES.items()):
                if expiry < now:
                    del NONCES[old]
            if nonce in NONCES:
                self.reply(409, {"error": "replay"})
                return
            if len(NONCES) >= 10000:
                self.reply(503, {"error": "nonce_capacity"})
                return
            NONCES[nonce] = now + 120

        self.close_connection = True
        try:
            self.connection.settimeout(20)
            try:
                result = blender_window_capture()
            except BlenderCaptureUnavailable as exc:
                # Tell the client exactly why, instead of dropping the connection.
                _note_blender_unavailable(exc.reason, exc)
                self.reply(503, {
                    "error": "blender_unavailable",
                    "reason": exc.reason,
                    "message": str(exc),
                })
                return
            first_frame = True
            frame_status = "live"
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.flush()

            while True:
                started = time.monotonic()
                if first_frame:
                    first_frame = False
                else:
                    try:
                        result = blender_window_capture()
                        frame_status = "live"
                    except BlenderCaptureUnavailable as exc:
                        _note_blender_unavailable(exc.reason, exc)
                        result = _cached_blender_result(BLENDER_STALE_LIMIT_SECONDS)
                        if result is None:
                            return  # too stale: close, client reconnects and gets the 503 reason
                        frame_status = "stale-" + exc.reason
                encoded = result.get("image_b64")
                if type(encoded) is not str or len(encoded) > 655360:
                    raise ValueError("Invalid Blender image encoding")
                frame = base64.b64decode(encoded, validate=True)
                if (
                    len(frame) < 4
                    or len(frame) > VISION_MAX_IMAGE
                    or not frame.startswith(b"\xff\xd8\xff")
                    or not frame.endswith(b"\xff\xd9")
                ):
                    raise ValueError("Invalid Blender JPEG frame")
                width, height = result.get("width"), result.get("height")
                if type(width) is not int or not 1 <= width <= 1600:
                    raise ValueError("Invalid Blender frame width")
                if type(height) is not int or not 1 <= height <= 1000:
                    raise ValueError("Invalid Blender frame height")

                part = (
                    b"--frame\r\nContent-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n".encode("ascii")
                    + f"X-Image-Width: {width}\r\n".encode("ascii")
                    + f"X-Image-Height: {height}\r\n".encode("ascii")
                    + f"X-Blender-Status: {frame_status}\r\n".encode("ascii")
                    + b"\r\n" + frame + b"\r\n"
                )
                self.wfile.write(part)
                self.wfile.flush()
                time.sleep(max(0, 0.5 - (time.monotonic() - started)))

        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        except Exception:
            try:
                with open(__file__ + ".errors.log", "a", encoding="utf-8") as log:
                    log.write("\n--- " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n")
                    log.write(traceback.format_exc())
            except Exception:
                pass
            return

    def do_POST(self):

        if self.client_address[0] != ALLOWED_CLIENT:

            self.reply(403, {"error": "forbidden"})

            return

        if self.path != "/v1/inspect":

            self.reply(404, {"error": "not_found"})

            return

        try:

            length = int(self.headers.get("Content-Length", "0"))

        except (ValueError, TypeError):

            self.reply(400, {"error": "bad_length"})

            return

        if length < 1 or length > MAX_BODY:

            self.reply(413, {"error": "body_size"})

            return



        body = self.rfile.read(length)

        if len(body) != length:

            self.reply(400, {"error": "incomplete_body"})

            return



        timestamp = self.headers.get("X-Jarvis-Timestamp", "")

        nonce = self.headers.get("X-Jarvis-Nonce", "")

        signature = self.headers.get("X-Jarvis-Signature", "")

        if not timestamp.isdigit() or not re.fullmatch(r"[0-9a-f]{32,128}", nonce):

            self.reply(401, {"error": "authentication"})

            return



        now = int(time.time())

        if abs(now - int(timestamp)) > 60:

            self.reply(401, {"error": "expired"})

            return



        signed = timestamp.encode() + b"\n" + nonce.encode() + b"\n" + body

        expected = hmac.new(KEY, signed, hashlib.sha256).hexdigest()

        if not hmac.compare_digest(expected, signature):

            self.reply(401, {"error": "authentication"})

            return



        with NONCE_LOCK:

            for old, expiry in list(NONCES.items()):

                if expiry < now:

                    del NONCES[old]

            if nonce in NONCES:

                self.reply(409, {"error": "replay"})

                return

            if len(NONCES) >= 10000:

                self.reply(503, {"error": "nonce_capacity"})

                return

            NONCES[nonce] = now + 120



        try:

            request = json.loads(body.decode("utf-8"))

            if type(request) is not dict:

                raise ValueError()



            operation = request.get("operation")



            if operation == "desktop_control":

                if set(request) != {"operation", "action", "args"}:

                    raise ValueError()

                result = desktop_control(request["action"], request["args"])



            elif operation == "foreground_status":

                if set(request) != {"operation"}:

                    raise ValueError()

                result = foreground_status()

            elif operation == "blender_window_capture":
                if set(request) != {"operation"}:
                    raise ValueError()
                try:
                    result = blender_window_capture()
                except BlenderCaptureUnavailable:
                    result = _cached_blender_result(10)
                    if result is None:
                        raise

            elif operation == "vision_start":

                if set(request) != {"operation"}:

                    raise ValueError()

                token = __import__("secrets").token_urlsafe(32)
                now = time.time()
                _prune_expired_vision_sessions(now)

                with VISION_LOCK:
                    if len(VISION_SESSIONS) >= VISION_MAX_SESSIONS:
                        raise RuntimeError("Visual session capacity reached")
                    VISION_SESSIONS[token] = {

                        "expires_at": now + VISION_SESSION_SECONDS,

                        "captures": 0,

                        "last_capture": 0.0,

                    }

                result = {

                    "session_token": token,

                    "expires_in": VISION_SESSION_SECONDS,

                    "screenshot_persistence": False,

                }



            elif operation == "vision_capture":

                if set(request) != {"operation", "session_token"}:

                    raise ValueError()

                result = vision_capture(request["session_token"])



            elif operation == "vision_stop":

                if set(request) != {"operation", "session_token"}:

                    raise ValueError()

                token = request["session_token"]

                if type(token) is not str:

                    raise ValueError()

                with VISION_LOCK:

                    VISION_SESSIONS.pop(token, None)

                result = {"active": False, "session_cleared": True}



            else:

                if set(request) != {"operation"}:

                    raise ValueError()

                if operation == "workstation":

                    result = workstation()

                elif operation == "blender_status":

                    result = blender_status()

                elif operation in ("blender_scene_snapshot", "blender_project_snapshot"):

                    bridge_operation = (

                        "scene_snapshot" if operation == "blender_scene_snapshot"

                        else "project_snapshot"

                    )

                    try:

                        result = blender_snapshot(bridge_operation)

                    except Exception as exc:

                        self.reply(503, {

                            "error": "scene_unavailable",

                            "detail": type(exc).__name__,

                        })

                        return

                else:

                    self.reply(400, {"error": "unsupported_operation"})

                    return

            self.reply(200, {

                "ok": True, "operation": operation, "result": result

            })

        except Exception as exc:

            try:
                if isinstance(exc, BlenderCaptureUnavailable):
                    raise LookupError("expected condition, not logged")

                with open(__file__ + ".errors.log", "a", encoding="utf-8") as log:

                    log.write("\\n--- " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\\n")

                    log.write(traceback.format_exc())

            except Exception:

                pass

            detail = type(exc).__name__ + ": " + str(exc)[:180]

            self.reply(400, {

                "error": "operation_failed",

                "detail": detail,

            })





if __name__ == "__main__":
    # BIND is the Windows side of the VM network adapter. If the adapter is not
    # up yet (boot, VM restart) retry instead of exiting and looking "unreachable".
    server = None
    attempts = 0
    while server is None:
        try:
            server = ThreadingHTTPServer((BIND, PORT), Handler)
        except OSError as exc:
            attempts += 1
            if attempts == 1 or attempts % 12 == 0:
                try:
                    with open(__file__ + ".errors.log", "a", encoding="utf-8") as log:
                        log.write("\n--- " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n")
                        log.write("Cannot bind " + BIND + ":" + str(PORT) + " yet (" + str(exc) + "); retrying every 5 s\n")
                except Exception:
                    pass
            time.sleep(5)
    server.daemon_threads = True
    server.serve_forever()
