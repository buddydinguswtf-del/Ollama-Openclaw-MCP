#!/usr/bin/env python3
"""Talk to the user's Ollama instance over their Tailscale network.

Usage:
  ollama.py list
  ollama.py generate <model> <prompt>
  ollama.py chat <model> <message>
"""
import json
import os
import sys
import urllib.request

OLLAMA_HOST = os.environ.get("OLLAMA_TAILNET_HOST", "<TAILNET_IP>:11434")
DEFAULT_MODEL = "huihui_ai/qwen3-abliterated:14b"


def opener():
    proxy = os.environ.get("HTTPS_PROXY", "")
    tunnel = proxy.rsplit(":", 1)[0] + ":3130" if proxy else None
    handlers = [urllib.request.ProxyHandler({"http": tunnel} if tunnel else {})]
    return urllib.request.build_opener(*handlers)


def call(path, payload=None, timeout=300):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"http://{OLLAMA_HOST}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "list":
        for m in call("/api/tags", timeout=30)["models"]:
            print(m["name"])
    elif cmd == "generate" and len(sys.argv) >= 4:
        result = call("/api/generate", {
            "model": DEFAULT_MODEL if sys.argv[2]=="-" else sys.argv[2],
            "prompt": " ".join(sys.argv[3:]),
            "stream": False,
        })
        print(result.get("response", ""))
    elif cmd == "chat" and len(sys.argv) >= 4:
        result = call("/api/chat", {
            "model": DEFAULT_MODEL if sys.argv[2]=="-" else sys.argv[2],
            "messages": [{"role": "user", "content": " ".join(sys.argv[3:])}],
            "stream": False,
        })
        print(result.get("message", {}).get("content", ""))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
