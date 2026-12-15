#!/usr/bin/env python3
"""
Ollama tool-calling harness.

Reliability layer around a local Ollama model:
  - lean system prompt with one correct example
  - tool subsetting: only relevant tools are sent (max 6), saving context
  - context budgeting: tool results truncated, oldest turns dropped over budget
  - validation: tool name / required args / types checked in code;
    invalid calls get one short correction, max 2 retries per step

Usage:
    python ollama_harness.py "What time is it in New York, and what is 1234 * 5678?"
    python ollama_harness.py "Open Chrome" --dry-run
    python ollama_harness.py "Classify this text" --verbose

Env: OLLAMA_HOST_URL (default http://127.0.0.1:11434)
     OLLAMA_MODEL    (default huihui_ai/qwen3-abliterated:14b)
     PC_AGENT_URL    (default http://127.0.0.1:8765)
     NPU_AGENT_URL   (default http://127.0.0.1:8766)
Standard library only.
"""
import argparse
import ast
import html as html_lib
import json
import operator
import os
import random
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

OLLAMA = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "huihui_ai/qwen3-abliterated:14b")
PC_AGENT = os.environ.get("PC_AGENT_URL", "http://127.0.0.1:8765")
NPU_AGENT = os.environ.get("NPU_AGENT_URL", "http://127.0.0.1:8766")
NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "40960"))
TOKEN_BUDGET = int(NUM_CTX * 0.8)      # keep headroom for the reply
RESULT_CAP = 1500                       # chars per tool result
MAX_TOOLS = 6
MAX_ROUNDS = 8
MAX_RETRIES = 2
DRY_RUN = False
VERBOSE = False

SYSTEM = (
    "You are a helpful assistant with tools. Use a tool when the task needs "
    "current data, calculation, or an action on the PC. Report only what "
    "tool results say. Example: for 'what is 12*9' call calculate with "
    "{\"expression\": \"12*9\"}, then answer from the result."
)

# ---------------------------------------------------------------- tools ----

def _post(url, payload, timeout=60):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def get_current_time(timezone="America/New_York"):
    return datetime.now(ZoneInfo(timezone)).strftime("%A %Y-%m-%d %I:%M %p %Z")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported expression")


def calculate(expression):
    return str(_eval(ast.parse(str(expression), mode="eval").body))


def roll_dice(count=1, sides=6):
    rolls = [random.randint(1, int(sides)) for _ in range(int(count))]
    return f"rolls={rolls} total={sum(rolls)}"


def open_url(url):
    if DRY_RUN:
        return f"[dry-run] would open {url} on the PC"
    return str(_post(PC_AGENT + "/open_url", {"url": url}).get("result"))


def open_app(name):
    if DRY_RUN:
        return f"[dry-run] would open app {name} on the PC"
    return str(_post(PC_AGENT + "/open_app", {"name": name}).get("result"))


def pc_system_info():
    return str(_post(PC_AGENT + "/system_info", {}).get("result"))


def pc_list_windows():
    return str(_post(PC_AGENT + "/list_windows", {}).get("result"))


def npu_embed(text):
    r = _post(NPU_AGENT + "/embed", {"text": text})
    vec = r.get("embedding") or (r.get("embeddings") or [[]])[0]
    return f"device={r.get('device')} dim={len(vec)} first5={vec[:5]}"


def npu_classify(text, labels):
    r = _post(NPU_AGENT + "/classify", {"text": text, "labels": labels})
    return json.dumps(r)[:RESULT_CAP]


def search_web(query):
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    results = re.findall(
        r'class="result__a"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
        page, re.S)
    out = []
    for title, snippet in results[:5]:
        clean = lambda s: html_lib.unescape(re.sub(r"<[^>]+>", "", s)).strip()
        out.append(f"{clean(title)} - {clean(snippet)}")
    return "\n".join(out) or "no results"


def fetch_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", page)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()[:RESULT_CAP]


def _tool(name, desc, props, required, fn, keywords):
    return {"name": name, "fn": fn, "keywords": keywords,
            "schema": {"type": "function", "function": {
                "name": name, "description": desc,
                "parameters": {"type": "object", "properties": props,
                               "required": required}}}}


_S = {"type": "string"}
_I = {"type": "integer"}
TOOLS = [
    _tool("get_current_time", "Current date and time in a timezone",
          {"timezone": _S}, [], get_current_time,
          "time date clock today now timezone hour"),
    _tool("calculate", "Evaluate an arithmetic expression",
          {"expression": _S}, ["expression"], calculate,
          "calculate math arithmetic multiply divide add subtract sum percent * + - / ="),
    _tool("roll_dice", "Roll dice",
          {"count": _I, "sides": _I}, [], roll_dice,
          "dice roll d20 d6 random"),
    _tool("open_url", "Open a URL in Chrome on the PC",
          {"url": _S}, ["url"], open_url,
          "open url website site page chrome browser youtube google http"),
    _tool("open_app", "Open an app on the PC (chrome, notepad, explorer, calculator, paint, terminal, settings, task_manager)",
          {"name": _S}, ["name"], open_app,
          "open launch start app program notepad explorer paint terminal settings"),
    _tool("search_web", "Search the web for current information",
          {"query": _S}, ["query"], search_web,
          "search web latest news weather price who what when where find look up"),
    _tool("fetch_url", "Fetch and read a web page",
          {"url": _S}, ["url"], fetch_url,
          "fetch read page url article link http"),
    _tool("pc_system_info", "PC system info: OS, CPU count, screen, uptime",
          {}, [], pc_system_info,
          "pc system specs computer cpu os screen uptime"),
    _tool("pc_list_windows", "List open windows on the PC",
          {}, [], pc_list_windows,
          "windows open running programs list pc"),
    _tool("npu_embed", "Text embedding via the NPU service",
          {"text": _S}, ["text"], npu_embed,
          "embed embedding vector npu"),
    _tool("npu_classify", "Classify text into labels via the NPU service",
          {"text": _S, "labels": {"type": "array", "items": _S}},
          ["text", "labels"], npu_classify,
          "classify category label npu sentiment topic"),
]
BY_NAME = {t["name"]: t for t in TOOLS}

