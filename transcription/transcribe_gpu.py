import os, sys, time, wave, types
import numpy as np

HOME = os.path.expanduser("~")

def read_wav(path):
    with wave.open(path, "rb") as w:
        sr, n, ch, sw = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"sample width {sw}")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr

def write_wav(path, a, sr):
    a = np.clip(a, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((a * 32767).astype(np.int16).tobytes())

def denoise(audio, sr):
    """DeepFilterNet3 at 48kHz. Returns (audio16k, note)."""
    import torch, torchaudio
    # Stub removed torchaudio.backend.common so deepfilternet 0.5.6 imports on torchaudio 2.11
    backend = types.ModuleType("torchaudio.backend")
    common = types.ModuleType("torchaudio.backend.common")
    class AudioMetaData:
        pass
    common.AudioMetaData = AudioMetaData
    backend.common = common
    sys.modules.setdefault("torchaudio.backend", backend)
    sys.modules.setdefault("torchaudio.backend.common", common)
    from df.enhance import enhance, init_df
    model, df_state, _ = init_df()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = model.to(dev)  # enhance() wants CPU input tensor, model on CUDA
    x = torch.tensor(audio, dtype=torch.float32).unsqueeze(0)
    if sr != 48000:
        x = torchaudio.functional.resample(x, sr, 48000)
    with torch.no_grad():
        y = enhance(model, df_state, x, atten_lim_db=12)
    y = y.cpu()
    y = torchaudio.functional.resample(y, 48000, 16000)
    return y.squeeze(0).numpy().astype(np.float32), f"DeepFilterNet3 on {dev}"

def fmt(t):
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"

def main():
    from faster_whisper import WhisperModel
    clips = [("cam_raw1.wav", "cam1_gpu_transcript.txt"),
             ("cam_raw2.wav", "cam2_gpu_transcript.txt"),
             ("cam_raw3.wav", "cam3_gpu_transcript.txt")]
    t0 = time.time()
    model = WhisperModel("large-v3", device="cuda", compute_type="float16")
    load_s = time.time() - t0
    for src, dst in clips:
        path = os.path.join(HOME, src)
        audio, sr = read_wav(path)
        dur = len(audio) / sr
        note = "none"
        t1 = time.time()
        try:
            audio, note = denoise(audio, sr)
            sr = 16000
        except Exception as e:
            note = f"DeepFilterNet failed, raw audio used: {type(e).__name__}: {e}"
            if sr != 16000:
                import torch, torchaudio
                audio = torchaudio.functional.resample(
                    torch.tensor(audio).unsqueeze(0), sr, 16000).squeeze(0).numpy()
                sr = 16000
        denoise_s = time.time() - t1
        clean_path = os.path.join(HOME, src.replace("raw", "dfn"))
        write_wav(clean_path, audio, sr)
        t2 = time.time()
        segments, info = model.transcribe(
            audio, language="en", beam_size=5, vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500),
            condition_on_previous_text=False, no_speech_threshold=0.6,
            compression_ratio_threshold=2.4, log_prob_threshold=-1.0,
            word_timestamps=False)
        lines = [f"model=large-v3 device=cuda float16 denoise={note}",
                 f"audio_seconds={dur:.1f} model_load_s={load_s:.1f} "
                 f"denoise_s={denoise_s:.1f} transcribe_s=PENDING "
                 f"language={info.language} prob={info.language_probability:.2f}"]
        for seg in segments:
            lines.append(f"[{fmt(seg.start)} -> {fmt(seg.end)}] {seg.text.strip()}")
        lines[1] = lines[1].replace("PENDING", f"{time.time()-t2:.1f}")
        with open(os.path.join(HOME, dst), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(dst, "done", flush=True)
    with open(os.path.join(HOME, "gpu_transcribe_done.txt"), "w") as f:
        f.write("done")

if __name__ == "__main__":
    main()
