import os
import time
import threading
import queue
import pyperclip
import pyautogui
import keyboard
import sounddevice as sd
import numpy as np
from supertonic import TTS

# pyautogui's default 0.1s pause between actions makes the copy feel sluggish.
pyautogui.PAUSE = 0.0
pyautogui.FAILSAFE = False

# =========================
# FORCE CPU ONLY (IMPORTANT)
# =========================
os.environ["ORT_DISABLE_GPU"] = "1"
os.environ["CUDA_VISIBLE_DEVICES"] = ""

# =========================
# STATE
# =========================
STATE = {
    "running": True,
    "voice": "F3",
    "ready": False,
    # Diffusion sampling steps for supertonic. Range 5-12; 8 is the "balanced"
    # library default but sounds slightly robotic. 12 = high quality.
    "total_steps": 12,
    # Speech-rate multiplier passed straight to synthesize(). Supertonic clamps
    # to 0.7-2.0 (config.MIN_SPEED / MAX_SPEED); 1.0 = natural pace.
    "speed": 1.5,
    # Pitch shift in semitones, applied to the waveform after synthesis (the
    # model has no pitch knob). 0 = unchanged; +/- a few semitones is musical.
    "pitch": 0,
}
task_queue = queue.Queue()
tts = None
voice_style = None

# =========================
# AUDIO DEVICE
# =========================
def init_audio():
    # Uses Windows Default playback device safely
    print("[Audio] Ready (System Default)")

# =========================
# CLEAN TEXT
# =========================
def clean_text(text):
    if not text:
        return None
    text = text.strip()

    if len(text) < 2:
        return None

    if "WScript" in text or "uv run" in text:
        return None

    return text


def strip_unsupported(text):
    """Remove characters the model can't pronounce (e.g. '৳', '≥') so a stray
    glyph never aborts the whole utterance. The model's text_processor reports
    which input characters survive preprocessing; we drop the rest and collapse
    the whitespace they leave behind. Returns None if nothing speakable remains.
    """
    if tts is None:
        return text  # model not loaded yet; nothing to validate against

    is_valid, unsupported = tts.model.text_processor.validate_text(text)
    if is_valid:
        return text

    dropped = "".join(unsupported)
    cleaned = text.translate({ord(c): None for c in dropped})
    # Collapse runs of whitespace left where characters were removed.
    cleaned = " ".join(cleaned.split())
    if dropped:
        print(f"[TTS] Skipped {len(unsupported)} unsupported character(s): {unsupported}")

    return cleaned or None

# =========================
# PITCH SHIFT
# =========================
# Supertonic has no pitch parameter, so we shift the finished waveform with a
# pure-numpy phase vocoder (time-stretch by 1/rate, then resample by 1/rate).
# This changes pitch while preserving the original duration. We deliberately
# avoid librosa/scipy to keep the venv's dependency list portable.
def _stft(x, n_fft, hop, window):
    frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop]
    return np.fft.rfft(frames * window, axis=1).T  # (n_bins, n_frames)


def _istft(spec, n_fft, hop, window):
    n_bins, n_frames = spec.shape
    frames = np.fft.irfft(spec, n=n_fft, axis=0).T  # (n_frames, n_fft)
    out_len = n_fft + hop * (n_frames - 1)
    out = np.zeros(out_len, dtype=np.float64)
    wsum = np.zeros(out_len, dtype=np.float64)
    w2 = window ** 2
    for i in range(n_frames):
        s = i * hop
        out[s:s + n_fft] += frames[i] * window
        wsum[s:s + n_fft] += w2
    wsum[wsum < 1e-8] = 1e-8
    return out / wsum


def _time_stretch(y, rate, n_fft=2048, hop=512):
    window = np.hanning(n_fft).astype(np.float64)
    pad = n_fft // 2
    yp = np.pad(y, pad, mode="reflect")
    spec = _stft(yp, n_fft, hop, window)
    n_bins, n_frames = spec.shape
    mag = np.abs(spec)
    ang = np.angle(spec)
    # Per-bin expected phase advance over one hop (0 at DC, pi*hop at Nyquist).
    phi_advance = np.linspace(0, np.pi * hop, n_bins)
    time_steps = np.arange(0, n_frames - 1, rate)
    out = np.zeros((n_bins, len(time_steps)), dtype=complex)
    phase_acc = ang[:, 0].copy()
    for i, step in enumerate(time_steps):
        left = int(np.floor(step))
        frac = step - left
        out[:, i] = ((1 - frac) * mag[:, left] + frac * mag[:, left + 1]) \
            * np.exp(1j * phase_acc)
        dphase = ang[:, left + 1] - ang[:, left] - phi_advance
        dphase -= 2 * np.pi * np.round(dphase / (2 * np.pi))  # wrap to [-pi, pi]
        phase_acc += phi_advance + dphase
    stretched = _istft(out, n_fft, hop, window)
    return stretched[pad:-pad] if pad > 0 else stretched


