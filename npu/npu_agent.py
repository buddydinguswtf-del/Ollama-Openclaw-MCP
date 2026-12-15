#!/usr/bin/env python3
"""NPU side-task service: embeddings, classification, transcription via OpenVINO.
Binds 127.0.0.1:8766. Tries Intel NPU first, falls back to CPU, reports device used.
Start: C:\\Users\\<YOUR_USER>\\npu\\venv\\Scripts\\python.exe C:\\Users\\<YOUR_USER>\\npu_agent.py
"""
import argparse, json, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import openvino as ov

HOME = Path.home()
MODELS = HOME / "npu" / "models"
EMBED_DIR = MODELS / "all-MiniLM-L6-v2"
SEQ = 128
core = ov.Core()
state = {
    "embed": {"status": "not_loaded", "device": None, "model": "sentence-transformers/all-MiniLM-L6-v2"},
    "transcribe": {"status": "not_loaded", "device": None, "model": None},
}
_lock = threading.Lock()
_embed = {}
_whisper = {}

def _whisper_dir():
    for d in sorted(MODELS.glob("whisper-*")):
        if d.is_dir():
            return d
    return None

def load_embed():
    with _lock:
        if _embed:
            return _embed
        from tokenizers import Tokenizer
        tok = Tokenizer.from_file(str(EMBED_DIR / "tokenizer.json"))
        tok.enable_truncation(max_length=SEQ)
        tok.enable_padding(length=SEQ, pad_id=0, pad_token="[PAD]")
        xml = EMBED_DIR / "openvino" / "openvino_model.xml"
        errors = {}
        compiled = device = None
        for dev in ("NPU", "CPU"):
            if dev not in core.available_devices:
                errors[dev] = "device not available"; continue
            try:
                model = core.read_model(str(xml))
                shapes = {i.get_any_name(): ov.PartialShape([1, SEQ]) for i in model.inputs}
                model.reshape(shapes)
                compiled = core.compile_model(model, dev)
                device = dev; break
            except Exception as e:
                errors[dev] = repr(e)[:300]
        if compiled is None:
            state["embed"].update(status="error", errors=errors)
            raise RuntimeError(f"embed load failed: {errors}")
        _embed.update(tok=tok, compiled=compiled, device=device,
                      inputs=[i.get_any_name() for i in compiled.inputs])
        state["embed"].update(status="ready", device=device, errors=errors)
        return _embed

def embed_texts(texts):
    e = load_embed()
    out = []
    for text in texts:
        enc = e["tok"].encode(text)
        feed = {}
        for name in e["inputs"]:
            if name == "input_ids":
                feed[name] = np.array([enc.ids], dtype=np.int64)
            elif name == "attention_mask":
                feed[name] = np.array([enc.attention_mask], dtype=np.int64)
            elif name == "token_type_ids":
                feed[name] = np.array([enc.type_ids], dtype=np.int64)
        result = e["compiled"](feed)
        hidden = list(result.values())[0][0]  # [seq, dim]
        mask = np.array(enc.attention_mask, dtype=np.float32)[:, None]
        vec = (hidden * mask).sum(0) / max(mask.sum(), 1.0)
        vec = vec / (np.linalg.norm(vec) + 1e-9)
        out.append(vec.astype(np.float32))
    return out

def load_whisper():
    with _lock:
        if _whisper:
            return _whisper
        import openvino_genai as ov_genai
        d = _whisper_dir()
        if d is None:
            state["transcribe"].update(status="error", error="no whisper model downloaded")
            raise RuntimeError("no whisper model downloaded")
        errors = {}
        for dev in ("NPU", "CPU"):
            if dev not in core.available_devices:
                errors[dev] = "device not available"; continue
            try:
                pipe = ov_genai.WhisperPipeline(str(d), dev)
                _whisper.update(pipe=pipe, device=dev)
                state["transcribe"].update(status="ready", device=dev,
                                            model=f"OpenVINO/{d.name}", errors=errors)
                return _whisper
            except Exception as e:
                errors[dev] = repr(e)[:300]
        state["transcribe"].update(status="error", model=f"OpenVINO/{d.name}", errors=errors)
        raise RuntimeError(f"whisper load failed: {errors}")

def load_wav(path):
    with wave.open(str(path), "rb") as w:
        rate, ch, width, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if width == 2:
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        audio = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif width == 1:
        audio = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    else:
        raise ValueError(f"unsupported sample width {width}")
    if ch > 1:
        audio = audio.reshape(-1, ch).mean(1)
    if rate != 16000 and len(audio):
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * 16000 / rate))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype(np.float32)
    return audio

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", ""):
            devices = {}
            for d in core.available_devices:
                try:
                    devices[d] = core.get_property(d, "FULL_DEVICE_NAME")
                except Exception:
                    devices[d] = d
            wd = _whisper_dir()
            if state["transcribe"]["model"] is None and wd:
                state["transcribe"]["model"] = f"OpenVINO/{wd.name}"
            self._send(200, {"ok": True, "openvino_version": ov.__version__,
                             "devices": devices, "tasks": state})
        else:
            self._send(404, {"error": "unknown path"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            path = self.path.rstrip("/")
            t0 = time.time()
            if path == "/embed":
                texts = req.get("texts") or ([req["text"]] if req.get("text") else None)
                if not texts:
                    return self._send(400, {"error": "provide text or texts"})
                vecs = embed_texts(texts)
                self._send(200, {"device": state["embed"]["device"], "dim": int(vecs[0].shape[0]),
                                 "embeddings": [v.tolist() for v in vecs],
                                 "seconds": round(time.time() - t0, 3)})
            elif path == "/classify":
                text, labels = req.get("text"), req.get("labels")
                if not text or not labels:
                    return self._send(400, {"error": "provide text and labels"})
                vecs = embed_texts([text] + [f"This text is about {l}." for l in labels])
                scores = [float(vecs[0] @ v) for v in vecs[1:]]
                ranked = sorted(zip(labels, scores), key=lambda x: -x[1])
                self._send(200, {"device": state["embed"]["device"],
                                 "label": ranked[0][0],
                                 "scores": [{"label": l, "score": round(s, 4)} for l, s in ranked],
                                 "seconds": round(time.time() - t0, 3)})
            elif path == "/transcribe":
                p = Path(req.get("path", ""))
                if not p.is_absolute():
                    p = HOME / p
                if HOME not in p.resolve().parents and p.resolve() != HOME:
                    return self._send(400, {"error": "path must be inside home folder"})
                if not p.exists():
                    return self._send(404, {"error": f"file not found: {p}"})
                w = load_whisper()
                audio = load_wav(p)
                result = w["pipe"].generate(audio)
                text = result.texts[0] if getattr(result, "texts", None) else str(result)
                self._send(200, {"device": state["transcribe"]["device"],
                                 "model": state["transcribe"]["model"],
                                 "text": text.strip(),
                                 "audio_seconds": round(len(audio) / 16000, 2),
                                 "seconds": round(time.time() - t0, 3)})
            else:
                self._send(404, {"error": "unknown path"})
        except Exception as e:
            self._send(500, {"error": repr(e)[:500]})

def _safe(fn):
    try:
        fn()
    except Exception as e:
        print("preload error", e, flush=True)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    args = ap.parse_args()
    threading.Thread(target=lambda: _safe(load_embed), daemon=True).start()
    print(f"npu_agent on 127.0.0.1:{args.port} devices={core.available_devices}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()

