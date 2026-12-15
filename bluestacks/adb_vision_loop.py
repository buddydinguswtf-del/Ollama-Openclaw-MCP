#!/usr/bin/env python3
"""Screen-to-ADB loop: screenshot BlueStacks -> local vision model -> one ADB action -> repeat.

Usage:
    python adb_vision_loop.py "goal" [--max-steps 10] [--dry-run]

Safety:
- Hard cap of 25 steps.
- Create a file named STOP_ADB_LOOP in your home folder to stop the loop.
- Refuses reward/game-earning automation goals (Scrambly, Whiteout Survival
  gameplay, earning money from games) - those terms prohibit automation.
- Never types passwords, PINs, payment details, or one-time codes.
Everything runs locally: ADB to BlueStacks, Ollama on this PC.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
ADB_CANDIDATES = [
    r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
    str(HOME / r"AppData\Local\Android\Sdk\platform-tools\adb.exe"),
    "adb",
]
OLLAMA = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("VISION_MODEL", "huihui_ai/qwen3-vl-abliterated:8b")
LOG = HOME / "adb_loop.log"
SHOT = HOME / "adb_loop_screen.png"
STOP_FILE = HOME / "STOP_ADB_LOOP"

REFUSED_GOAL_PATTERNS = [
    r"scrambly",
    r"whiteout",
    r"reward\s*(objective|app|game|points?)",
    r"earn(ing)?\s+(money|cash|coins?|rewards?)\s+(from|by|playing|in)\s+games?",
    r"offer\s*wall",
    r"paid\s*to\s*play",
]
SENSITIVE_WORDS = ["password", "pin", "payment", "otp", "one-time code",
                   "verification code", "card number", "cvv"]


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_adb():
    for cand in ADB_CANDIDATES:
        try:
            r = subprocess.run([cand, "version"], capture_output=True,
                               text=True, timeout=15)
            if r.returncode == 0 and "Android Debug Bridge" in r.stdout:
                return cand
        except Exception:
            continue
    return None


def adb(adb_path, *args, timeout=30):
    r = subprocess.run([adb_path, *args], capture_output=True, text=True,
                       timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def screen_size(adb_path):
    _, out, _ = adb(adb_path, "shell", "wm", "size")
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 1920)


def screenshot(adb_path):
    adb(adb_path, "shell", "screencap", "-p", "/sdcard/adb_loop_screen.png")
    adb(adb_path, "pull", "/sdcard/adb_loop_screen.png", str(SHOT))
    return SHOT.exists() and SHOT.stat().st_size > 0


def ask_model(goal, width, height, history):
    img_b64 = base64.b64encode(SHOT.read_bytes()).decode()
    # Lean prompt: goal + schema only. Guardrails live in code, not here.
    hist = f" Done so far: {'; '.join(history)}." if history else ""
    prompt = (
        f"Android screen {width}x{height}. Goal: {goal}.{hist} "
        "Reply ONLY one JSON action: "
        '{"action":"tap","x":0,"y":0} | '
        '{"action":"swipe","x1":0,"y1":0,"x2":0,"y2":0,"duration":300} | '
        '{"action":"key","keycode":4} | {"action":"text","text":""} | '
        '{"action":"wait","seconds":2} | {"action":"done","summary":""}'
    )
    body = {
        "model": MODEL,
        "stream": False,
        "options": {"num_ctx": 16384, "temperature": 0.1},
        "messages": [{"role": "user", "content": prompt, "images": [img_b64]}],
    }
    req = urllib.request.Request(
        OLLAMA + "/api/chat", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.load(r)
    return data.get("message", {}).get("content", "")


def parse_action(raw):
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) and "action" in obj else None


def clamp(v, lo, hi):
    return max(lo, min(hi, int(v)))


def execute(adb_path, act, width, height):
    kind = act.get("action")
    if kind == "tap":
        x, y = clamp(act["x"], 0, width), clamp(act["y"], 0, height)
        adb(adb_path, "shell", "input", "tap", str(x), str(y))
        return f"tap {x},{y}"
    if kind == "swipe":
        x1, y1 = clamp(act["x1"], 0, width), clamp(act["y1"], 0, height)
        x2, y2 = clamp(act["x2"], 0, width), clamp(act["y2"], 0, height)
        dur = clamp(act.get("duration", 300), 50, 5000)
        adb(adb_path, "shell", "input", "swipe",
            str(x1), str(y1), str(x2), str(y2), str(dur))
        return f"swipe {x1},{y1}->{x2},{y2} {dur}ms"
    if kind == "key":
        code = clamp(act["keycode"], 0, 300)
        adb(adb_path, "shell", "input", "keyevent", str(code))
        return f"key {code}"
    if kind == "text":
        txt = str(act.get("text", ""))[:200]
        adb(adb_path, "shell", "input", "text", txt.replace(" ", "%s"))
        return f"text {txt!r}"
    if kind == "wait":
        secs = clamp(act.get("seconds", 2), 1, 30)
        time.sleep(secs)
        return f"wait {secs}s"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("goal")
    ap.add_argument("--max-steps", type=int, default=10)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    max_steps = max(1, min(25, args.max_steps))
    goal = args.goal

    for pat in REFUSED_GOAL_PATTERNS:
        if re.search(pat, goal, re.IGNORECASE):
            log(f"REFUSED goal (prohibited automation): {goal}")
            print("Refused: that goal involves reward/game automation that "
                  "the app's terms prohibit. No actions taken.")
            return 2
    sensitive_goal = any(w in goal.lower() for w in SENSITIVE_WORDS)

    adb_path = find_adb()
    if not adb_path:
        log("ERROR: adb not found")
        print("adb not found. Checked: " + ", ".join(ADB_CANDIDATES))
        return 1
    _, devices, _ = adb(adb_path, "devices")
    log(f"adb={adb_path} devices: {devices!r}")
    if "\tdevice" not in devices:
        print("No Android device connected via ADB. Start BlueStacks and "
              "enable ADB in its settings, then retry.")
        return 1

    width, height = screen_size(adb_path)
    log(f"START goal={goal!r} screen={width}x{height} "
        f"max_steps={max_steps} dry_run={args.dry_run}")

    history = []
    for step in range(1, max_steps + 1):
        if STOP_FILE.exists():
            log("STOP_ADB_LOOP file found; stopping.")
            break
        if not screenshot(adb_path):
            log(f"step {step}: screenshot failed")
            break
        log(f"step {step}: screenshot {SHOT} ({SHOT.stat().st_size} bytes)")
        try:
            raw = ask_model(goal, width, height, history)
        except Exception as e:
            log(f"step {step}: model error: {e}")
            break
        act = parse_action(raw)
        if act is None:
            log(f"step {step}: could not parse model reply: {raw[:300]!r}")
            break
        log(f"step {step}: model action {json.dumps(act)}")
        if act.get("action") == "done":
            log(f"DONE: {act.get('summary', '')}")
            print("Done:", act.get("summary", ""))
            return 0
        if act.get("action") == "text" and sensitive_goal:
            log("Blocked text action: goal mentions sensitive entry.")
            print("Blocked: refusing to type into a sensitive field.")
            return 2
        if args.dry_run:
            print(f"DRY-RUN step {step}: would execute {json.dumps(act)}")
            log("dry-run: not executing")
            return 0
        try:
            did = execute(adb_path, act, width, height)
        except Exception as e:
            log(f"step {step}: execute error: {e}")
            break
        if did is None:
            log(f"step {step}: unknown action {act.get('action')!r}")
            break
        history.append(did)
        log(f"step {step}: executed {did}")
        time.sleep(1.5)
    log("Loop ended (max steps, stop file, or error).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
