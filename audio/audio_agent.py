#!/usr/bin/env python3
"""Separate local audio sub-agent: voice-vs-noise VAD -> STT -> LLM -> TTS.

Runs as its own process, independent of OpenClaw and the main model.
Pipeline stages, each replaceable:
  1. Capture microphone audio (sounddevice if installed).
  2. Voice activity detection: energy + zero-crossing heuristics separate
     speech from steady background noise; only speech segments pass on.
     Swap in a Silero/WebRTC VAD or an NPU runtime (ONNX Runtime with
     DirectML / Intel OpenVINO / AMD Ryzen AI) when available.
  3. Speech-to-text: faster-whisper if installed, else prints segment info.
  4. Sends transcript to Ollama (default huihui_ai/qwen3-abliterated:14b).
  5. Text-to-speech: Piper if installed, else Windows SAPI via PowerShell.

Usage:
  python audio_agent.py --once        # record one utterance, run pipeline
  python audio_agent.py --listen      # continuous wake-free listening loop
  python audio_agent.py --file x.wav  # run pipeline on a wav file
  python audio_agent.py --text "hi"   # skip capture/STT, test LLM+TTS
"""
import argparse, json, math, os, struct, subprocess, sys, urllib.request, wave

OLLAMA = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "huihui_ai/qwen3-abliterated:14b")
SAMPLE_RATE = 16000

def vad_segments(samples, rate=SAMPLE_RATE, frame_ms=30,
                 energy_factor=3.0, min_speech_ms=250, hangover_ms=400):
    """Return (start,end) sample ranges judged speech, not background noise.
    Noise floor is estimated from the quietest frames; speech must exceed it
    by energy_factor and show speech-like zero-crossing rates."""
    frame = rate * frame_ms // 1000
    frames = [samples[i:i+frame] for i in range(0, len(samples)-frame, frame)]
    if not frames:
        return []
    def rms(f): return math.sqrt(sum(x*x for x in f)/len(f)) or 1e-9
    def zcr(f): return sum(1 for a,b in zip(f,f[1:]) if (a<0)!=(b<0))/len(f)
    energies = sorted(rms(f) for f in frames)
    noise = energies[max(0, len(energies)//10)]  # 10th percentile = floor
    speech = [rms(f) > noise*energy_factor and 0.02 < zcr(f) < 0.35
              for f in frames]
    segs, start, gap = [], None, 0
    hang = hangover_ms // frame_ms
    for i, s in enumerate(speech):
        if s:
            if start is None: start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap > hang:
                segs.append((start, i-gap)); start, gap = None, 0
    if start is not None: segs.append((start, len(frames)))
    min_frames = min_speech_ms // frame_ms
    return [(a*frame, b*frame) for a,b in segs if b-a >= min_frames]

def read_wav(path):
    with wave.open(path) as w:
        rate, n, ch, width = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if width == 2:
        vals = struct.unpack("<%dh" % (len(raw)//2), raw)
    else:
        raise ValueError("only 16-bit wav supported")
    if ch > 1:
        vals = vals[::ch]
    return [v/32768.0 for v in vals], rate

def record(seconds=6):
    try:
        import sounddevice as sd
    except ImportError:
        raise SystemExit("Install capture support: pip install sounddevice")
    print(f"Recording {seconds}s, speak now...")
    data = sd.rec(int(seconds*SAMPLE_RATE), samplerate=SAMPLE_RATE,
                  channels=1, dtype="float32")
    sd.wait()
    return [float(x[0]) for x in data], SAMPLE_RATE

def transcribe(samples, rate):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None  # caller reports segment stats instead
    import numpy as np
    model = WhisperModel(os.environ.get("WHISPER_MODEL", "base"),
                         device="auto", compute_type="auto")
    segments, _ = model.transcribe(np.array(samples, dtype=np.float32),
                                   language="en")
    return " ".join(s.text.strip() for s in segments).strip()

def ask_llm(text):
    body = json.dumps({"model": MODEL, "stream": False, "messages": [
        {"role": "system", "content":
         "You are a concise voice assistant. Answer in one or two sentences."},
        {"role": "user", "content": text}]}).encode()
    req = urllib.request.Request(OLLAMA + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())["message"]["content"].strip()

def speak(text):
    if os.name == "nt":
        ps = ("Add-Type -AssemblyName System.Speech; "
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.Speak([Console]::In.ReadToEnd())")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       input=text, text=True)
    else:
        print("[TTS]", text)

def pipeline(samples, rate):
    segs = vad_segments(samples, rate)
    if not segs:
        print("No speech detected above background noise.")
        return
    speech = []
    for a, b in segs:
        speech += samples[a:b]
    print(f"Speech: {len(segs)} segment(s), {len(speech)/rate:.1f}s "
          f"of {len(samples)/rate:.1f}s captured")
    text = transcribe(speech, rate)
    if text is None:
        print("STT not installed. Install: pip install faster-whisper")
        return
    print("You said:", text)
    if text:
        reply = ask_llm(text)
        print("Reply:", reply)
        speak(reply)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--listen", action="store_true")
    ap.add_argument("--file")
    ap.add_argument("--text")
    ap.add_argument("--seconds", type=int, default=6)
    a = ap.parse_args()
    if a.text:
        reply = ask_llm(a.text); print("Reply:", reply); speak(reply)
    elif a.file:
        pipeline(*read_wav(a.file))
    elif a.listen:
        print("Listening loop. Ctrl+C to stop.")
        while True:
            pipeline(*record(a.seconds))
    else:
        pipeline(*record(a.seconds))

if __name__ == "__main__":
    main()
