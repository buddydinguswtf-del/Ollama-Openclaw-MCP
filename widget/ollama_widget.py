"""Ollama Status desktop widget.

Small always-on-top tkinter window showing:
- Ollama serving/offline + version  (127.0.0.1:11434)
- Loaded model(s), context length, VRAM GB  (/api/ps)
- NPU agent health summary  (127.0.0.1:8766/health)
- PC agent listening on port 8765

Drag with left mouse. Right-click: Refresh now / Close widget.
Standard library only.
"""
import json
import socket
import threading
import tkinter as tk
import urllib.request

OLLAMA = "http://127.0.0.1:11434"
NPU = "http://127.0.0.1:8766"
REFRESH_MS = 5000


def get_json(url, timeout=2.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def port_open(port, timeout=0.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def collect():
    lines = []
    # Ollama
    try:
        ver = get_json(OLLAMA + "/api/version").get("version", "?")
        lines.append(("Ollama: serving  v%s" % ver, "#7ee787"))
        try:
            models = get_json(OLLAMA + "/api/ps").get("models", [])
        except Exception:
            models = []
        if models:
            for m in models:
                name = m.get("name", "?")
                ctx = m.get("context_length", "?")
                vram = m.get("size_vram", 0) / 1e9
                lines.append(("  %s" % name, "#e6edf3"))
                lines.append(("  ctx %s  VRAM %.1f GB" % (ctx, vram), "#9fb3c8"))
        else:
            lines.append(("  no model loaded", "#9fb3c8"))
    except Exception:
        lines.append(("Ollama: OFFLINE", "#ff7b72"))
    # NPU agent
    try:
        h = get_json(NPU + "/health")
        devs = h.get("devices") or h.get("available_devices") or []
        if isinstance(devs, dict):
            devs = list(devs.keys())
        tasks = h.get("tasks") or {}
        if isinstance(tasks, dict):
            brief = ", ".join(
                "%s:%s" % (k, ((v.get("device") or "lazy") if isinstance(v, dict) else (v or "lazy")))
                for k, v in tasks.items()
            )
        else:
            brief = ""
        lines.append(("NPU agent: up  [%s]" % ",".join(map(str, devs)), "#7ee787"))
        if brief:
            lines.append(("  " + brief, "#9fb3c8"))
    except Exception:
        lines.append(("NPU agent: offline", "#ff7b72"))
    # PC agent
    if port_open(8765):
        lines.append(("PC agent: listening :8765", "#7ee787"))
    else:
        lines.append(("PC agent: offline", "#ff7b72"))
    return lines


class Widget(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Ollama Status")
        self.configure(bg="#0d1117")
        self.attributes("-topmost", True)
        self.overrideredirect(True)
        self.resizable(False, False)
        self.label = tk.Label(
            self, text="Ollama Status\nloading...",
            bg="#0d1117", fg="#e6edf3", justify="left", anchor="nw",
            font=("Consolas", 9), padx=10, pady=8,
        )
        self.label.pack()
        # position bottom-right above taskbar
        self.update_idletasks()
        w, h = 300, 150
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry("%dx%d+%d+%d" % (w, h, sw - w - 16, sh - h - 56))
        # drag
        self._dx = self._dy = 0
        for widget in (self, self.label):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<Button-3>", self._menu)
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Refresh now", command=self.refresh)
        self.menu.add_command(label="Close widget", command=self.destroy)
        self._busy = False
        self.refresh()
        self.after(REFRESH_MS, self._tick)

    def _start_drag(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag(self, e):
        self.geometry("+%d+%d" % (e.x_root - self._dx, e.y_root - self._dy))

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def _tick(self):
        self.refresh()
        self.after(REFRESH_MS, self._tick)

    def refresh(self):
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            lines = collect()
        except Exception as exc:  # never freeze/crash the UI
            lines = [("error: %s" % exc, "#ff7b72")]
        self.after(0, self._render, lines)

    def _render(self, lines):
        self._busy = False
        text = "Ollama Status\n" + "\n".join(t for t, _ in lines)
        # single-label render; colour by overall health
        bad = any(c == "#ff7b72" for _, c in lines)
        self.label.configure(text=text, fg="#ffb4a2" if bad else "#e6edf3")
        self.update_idletasks()
        # grow height to fit content, keep top-left anchored
        need = self.label.winfo_reqheight()
        x, y = self.winfo_x(), self.winfo_y()
        self.geometry("300x%d+%d+%d" % (max(need, 60), x, y))


if __name__ == "__main__":
    Widget().mainloop()
