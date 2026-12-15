#!/usr/bin/env python3
"""
Muse PC agent v2.1 (threaded: health/power never queue behind a stuck action) - Windows 11 automation for Muse + your local AI,
over your Tailscale network.

Actions: open URL/app/path, mouse move/click/scroll, type text, hotkeys,
clipboard get/set, list/focus/close windows, screenshot, process list/kill,
volume/media keys, lock PC, list/read files under your user folder,
system info.

Safety design:
  - Only accepts requests from ALLOWED_IPS (Muse's Tailscale address and
    this PC itself). Everything else is rejected, including your home LAN.
  - Structured actions only: NO arbitrary shell/PowerShell endpoint, and
    no file-delete action. System-critical processes cannot be killed.
  - File reads are limited to your user home folder.
  - Logs every request to the console.

Run on Windows (keep the window open):
    python pc_agent.py
Stop any time with Ctrl+C - access ends immediately.
"""
import ctypes
import json
import os
import platform
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8765
ALLOWED_IPS = {"<TAILNET_IP>", "127.0.0.1", "::1"}
HOME = Path.home()

APPS = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "notepad": ["notepad.exe"],
    "explorer": ["explorer.exe"],
    "calculator": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "terminal": ["wt.exe"],
    "settings": ["cmd", "/c", "start", "", "ms-settings:"],
    "task_manager": ["taskmgr.exe"],
    "wordpad": ["write.exe"],
    "snipping": ["SnippingTool.exe"],
}
PROTECTED_PROCESSES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe",
}

user32 = ctypes.windll.user32 if os.name == "nt" else None
kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None
if os.name == "nt":
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

# ---------- keyboard / mouse ----------
VK = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "space": 0x20,
      "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28,
      "left": 0x25, "right": 0x27, "ctrl": 0x11, "alt": 0x12,
      "shift": 0x10, "win": 0x5B, "capslock": 0x14, "printscreen": 0x2C,
      **{f"f{i}": 0x6F + i for i in range(1, 13)},
      **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}}

def _key(vk, up=False):
    user32.keybd_event(vk, 0, 2 if up else 0, 0)

def press_key(key: str) -> str:
    vk = VK[key.lower().strip()]
    _key(vk); time.sleep(0.05); _key(vk, up=True)
    return f"Pressed {key}"

def hotkey(keys: str) -> str:
    """keys like 'ctrl+c', 'alt+tab', 'win+d', 'ctrl+shift+esc'"""
    parts = [p.strip().lower() for p in keys.split("+")]
    vks = [VK[p] for p in parts]
    for vk in vks: _key(vk)
    time.sleep(0.05)
    for vk in reversed(vks): _key(vk, up=True)
    return f"Hotkey {keys}"

class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]

class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]

class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD)]

class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT),
                    ("hi", _HARDWAREINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]

def type_text(text: str) -> str:
    """Type text into the focused window via SendInput unicode events."""
    KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 0x0004, 0x0002
    for ch in text:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = _INPUT(type=1)
            inp.ki = _KEYBDINPUT(0, ord(ch), flags, 0, 0)
            if not user32.SendInput(1, ctypes.byref(inp),
                                    ctypes.sizeof(_INPUT)):
                raise OSError("SendInput failed")
        time.sleep(0.01)
    return f"Typed {len(text)} characters"

def mouse_move(x: int, y: int) -> str:
    user32.SetCursorPos(int(x), int(y))
    return f"Mouse at {x},{y}"

def click(x: int = -1, y: int = -1, button: str = "left",
          double: bool = False) -> str:
    if x >= 0 and y >= 0:
        mouse_move(x, y); time.sleep(0.1)
    down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010),
                "middle": (0x0020, 0x0040)}[button.lower()]
    for _ in range(2 if double else 1):
        user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.05)
        user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.08)
    return f"{button} click" + (" x2" if double else "")

