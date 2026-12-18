# Local AI PC — OpenClaw + Ollama tooling

A complete local-AI setup for a Windows 11 PC: a local LLM (Ollama) with real
tool calling, an OpenClaw agent that can operate the PC through an MCP bridge,
an Intel NPU side-task service, GPU transcription, and a boot prompt so you
choose at login whether the AI services start (useful before gaming sessions).

Everything runs locally. The only network traffic by design is web-search
queries you ask for and model downloads.

Reference hardware this was built/tested on: Intel Core Ultra 9 285K, 32 GB RAM,
NVIDIA RTX 5060 Ti 16 GB, Intel AI Boost NPU, Windows 11, 1920×1080.
Most pieces work on lesser hardware; model choice is the main constraint.


> **Want it installed for you?** [Local AI PC Premium](https://buddydingus.gumroad.com/l/ampxfg) is the one-click installer version: silent autostart, skills pack, backup script, and troubleshooting FAQ from real setup issues. $29.

---

## What's in here

| Folder | What it is |
|---|---|
| `pc-agent/pc_agent.py` | Structured PC-automation HTTP agent (port 8765). Threaded v2.1: health/power never queue behind a stuck action. |
| `mcp/pc_mcp_server.py` | MCP stdio server exposing 25 `pc_*` tools to OpenClaw, forwarding to the PC agent. |
| `harness/ollama_harness.py` | Lean Python tool-calling harness: tool subsetting (max 6), context budgeting, schema validation with bounded retries. |
| `harness/ollama_tool_call_demo.py` | Earlier 26-tool teaching demo (time, calc, web search/fetch, ClawHub vetting, PC tools, vision). |
| `npu/npu_agent.py` | Intel NPU side-task service (127.0.0.1:8766): embeddings, classification, Whisper transcription via OpenVINO. |
| `widget/ollama_widget.py` | Always-on-top desktop status widget (Ollama model/context/VRAM, NPU + PC-agent health). |
| `transcription/transcribe_gpu.py` | GPU pipeline: DeepFilterNet3 denoise (12 dB limit) + faster-whisper large-v3 with timestamps. |
| `bluestacks/adb_vision_loop.py` | Screenshot → local vision model → one JSON action loop for BlueStacks, with safety caps. |
| `audio/audio_agent.py` | Mic capture, voice/background separation, transcription, local-model reply, spoken output. |
| `openclaw/AGENTS.md` | Agent workspace instructions (tool preference, verification rules, skill-install guardrails). |
| `openclaw/openclaw.example.json` | Sanitized OpenClaw config example. **Generate your own gateway token.** |
| `openclaw/skills/android-adb/SKILL.md` | OpenClaw skill: verified-step ADB use with guardrails. |
| `autostart/ai_start_prompt.pyw` | Boot prompt: "Start AI services?" Yes / No / 60 s auto-Yes. |
| `autostart/ai_services_start.bat` | Port-checked startup sequence for all services. |
| `tools/ollama.py`, `tools/local_ai_tools.py` | Remote helpers to query Ollama / run tools from another machine on your tailnet. |

---

## Prerequisites

1. **Windows 11** (10 mostly works; NPU piece needs Intel AI Boost hardware).
2. **Python 3.11+** from python.org — check "Add python.exe to PATH".
   Verify: `python --version`
3. **Ollama** from https://ollama.com/download/windows
   Verify: `ollama --version`
4. **OpenClaw** — install per its own docs; this repo supplies config + instructions.
5. **Tailscale** (optional, only for remote access to the PC agent/Ollama from
   another device): https://tailscale.com/download
6. NVIDIA GPU + current driver for the transcription/image pieces (optional).
7. Intel AI Boost NPU for `npu_agent.py` (optional; falls back to CPU).

---

## 1. Ollama + models

```powershell
ollama pull huihui_ai/qwen3-abliterated:14b      # main text/tool model (~9.3 GB)
ollama pull huihui_ai/qwen3-vl-abliterated:8b    # vision model
ollama serve                                      # API on http://127.0.0.1:11434
```

Any tool-calling model works; swap names in the config/harness. Sizing guide
for 16 GB VRAM: 14B Q4 fits with ~32K context; 8B is faster and, measured on
function-calling benchmarks, can beat the 14B at pure tool loops.

### Normal (non-abliterated) models

The models above are abliterated builds (refusal behavior removed). If you
prefer standard, unmodified models, pull these instead — same commands, swap
the names in the config/harness:

```powershell
ollama pull qwen3:14b              # standard main text/tool model (~9.3 GB)
ollama pull qwen3:8b               # faster agent/tool-loop model (~5.2 GB)
ollama pull qwen3-vl:8b            # standard vision model (~6.2 GB)
ollama pull qwen3-embedding:0.6b   # embeddings for local memory/RAG (~639 MB)
ollama pull gpt-oss:20b            # MoE agentic model, 128K context (~14 GB)
ollama pull qwen3.5:9b             # newer multimodal model, 256K context (~6.6 GB)
```

- `qwen3:14b` — drop-in replacement for the abliterated 14B; same 40,960
  native context cap, so keep the 32,768 `num_ctx` sizing below.
- `qwen3:8b` — roughly twice as fast as the 14B and measured slightly better
  on function-calling benchmarks; good default for OpenClaw/pc-agent tool
  loops, with the 14B kept for reasoning/chat.
- `qwen3-vl:8b` — drop-in replacement for the abliterated vision model
  (screenshots, documents, the BlueStacks vision loop).
- `qwen3-embedding:0.6b` — small embedder for OpenClaw memory search/RAG;
  far stronger than the MiniLM model on the NPU service.
- `gpt-oss:20b` — mixture-of-experts (3.6B active), built for agentic tool
  calling, fast on 16 GB VRAM but tight at full context; pair with the q8_0
  KV cache below and a moderate `num_ctx`. It is a reasoning model, so first
  token is slower on hard prompts.
- `qwen3.5:9b` — newer generation, natively multimodal. Reports conflict on
  Ollama's tool-call parsing for this model: verify tool calls in the harness
  (`python ollama_harness.py "what time is it" --model qwen3.5:9b`) before
  trusting it in OpenClaw.

Note: normal models refuse some requests the abliterated builds do not. That
is the only functional difference for this setup — tool calling, context
sizing, and config are otherwise identical.

Recommended environment variables (Settings → Environment Variables, user level):

```
OLLAMA_KV_CACHE_TYPE=q8_0        # halves KV-cache memory, negligible quality loss
OLLAMA_FLASH_ATTENTION=1
OLLAMA_KEEP_ALIVE=30m            # model stays loaded 30 min; avoid -1 if you game
OLLAMA_NUM_PARALLEL=1
OLLAMA_MAX_LOADED_MODELS=2
```

Context sizing matters: Qwen3-14B caps at 40,960 tokens natively. Requesting
more (e.g. 131,072) wastes VRAM on KV cache and can spill layers to CPU,
which tanks speed. Set `num_ctx` / OpenClaw `contextWindow` to **32,768** for
the 14B. Tool-call sampling: temperature ≤ 0.4, thinking off for routine
tool steps.

Verify:
```powershell
curl http://127.0.0.1:11434/api/version
curl http://127.0.0.1:11434/api/ps
```

## 2. PC agent (structured automation, port 8765)

```powershell
copy pc-agent\pc_agent.py $HOME\pc_agent.py
python $HOME\pc_agent.py
```

Before first run, edit `ALLOWED_IPS` at the top of the file: replace
`<TAILNET_IP>` with the Tailscale IP of the machine allowed to control the PC
(or delete it to allow localhost only).

Safety design:
- Only allowlisted IPs; everything else rejected, including your home LAN.
- Structured actions only — **no arbitrary shell endpoint, no file-delete action**.
- File reads limited to your user home folder; system-critical processes
  cannot be killed; every request is logged.
- Stop any time with Ctrl+C; access ends immediately.

Verify: `curl http://127.0.0.1:8765/health`

> Never kill `python.exe` by name on this PC — that also kills the agent.
> Kill by specific PID only.

## 3. MCP bridge for OpenClaw (25 pc_* tools)

```powershell
copy mcp\pc_mcp_server.py $HOME\Downloads\pc_mcp_server.py
```

Register it in OpenClaw's MCP config as server name `pc-agent`, command
`python`, args `["C:\\Users\\<YOUR_USER>\\Downloads\\pc_mcp_server.py"]`.
It forwards to `http://127.0.0.1:8765` (override with `PC_AGENT_URL`).
Standard library only — nothing to pip install.

## 4. OpenClaw config + instructions

1. Copy `openclaw/openclaw.example.json` to `%USERPROFILE%\.openclaw\openclaw.json`
   and edit: model names, and **generate your own gateway token** (the example
   token is redacted). Keep the gateway bound to loopback, Tailscale mode off,
   unless you understand the exposure.
2. Copy `openclaw/AGENTS.md` to `%USERPROFILE%\.openclaw\workspace\AGENTS.md`.
   Key rules it encodes: prefer pc-agent MCP tools; trust tool results for
   clicks/typing/opening; verify once only for installs, file edits, deletions,
   process kills, power actions, or after an error; max 2 retries of a failed
   action; ClawHub installs only when the security scan is clean; never give
   skills credentials or payment details.
3. Optional skill: copy `openclaw/skills/android-adb/` into
   `%USERPROFILE%\.openclaw\workspace\skills\android-adb\`.
4. Start the gateway (`.openclaw\gateway.cmd` or your OpenClaw install's
   method). Fresh sessions are required for instruction changes to take effect.

## 5. Python harness (no OpenClaw needed)

```powershell
copy harness\ollama_harness.py $HOME\ollama_harness.py
python $HOME\ollama_harness.py "what time is it and what is 1234*5678"
python $HOME\ollama_harness.py "open chrome" --dry-run   # preview PC actions
python $HOME\ollama_harness.py "prompt" --model <model> --verbose
```

Standard library only. It subsets tools by keyword (max 6 per prompt), budgets
context at 80% of 40,960 tokens, caps tool results at 1,500 chars, validates
tool-call schemas in code, and retries invalid calls at most twice.
`harness/ollama_tool_call_demo.py` is the larger teaching version.

## 6. NPU side-task service (optional, Intel AI Boost)

```powershell
mkdir $HOME\npu
python -m venv $HOME\npu\venv
$HOME\npu\venv\Scripts\pip install openvino openvino-genai numpy tokenizers
copy npu\npu_agent.py $HOME\npu_agent.py
$HOME\npu\venv\Scripts\python.exe $HOME\npu_agent.py
```

Models go under `$HOME\npu\models\`:
- `all-MiniLM-L6-v2` (OpenVINO IR) — 384-dim embeddings, 128-token limit.
- `whisper-small-int8-ov` — transcription, lazy-loaded on first use.

Endpoints (binds **127.0.0.1:8766 only**, never exposed to the network):
`GET /health`, `POST /embed`, `POST /classify`, `POST /transcribe`
(WAV PCM inside your home folder, resampled to 16 kHz mono).
Verify `/health` reports the NPU device, not CPU fallback.
Ollama itself has no NPU support — the GPU is far faster for LLM inference;
the NPU is for embeddings/OCR/transcription side tasks.

## 7. Desktop widget (optional)

```powershell
copy widget\ollama_widget.py $HOME\ollama_widget.py
pythonw $HOME\ollama_widget.py
```

Always-on-top, bottom-right, draggable, right-click Refresh/Close. Polls every
5 s — note this floods an `ollama serve` console window with log lines; run
serve hidden/minimized or increase the poll interval in the script.

## 8. GPU transcription (optional, NVIDIA)

```powershell
python -m venv $HOME\imggen\venv
$HOME\imggen\venv\Scripts\pip install faster-whisper DeepFilterNet torchaudio --index-url https://download.pytorch.org/whl/cu128
copy transcription\transcribe_gpu.py $HOME\transcribe_gpu.py
$HOME\imggen\venv\Scripts\python.exe $HOME\transcribe_gpu.py <file.wav>
```

DeepFilterNet3 denoise is capped at 12 dB attenuation — full strength
suppresses the voices you want. faster-whisper large-v3, CUDA float16, VAD on.
Note: DeepFilterNet pins numpy to 1.26.4; check other tools sharing the venv.

## 9. Boot prompt instead of silent autostart

```powershell
copy autostart\ai_start_prompt.pyw $HOME\ai_start_prompt.pyw
copy autostart\ai_services_start.bat $HOME\ai_services_start.bat
```

Create a shortcut/bat in the Startup folder
(`Win+R` → `shell:startup`) that launches only the prompt:

```bat
@echo off
start "" pythonw "%USERPROFILE%\ai_start_prompt.pyw"
```

On boot you get "Start AI services?": **Yes** runs `ai_services_start.bat`
(port-checked: PC agent 8765, OpenClaw gateway 18789, NPU agent 8766,
`ollama serve` 11434, widget), **No** starts nothing (clean gaming session),
no answer in 60 s auto-Yes so unattended reboots restore access.
Remove Ollama's own Startup shortcut, or Ollama will start even on "No".
Warning: clicking No means the PC agent doesn't run, so remote access is gone
until you run `ai_services_start.bat` manually.

## 10. BlueStacks vision loop + audio agent (optional)

- `bluestacks/adb_vision_loop.py`: needs BlueStacks with ADB enabled and the
  vision model pulled. Screenshot → vision model → one JSON action
  (tap/swipe/key/text/wait/done), 25-step cap, `STOP_ADB_LOOP` file halts it.
  Built-in checks refuse reward-game automation and sensitive text entry —
  check the terms of any game before automating it.
- `audio/audio_agent.py`: needs `sounddevice` + `faster-whisper` in a venv.
  Voice enrollment is opt-in (`--enroll`); nothing is recorded without it.

## 11. Remote helpers (optional, from another tailnet machine)

`tools/ollama.py` and `tools/local_ai_tools.py` query the PC's Ollama/agent
over Tailscale. Set `OLLAMA_TAILNET_HOST` / `PC_AGENT_HOST` env vars to your
PC's tailnet address (placeholders in the files).

---

## Verification checklist

1. `curl http://127.0.0.1:11434/api/version` → Ollama answers.
2. `curl http://127.0.0.1:8765/health` → agent lists its actions.
3. `curl http://127.0.0.1:8766/health` → NPU service reports NPU device.
4. `python ollama_harness.py "what time is it"` → model calls the time tool.
5. In OpenClaw, ask it to list open windows → uses `pc_list_windows` MCP tool.
6. Reboot → boot prompt appears; Yes starts everything, No starts nothing.

## Troubleshooting

- **Model prints tool-call JSON as text instead of calling tools:** wrong model
  selected in the session, or temperature too high. Use a tool-trained model,
  temperature ≤ 0.4, fresh session.
- **Slow generation / CPU spill:** context too large for VRAM. Lower `num_ctx`
  to 32,768, enable q8_0 KV cache, check `ollama ps` for CPU/GPU split.
- **PC agent stops answering everything:** older single-threaded builds block
  behind one stuck action. This repo's threaded build keeps health/power
  responsive; if stuck, restart `pc_agent.py` (by PID, never by name).
- **Widget floods the serve console:** expected 5 s polling; hide the console
  or slow the interval.
- **OpenClaw unreachable over Tailscale:** by design — gateway is loopback-only.
- **Downloads slow:** models are 5–14 GB; at ~23 Mbps budget ~6 min/GB.

## Security notes

- Generate your own OpenClaw gateway token; never commit it. The example
  config is redacted.
- Replace every `<TAILNET_IP>` / `<YOUR_USER>` placeholder with your own values.
- Keep the PC agent allowlist tight; it can click, type, and read your home folder.
- NPU service and OpenClaw gateway bind loopback only — keep it that way.
- Local inference stays local; web-search queries and model downloads are the
  only external paths.
- Vet any third-party skill before installing; never give skills credentials,
  tokens, or payment details.

## License

Personal project — use at your own risk. No warranty.