# ------------------------------------------------------- subsetting --------

def select_tools(prompt, max_tools=MAX_TOOLS):
    words = set(re.findall(r"[a-z0-9*+/=-]+", prompt.lower()))
    scored = []
    for t in TOOLS:
        kw = set(t["keywords"].split())
        score = len(words & kw)
        if re.search(r"\d\s*[-+*/x]\s*\d", prompt) and t["name"] == "calculate":
            score += 3
        if "http" in prompt and t["name"] in ("open_url", "fetch_url"):
            score += 2
        scored.append((score, t))
    scored.sort(key=lambda p: -p[0])
    chosen = [t for s, t in scored if s > 0][:max_tools]
    if not chosen:  # general question: small default set
        chosen = [BY_NAME[n] for n in ("search_web", "calculate", "get_current_time")]
    return chosen

# ------------------------------------------------------- validation --------

_TYPES = {"string": str, "integer": int, "number": (int, float),
          "boolean": bool, "array": list, "object": dict}


def validate_call(name, args):
    """Return error string, or None if the call is valid."""
    if name not in BY_NAME:
        return f"unknown tool '{name}'. Available: {', '.join(BY_NAME)}"
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    params = BY_NAME[name]["schema"]["function"]["parameters"]
    for req in params["required"]:
        if req not in args or args[req] in (None, ""):
            return f"missing required argument '{req}'"
    for key, val in args.items():
        spec = params["properties"].get(key)
        if spec and not isinstance(val, _TYPES[spec["type"]]):
            if spec["type"] == "integer" and isinstance(val, float) and val.is_integer():
                args[key] = int(val)
            elif spec["type"] == "string" and isinstance(val, (int, float)):
                args[key] = str(val)
            else:
                return f"argument '{key}' must be {spec['type']}"
    return None

# ---------------------------------------------------- context budget -------

def estimate_tokens(messages):
    return sum(len(json.dumps(m)) for m in messages) // 4


def trim_context(messages, budget=TOKEN_BUDGET):
    """Drop oldest non-system turns until under budget. Returns messages."""
    msgs = list(messages)
    while estimate_tokens(msgs) > budget and len(msgs) > 2:
        # drop the oldest assistant/tool pair after system+first user
        del msgs[2]
    return msgs

# ---------------------------------------------------------------- loop -----

def chat(model, messages, tools):
    payload = {"model": model, "messages": messages, "stream": False,
               "options": {"num_ctx": NUM_CTX}}
    if tools:
        payload["tools"] = [t["schema"] for t in tools]
    return _post(OLLAMA + "/api/chat", payload, timeout=300)["message"]


def run(prompt, model=MODEL):
    tools = select_tools(prompt)
    if VERBOSE:
        print(f"[tools] {[t['name'] for t in tools]}")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt}]
    for _round in range(MAX_ROUNDS):
        messages = trim_context(messages)
        msg = chat(model, messages, tools)
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content", "").strip()
        messages.append(msg)
        retries = 0
        for call in calls:
            fn = call.get("function", {})
            name, args = fn.get("name", ""), fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            error = validate_call(name, args)
            if error:
                retries += 1
                print(f"[invalid call] {name} {args}: {error}")
                if retries > MAX_RETRIES:
                    return f"Stopped: repeated invalid tool calls ({error})."
                messages.append({"role": "user", "content":
                    f"Invalid tool call: {error}. Retry with valid JSON, "
                    f"e.g. calculate {{\"expression\": \"12*9\"}}."})
                continue
            print(f"[tool] {name}({json.dumps(args)})")
            try:
                result = str(BY_NAME[name]["fn"](**args))
            except Exception as e:  # report plainly, let model react
                result = f"error: {e}"
            print(f"[result] {result[:200]}")
            messages.append({"role": "tool", "content": result[:RESULT_CAP]})
    return "Stopped: tool round limit reached."


def main():
    global DRY_RUN, VERBOSE
    ap = argparse.ArgumentParser(description="Ollama tool-calling harness")
    ap.add_argument("prompt")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--dry-run", action="store_true",
                    help="report PC actions without executing")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    DRY_RUN, VERBOSE = a.dry_run, a.verbose
    print(run(a.prompt, a.model))


if __name__ == "__main__":
    main()
