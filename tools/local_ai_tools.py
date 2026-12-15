#!/usr/bin/env python3
"""Ask the user's local Ollama model a question, with real tools.

Unlike ollama_tool_call_demo.py (which runs on the PC and opens URLs in
the browser of whatever machine runs it), this bridge runs on Muse's
machine and routes the model's PC actions through pc_agent.py on the
Windows PC over Tailscale. So when the model calls open_url/open_app,
it genuinely happens on the user's PC.

Usage:
  python3 local_ai_tools.py "Open Chrome to google.com"
  python3 local_ai_tools.py --dry-run "Open Chrome to google.com"

--dry-run makes open_url/open_app report what would happen instead of
calling the PC agent (health checks still run for real).

Env overrides: OLLAMA_TAILNET_HOST (host:port), PC_AGENT_HOST (host:port),
OLLAMA_MODEL.
"""
import ast
import json
import operator
import os
import random
import sys
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

OLLAMA_HOST = os.environ.get("OLLAMA_TAILNET_HOST", "<TAILNET_IP>:11434")
PC_AGENT_HOST = os.environ.get("PC_AGENT_HOST", "<TAILNET_IP>:8765")
MODEL = os.environ.get("OLLAMA_MODEL", "huihui_ai/qwen3-abliterated:14b")
DRY_RUN = "--dry-run" in sys.argv
APPS = ["chrome", "notepad", "explorer", "calculator", "paint"]


def opener():
    proxy = os.environ.get("HTTPS_PROXY", "")
    tunnel = proxy.rsplit(":", 1)[0] + ":3130" if proxy else None
    handlers = [urllib.request.ProxyHandler({"http": tunnel} if tunnel else {})]
    return urllib.request.build_opener(*handlers)


def http_json(host, path, payload=None, timeout=300):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"http://{host}{path}", data=data,
        headers={"Content-Type": "application/json"})
    with opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read())


# ---- Tools the model can call ----

def get_current_time(timezone: str = "America/New_York") -> str:
    return datetime.now(ZoneInfo(timezone)).strftime("%A %Y-%m-%d %I:%M %p %Z")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.USub: operator.neg}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported expression")


def calculate(expression: str) -> str:
    if len(expression) > 200:
        raise ValueError("expression too long")
    return str(_eval(ast.parse(expression, mode="eval").body))


def roll_dice(sides: int = 6, count: int = 1) -> str:
    sides, count = int(sides), int(count)
    if not (2 <= sides <= 1000 and 1 <= count <= 100):
        raise ValueError("sides must be 2-1000, count 1-100")
    rolls = [random.randint(1, sides) for _ in range(count)]
    return json.dumps({"rolls": rolls, "total": sum(rolls)})


def pc_agent_health() -> str:
    result = http_json(PC_AGENT_HOST, "/health", timeout=30)
    return f"PC agent reachable: {json.dumps(result)}"


def open_url(url: str = "https://www.google.com") -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if DRY_RUN:
        return f"Would open {url} in Chrome on the user's PC (dry run)"
    result = http_json(PC_AGENT_HOST, "/open_url", {"url": url}, timeout=30)
    return result.get("result", json.dumps(result))


def open_app(name: str) -> str:
    name = name.lower().strip()
    if name not in APPS:
        raise ValueError(f"App not allowlisted: {name}. Allowed: {APPS}")
    if DRY_RUN:
        return f"Would launch {name} on the user's PC (dry run)"
    result = http_json(PC_AGENT_HOST, "/open_app", {"name": name}, timeout=30)
    return result.get("result", json.dumps(result))


FUNCTIONS = {
    "get_current_time": get_current_time,
    "calculate": calculate,
    "roll_dice": roll_dice,
    "pc_agent_health": pc_agent_health,
    "open_url": open_url,
    "open_app": open_app,
}


def _tool(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required}}}


TOOLS = [
    _tool("get_current_time", "Get the current date and time in a timezone",
          {"timezone": {"type": "string",
                        "description": "IANA timezone, e.g. America/New_York"}},
          ["timezone"]),
    _tool("calculate", "Evaluate an arithmetic expression exactly",
          {"expression": {"type": "string", "description": "e.g. 1234 * 5678"}},
          ["expression"]),
    _tool("roll_dice", "Roll dice and return the rolls and total",
          {"sides": {"type": "integer", "description": "Sides per die"},
           "count": {"type": "integer", "description": "Number of dice"}},
          ["sides", "count"]),
    _tool("pc_agent_health",
          "Check whether the PC agent on the user's Windows PC is reachable",
          {}, []),
    _tool("open_url", "Open a web page in Chrome on the user's Windows PC",
          {"url": {"type": "string",
                   "description": "URL to open, e.g. https://www.google.com"}},
          ["url"]),
    _tool("open_app", "Launch an app on the user's Windows PC",
          {"name": {"type": "string", "enum": APPS,
                    "description": "Which app to launch"}},
          ["name"]),
]


def main():
    prompt = " ".join(a for a in sys.argv[1:] if a != "--dry-run") or \
        "What time is it in New York right now, and what is 1234 * 5678?"
    messages = [
        {"role": "system",
         "content": "Use the available tools when they would help. "
                    "Never guess times, arithmetic, or random results. "
                    "Only claim you opened something if the tool result "
                    "confirms it."},
        {"role": "user", "content": prompt},
    ]
    print(f"You: {prompt}\n")
    for _ in range(5):
        reply = http_json(OLLAMA_HOST, "/api/chat", {
            "model": MODEL, "messages": messages,
            "tools": TOOLS, "stream": False})
        msg = reply["message"]
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            print(f"AI: {msg.get('content', '')}")
            return 0
        for call in calls:
            fn = call["function"]
            name, args = fn["name"], fn.get("arguments") or {}
            print(f"  -> model called {name}({args})")
            try:
                result = FUNCTIONS[name](**args)
            except Exception as e:
                result = f"Error: {e}"
            print(f"  <- tool returned: {result}")
            messages.append({"role": "tool", "tool_name": name,
                             "content": str(result)})
    print("Stopped after 5 tool rounds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