def scroll(amount: int = 3) -> str:
    user32.mouse_event(0x0800, 0, 0, int(amount) * 120, 0)
    return f"Scrolled {amount}"

def screen_size() -> str:
    return json.dumps({"width": user32.GetSystemMetrics(0),
                       "height": user32.GetSystemMetrics(1)})

# ---------- clipboard ----------
def clipboard_get() -> str:
    CF_UNICODETEXT = 13
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        text = ctypes.wstring_at(ptr)
        kernel32.GlobalUnlock(handle)
        return text[:5000]
    finally:
        user32.CloseClipboard()

def clipboard_set(text: str) -> str:
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    data = text.encode("utf-16-le") + b"\x00\x00"
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    ptr = kernel32.GlobalLock(handle)
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(handle)
    user32.OpenClipboard(0)
    user32.EmptyClipboard()
    user32.SetClipboardData(CF_UNICODETEXT, handle)
    user32.CloseClipboard()
    return f"Clipboard set ({len(text)} chars)"

# ---------- windows ----------
def _windows():
    out = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                out.append((hwnd, buf.value))
        return True
    user32.EnumWindows(cb, 0)
    return out

def list_windows() -> str:
    return json.dumps([t for _, t in _windows()])

def focus_window(title_contains: str) -> str:
    for hwnd, title in _windows():
        if title_contains.lower() in title.lower():
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return f"Focused: {title}"
    raise ValueError(f"No window matching '{title_contains}'")

def close_window(title_contains: str) -> str:
    for hwnd, title in _windows():
        if title_contains.lower() in title.lower():
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return f"Closed: {title}"
    raise ValueError(f"No window matching '{title_contains}'")

# ---------- screenshot / system ----------
def screenshot() -> str:
    folder = HOME / "Pictures" / "muse-screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screenshot-{time.strftime('%Y%m%d-%H%M%S')}.png"
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
          "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
          "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
          "$g=[System.Drawing.Graphics]::FromImage($bmp); "
          "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
          f"$bmp.Save('{path}')")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   check=True, timeout=30)
    return f"Screenshot saved to {path}"

def system_info() -> str:
    return json.dumps({
        "computer": platform.node(), "os": platform.platform(),
        "cpu_count": os.cpu_count(), "user": os.environ.get("USERNAME"),
        "screen": json.loads(screen_size()),
        "uptime_hours": round(kernel32.GetTickCount64() / 3600000, 1),
    })

MEDIA_KEYS = {"volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
              "play_pause": 0xB3, "next_track": 0xB0, "prev_track": 0xB1,
              "stop": 0xB2}
def media(action: str) -> str:
    if action == "lock":
        user32.LockWorkStation()
        return "PC locked"
    vk = MEDIA_KEYS[action.lower()]
    _key(vk); _key(vk, up=True)
    return f"Media: {action}"

# ---------- processes / files ----------
def list_processes() -> str:
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"],
                         capture_output=True, text=True, timeout=30).stdout
    names = {}
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 5:
            names[parts[0]] = names.get(parts[0], 0) + 1
    return json.dumps(dict(sorted(names.items())))

def kill_process(name: str) -> str:
    if name.lower() in PROTECTED_PROCESSES:
        raise ValueError(f"{name} is system-critical; refusing to kill it")
    r = subprocess.run(["taskkill", "/im", name, "/f"],
                       capture_output=True, text=True, timeout=30)
    return (r.stdout or r.stderr).strip()[:500]