def pitch_shift(wav, n_steps):
    if not n_steps:
        return wav
    rate = 2.0 ** (n_steps / 12.0)
    stretched = _time_stretch(wav, 1.0 / rate)
    n = int(round(len(stretched) / rate))
    idx = np.linspace(0, len(stretched) - 1, n)
    shifted = np.interp(idx, np.arange(len(stretched)), stretched)
    return shifted.astype(np.float32)

# =========================
# INIT MODEL
# =========================
def init_tts():
    global tts, voice_style
    print("[TTS] Loading model safely...")

    tts = TTS(auto_download=True)
    voice_style = tts.get_voice_style(voice_name=STATE["voice"])

    STATE["ready"] = True
    print("[TTS] Ready")

# =========================
# SPEAK
# =========================
def speak(text):
    global tts, voice_style
    text = clean_text(text)
    if not text:
        return

    text = strip_unsupported(text)
    if not text:
        return

    wav, _rtf = tts.synthesize(
        text,
        voice_style=voice_style,
        total_steps=STATE["total_steps"],
        speed=STATE["speed"],
    )

    # The model's true output rate lives on the TTS instance. (The second
    # value returned from synthesize() is NOT a sample rate — it's a
    # real-time factor ~3.89. Treating it as sr was forcing playback into
    # a 24 kHz fallback, which is what made everything sound robotic.)
    sr = int(tts.sample_rate)

    # FORCE Audio Data to Native 1D Float32 Numpy Array
    if hasattr(wav, "cpu"):
        wav = wav.cpu().numpy()  # PyTorch
    elif hasattr(wav, "numpy"):
        wav = wav.numpy()        # TensorFlow / JAX
    elif not isinstance(wav, np.ndarray):
        wav = np.array(wav)

    # Flatten to exactly 1 dimension
    wav = np.squeeze(wav)
    if wav.ndim != 1:
        wav = wav.flatten()

    if len(wav) == 0:
        return

    # Normalize to float32 (required by sounddevice)
    if wav.dtype == np.int16:
        wav = wav.astype(np.float32) / 32768.0
    elif wav.dtype != np.float32:
        wav = wav.astype(np.float32)

    # Pitch shift the finished waveform (no-op when STATE["pitch"] == 0).
    wav = pitch_shift(wav, STATE["pitch"])

    sd.stop()
    sd.play(wav, sr)
    sd.wait()

# =========================
# WORKER
# =========================
def worker():
    while True:
        text = task_queue.get()
        if text == "__exit__":
            break

        if not STATE["ready"] or tts is None:
            # Model still loading — drop the request so we don't crash.
            print("[TTS] Not ready yet, ignoring hotkey press")
            continue

        if STATE["running"]:
            try:
                speak(text)
            except Exception as e:
                # Prevents the thread from dying if an audio glitch occurs
                print(f"[Audio Error] {e}")

# =========================
# CLIPBOARD
# =========================
_SENTINEL = "\x00__supertonic_tts_probe__\x00"

def get_text():
    # The user is still physically holding Ctrl+Alt from the hotkey. The
    # `keyboard` library only tracks keys it pressed itself, so its
    # release() can't unpress the physical keys — and Chromium browsers
    # reject Ctrl+Alt+C as a copy. Use pyautogui (SendInput) which
    # actually drives the OS keyboard state.
    for key in ("ctrl", "alt", "shift", "winleft", "winright"):
        try:
            pyautogui.keyUp(key)
        except Exception:
            pass
    time.sleep(0.05)

    # Write a sentinel into the clipboard so we can unambiguously tell
    # whether Ctrl+C succeeded. (A plain before/after check would
    # mis-treat "user selected the same text already on the clipboard"
    # as a failure.)
    try:
        previous = pyperclip.paste()
    except Exception:
        previous = ""
    pyperclip.copy(_SENTINEL)

    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.25)

    captured = pyperclip.paste()
    if captured == _SENTINEL:
        # Copy never happened — nothing selected, or target app didn't
        # honour Ctrl+C. Restore the previous clipboard and bail.
        try:
            pyperclip.copy(previous)
        except Exception:
            pass
        return None

    return clean_text(captured)

# =========================
# HOTKEY
# =========================
def on_hotkey():
    text = get_text()
    if text:
        task_queue.put(text)

# =========================
# STARTUP
# =========================
def start():
    """Launch worker thread, register hotkey, then load the model.

    Safe to call once from a background thread so the tray icon can appear
    immediately while the (slow) model download/load happens behind it.
    """
    threading.Thread(target=worker, daemon=True).start()
    keyboard.add_hotkey("ctrl+shift+q", on_hotkey)
    init_audio()
    init_tts()
    print("[Service] Running...")
