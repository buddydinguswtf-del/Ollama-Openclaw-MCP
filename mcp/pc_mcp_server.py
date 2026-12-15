#!/usr/bin/env python3
"""MCP stdio server wrapping the local pc_agent.py HTTP actions.

OpenClaw spawns this process; it forwards tool calls to pc_agent
running on the same PC (default http://127.0.0.1:8765, override
with PC_AGENT_URL). Standard library only.
"""
import json
import os
import sys
import urllib.request

AGENT = os.environ.get("PC_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")

def S(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}

STR = {"type": "string"}
INT = {"type": "integer"}

TOOLS = [
    ("pc_health", "Check the PC agent is running and list its actions.", S({})),
    ("pc_list_windows", "List open window titles.", S({})),
    ("pc_focus_window", "Bring a window to the front by title substring.", S({"title_contains": STR}, ["title_contains"])),
    ("pc_close_window", "Close a window by title substring. Only when the user asked.", S({"title_contains": STR}, ["title_contains"])),
    ("pc_open_url", "Open a URL in the default browser.", S({"url": STR}, ["url"])),
    ("pc_open_app", "Launch an allowlisted app: chrome, edge, notepad, explorer, calculator, paint, terminal, settings, task_manager, wordpad, snipping.", S({"name": STR}, ["name"])),
    ("pc_open_path", "Open a file or folder under the user home folder.", S({"path": STR}, ["path"])),
    ("pc_click", "Click at screen coordinates. Check windows/screenshot first.", S({"x": INT, "y": INT, "button": STR, "double": {"type": "boolean"}}, ["x", "y"])),
    ("pc_mouse_move", "Move the mouse to screen coordinates.", S({"x": INT, "y": INT}, ["x", "y"])),
    ("pc_scroll", "Scroll the mouse wheel; positive up, negative down.", S({"amount": INT})),
    ("pc_type", "Type text into the focused window.", S({"text": STR}, ["text"])),
    ("pc_press_key", "Press one key, e.g. enter, tab, esc, f5.", S({"key": STR}, ["key"])),
    ("pc_hotkey", "Press a hotkey combo, e.g. ctrl+c, alt+tab, win+d.", S({"keys": STR}, ["keys"])),
    ("pc_clipboard_get", "Read the clipboard text.", S({})),
    ("pc_clipboard_set", "Set the clipboard text.", S({"text": STR}, ["text"])),
    ("pc_screenshot", "Save a screenshot PNG under Pictures/muse-screenshots; returns the path.", S({})),
    ("pc_screen_size", "Get screen resolution.", S({})),
    ("pc_system_info", "Get OS, CPU, memory and uptime info.", S({})),
    ("pc_list_processes", "List running processes.", S({})),
    ("pc_kill_process", "Kill a process by name. Only when the user asked; system processes are protected.", S({"name": STR}, ["name"])),
    ("pc_media", "Media control: play_pause, next, previous, volume_up, volume_down, mute, lock.", S({"action": STR}, ["action"])),
    ("pc_list_files", "List files in a folder under the user home folder.", S({"path": STR})),
    ("pc_read_file", "Read a text file under the user home folder.", S({"path": STR}, ["path"])),
    ("pc_write_file", "Write a text file under the user home folder.", S({"path": STR, "content": STR}, ["path", "content"])),
    ("pc_power", "Power action: shutdown, restart, sleep, cancel. Only when the user explicitly asked. Shutdown/restart delay in seconds, default 30, cancelable.", S({"action": STR, "delay_seconds": INT}, ["action"])),
]

ACTION = {
    "pc_health": None,
    "pc_list_windows": "list_windows", "pc_focus_window": "focus_window",
    "pc_close_window": "close_window", "pc_open_url": "open_url",
    "pc_open_app": "open_app", "pc_open_path": "open_path",
    "pc_click": "click", "pc_mouse_move": "mouse_move", "pc_scroll": "scroll",
    "pc_type": "type_text", "pc_press_key": "press_key", "pc_hotkey": "hotkey",
    "pc_clipboard_get": "clipboard_get", "pc_clipboard_set": "clipboard_set",
    "pc_screenshot": "screenshot", "pc_screen_size": "screen_size",
    "pc_system_info": "system_info", "pc_list_processes": "list_processes",
    "pc_kill_process": "kill_process", "pc_media": "media",
    "pc_list_files": "list_files", "pc_read_file": "read_file",
    "pc_write_file": "write_file", "pc_power": "power",
}

def call_agent(tool, args):
    action = ACTION[tool]
    if action is None:
        with urllib.request.urlopen(AGENT + "/health", timeout=10) as r:
            return r.read().decode()
    data = json.dumps(args or {}).encode()
    req = urllib.request.Request(AGENT + "/" + action, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = json.loads(e.read().decode() or "{}")
    if body.get("ok"):
        return str(body.get("result", "ok"))
    return "Error: " + str(body.get("error", "unknown error"))

def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "pc-agent", "version": "1.0.0"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": n, "description": d, "inputSchema": s} for n, d, s in TOOLS]}}
    if method == "tools/call":
        p = msg.get("params", {})
        name = p.get("name")
        if name not in ACTION:
            text, is_err = f"Unknown tool: {name}", True
        else:
            try:
                text, is_err = call_agent(name, p.get("arguments")), False
            except Exception as e:
                text, is_err = (f"Error: pc_agent unreachable at {AGENT} ({e}). "
                                "Is pc_agent.py running?"), True
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "content": [{"type": "text", "text": text}], "isError": is_err}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is not None:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle(json.loads(line))
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": str(e)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    main()