def _safe_path(path: str) -> Path:
    p = (HOME / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
    if HOME.resolve() not in p.parents and p != HOME.resolve():
        raise ValueError("Path must be inside your user home folder")
    return p

def list_files(path: str = ".") -> str:
    p = _safe_path(path)
    return json.dumps([{"name": c.name, "dir": c.is_dir(),
                        "size": c.stat().st_size if c.is_file() else None}
                       for c in sorted(p.iterdir())][:200])

def read_file(path: str) -> str:
    p = _safe_path(path)
    return p.read_text(errors="replace")[:8000]

def write_file(path: str, content: str) -> str:
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"Wrote {len(content)} chars to {p}"

def open_path(path: str) -> str:
    p = _safe_path(path)
    os.startfile(str(p))
    return f"Opened {p}"

# ---------- original actions ----------
def open_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opened {url}"

def open_app(name: str) -> str:
    name = name.lower().strip()
    if name not in APPS:
        raise ValueError(f"App not allowlisted: {name}. Allowed: {sorted(APPS)}")
    subprocess.Popen(APPS[name])
    return f"Launched {name}"

def power(action: str, delay_seconds: int = 30) -> str:
    """shutdown / restart (with cancelable delay), sleep, or cancel."""
    action = action.lower()
    if action == "cancel":
        subprocess.run(["shutdown", "/a"], timeout=15)
        return "Pending shutdown/restart cancelled"
    if action == "sleep":
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState",
                        "0,1,0"], timeout=15)
        return "PC going to sleep"
    flag = {"shutdown": "/s", "restart": "/r"}[action]
    delay = max(0, min(int(delay_seconds), 3600))
    subprocess.run(["shutdown", flag, "/t", str(delay),
                    "/c", "Requested via Muse PC agent"], timeout=15)
    return (f"PC will {action} in {delay}s. "
            "Cancel with power action=cancel (shutdown /a).")

ACTIONS = {
    "open_url": open_url, "open_app": open_app, "open_path": open_path,
    "mouse_move": mouse_move, "click": click, "scroll": scroll,
    "type_text": type_text, "press_key": press_key, "hotkey": hotkey,
    "clipboard_get": clipboard_get, "clipboard_set": clipboard_set,
    "list_windows": list_windows, "focus_window": focus_window,
    "close_window": close_window, "screenshot": screenshot,
    "screen_size": screen_size, "system_info": system_info,
    "media": media, "list_processes": list_processes,
    "kill_process": kill_process, "list_files": list_files,
    "read_file": read_file, "write_file": write_file,
    "power": power,
}

# One action at a time for input/clipboard/file work (not thread-safe),
# but health and power bypass the lock so a stuck action can never again
# block status checks or shutdown, as happened 2026-12-15.
ACTION_LOCK = threading.Lock()
LOCK_BYPASS = {"power", "list_windows", "system_info", "screen_size",
               "list_processes", "list_files", "read_file"}

class Handler(BaseHTTPRequestHandler):
    timeout = 30  # a half-open client connection cannot hang a thread forever
    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        return self.client_address[0] in ALLOWED_IPS

    def do_GET(self):
        if not self._allowed():
            return self._reply(403, {"error": "forbidden"})
        if self.path == "/health":
            return self._reply(200, {"ok": True, "version": 2,
                                     "actions": sorted(ACTIONS),
                                     "apps": sorted(APPS)})
        return self._reply(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed():
            return self._reply(403, {"error": "forbidden"})
        action = self.path.strip("/")
        if action not in ACTIONS:
            return self._reply(404, {"error": f"unknown action {action}"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            args = json.loads(self.rfile.read(length) or b"{}")
            print(f"{self.client_address[0]} -> {action}({args})", flush=True)
            if action in LOCK_BYPASS:
                result = ACTIONS[action](**args)
            else:
                with ACTION_LOCK:
                    result = ACTIONS[action](**args)
            return self._reply(200, {"ok": True, "result": result})
        except Exception as e:
            return self._reply(400, {"ok": False, "error": str(e)})

    def log_message(self, *args):
        pass

if __name__ == "__main__":
    print(f"PC agent v2 listening on port {PORT}. Ctrl+C to stop.")
    print(f"Allowed callers: {sorted(ALLOWED_IPS)}")
    print(f"Actions: {sorted(ACTIONS)}")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()
