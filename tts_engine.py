# =========================
# FORCE CPU ONLY (IMPORTANT)
# =========================
# These must be set before onnxruntime is imported, and `supertonic` imports it
# at module level — so they go above every other import in this file.
import os

os.environ["ORT_DISABLE_GPU"] = "1"
os.environ["CUDA_VISIBLE_DEVICES"] = ""

import collections
import queue
import re
import threading
import time

import keyboard
import numpy as np
import pyautogui
import pyperclip
import sounddevice as sd
from supertonic import TTS
from supertonic.utils import chunk_text

# pyautogui's default 0.1s pause between actions makes the copy feel sluggish.
pyautogui.PAUSE = 0.0
pyautogui.FAILSAFE = False

# =========================
# HOTKEYS
# =========================
# Bare function keys, TinySpeech-style: no modifiers to fight with during the
# Ctrl+C copy, and SUPPRESS_FKEYS swallows the key globally so the focused app
# never sees it (that's what makes F1 work everywhere instead of opening Help).
# Set SUPPRESS_FKEYS = False if you'd rather apps keep receiving these keys.
HOTKEY_SPEAK = "f1"
HOTKEY_PAUSE = "f3"
HOTKEY_STOP = "f4"
SUPPRESS_FKEYS = True

# Speed nudges keep their modifiers: they never trigger a copy, so the
# modifier-collision problem doesn't apply, and Ctrl+Alt+arrow steals nothing.
HOTKEY_SPEED_UP = "ctrl+alt+up"
HOTKEY_SPEED_DOWN = "ctrl+alt+down"

# =========================
# STREAMING
# =========================
# Synthesis runs ~2x faster than real-time at total_steps=8, so playback can
# start on the first chunk while the rest is still being generated.
#
# Chunk sizes ramp up rather than being constant. The first chunk sets how long
# you wait before hearing anything (measured: ~0.13s fixed + ~0.024s per
# character at speed 1.5), so it stays small; later chunks can be bigger
# because by then there is already queued audio covering their synthesis time.
# The budgets below are sized so each chunk's render time stays under the
# speech already queued, with the tightest point at the 1st->2nd transition:
#   speech ~0.044s/char (after silence trimming), render ~0.024s/char at steps=8
# Raise them and the queue runs dry mid-read — an audible gap.
CHUNK_RAMP = [55, 65, 110]  # character budget for the first three chunks
CHUNK_MAX = 150             # budget for every chunk after the ramp
LOOKAHEAD_SECONDS = 8.0     # pause synthesis once this much audio is queued

# Gaps we insert ourselves between chunks (the model's own padding is trimmed
# off first, see _trim_silence). Mid-phrase continuations get nothing.
SENTENCE_GAP = 0.14         # after . ! ?
CLAUSE_GAP = 0.05           # after , ; :

# Cutting inside a sentence costs prosody, so it's a last resort. Past the
# opening chunk there is no latency to win either — the queue is already ahead —
# so only sentences big enough to threaten the buffer get split at all.
SPLIT_SENTENCE_OVER = 130   # shorter sentences are always left intact
WORD_CUT_OVER = 200         # cut mid-phrase (no clause seam to use) only above this
# The opening chunk is the one whose wait is actually felt, so it may split at
# a comma sooner — but still only at real punctuation until the sentence is
# long enough that waiting for it would cost more than the seam does.
FIRST_SPLIT_OVER = 60
FIRST_WORD_CUT_OVER = 160

# Silence trimming. The model pads every chunk with 0.2-0.9s of lead-in and
# 0.3-0.7s of tail. Harmless in a single utterance, but with one chunk per
# sentence it becomes a stutter between every sentence and drags the effective
# pace far below the selected speed.
# The gate must sit close to the noise floor: a soft onset (the closure before
# a "p", an initial fricative) sits well under 1% of peak RMS, and gating at
# 1.5% was measured clipping up to 80ms off the front of a chunk — an audibly
# missing first sound. Generous guards on both sides cost ~0.2s of silence per
# seam, which is still a fraction of the 0.7-1.4s the model pads it with.
SILENCE_REL = 0.004         # window counts as speech above 0.4% of peak RMS
LEAD_GUARD = 0.08           # seconds kept before the first speech window
TAIL_GUARD = 0.12           # seconds kept after the last one (soft consonants)
TAIL_PAD = 0.20             # silence queued after the last chunk of a read

SPEED_STEPS = [0.7, 0.85, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0]

# =========================
# STATE
# =========================
STATE = {
    # Master switch. False releases the global hotkeys entirely (useful if the
    # suppressed F-keys ever get in the way of another app).
    "running": True,
    "voice": "F3",
    "ready": False,
    # Diffusion sampling steps for supertonic. Range 1-100; 5-12 is useful.
    # 8 is the library default and keeps synthesis ~2x faster than real-time,
    # which is the headroom that stops streaming playback from stuttering.
    "total_steps": 8,
    # Speech-rate multiplier passed straight to synthesize(). Supertonic clamps
    # to 0.7-2.0 (config.MIN_SPEED / MAX_SPEED); 1.0 = natural pace. Read fresh
    # for every chunk, so a change lands within a sentence or two.
    "speed": 1.75,
    # Pitch shift in semitones, applied to the waveform after synthesis (the
    # model has no pitch knob). 0 = unchanged; +/- a few semitones is musical.
    # Non-zero costs real CPU per chunk (pure-numpy phase vocoder) and eats
    # into the streaming headroom.
    "pitch": 0,
    # True = audio is paused mid-utterance (the playback callback emits silence).
    "paused": False,
    # Bumped on every new request / stop. Synthesis of an older epoch is
    # discarded, which is how barge-in and Stop interrupt a long read.
    "epoch": 0,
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
# TEXT SPLITTING
# =========================
# A clause boundary: comma/semicolon/colon followed by whitespace.
_CLAUSE_RE = re.compile(r"[,;:](?=\s)")


def _split_sentence(sentence, limit, word_cut_over=WORD_CUT_OVER):
    """Cut one over-long sentence into pieces of roughly `limit` characters.

    supertonic's own chunk_text() splits on sentence boundaries only, so a
    250-character sentence stays one chunk — and one long chunk is exactly the
    stall we're trying to avoid.

    Seams are only ever placed at a real clause boundary (comma, semicolon,
    colon), searched out to twice the budget: a natural pause slightly later
    beats an invented pause on time. Cutting mid-phrase is reserved for
    sentences past `word_cut_over`, where waiting for the whole thing would
    cost more than the seam does; such a fragment gets a trailing comma,
    because the model's preprocessing appends a full stop to anything
    unpunctuated and that sounds like the sentence ended mid-thought.
    """
    out = []
    rest = sentence.strip()
    while len(rest) > limit:
        window = rest[:min(len(rest), limit * 2)]
        # Prefer the clause boundary closest to the budget, not the last one.
        cands = [m.start() for m in _CLAUSE_RE.finditer(window) if m.start() >= limit // 3]
        if cands:
            cut = min(cands, key=lambda i: abs(i - limit))
            piece = rest[:cut + 1].strip()  # keeps the punctuation mark
        elif len(rest) > word_cut_over:
            cut = rest[:limit].rfind(" ")
            if cut <= 0:
                break  # no boundary at all (e.g. one huge token)
            piece = rest[:cut].strip() + ","
        else:
            break  # no natural seam — say it in one go
        out.append(piece)
        rest = rest[cut + 1:].strip()
    if rest:
        out.append(rest)
    return out


def split_for_streaming(text):
    """Split text into playback chunks, smallest first (see CHUNK_RAMP)."""
    # chunk_text() packs sentences up to max_len and never splits inside one,
    # so the minimum allowed max_len gives us one sentence per item.
    sentences = [s.strip() for s in chunk_text(text, 10) if s.strip()]

    chunks = []
    buf = ""

    def budget():
        return CHUNK_RAMP[len(chunks)] if len(chunks) < len(CHUNK_RAMP) else CHUNK_MAX

    def flush():
        nonlocal buf
        if buf:
            chunks.append(buf)
            buf = ""

    for sentence in sentences:
        # Start a fresh chunk before measuring the sentence, so a sentence is
        # judged against a full budget rather than whatever is left of one.
        if buf and len(buf) + 1 + len(sentence) > budget():
            flush()

        opening = not chunks and not buf
        split_over = FIRST_SPLIT_OVER if opening else SPLIT_SENTENCE_OVER
        word_over = FIRST_WORD_CUT_OVER if opening else WORD_CUT_OVER

        if len(sentence) <= max(budget(), split_over):
            pieces = [sentence]
        else:
            pieces = _split_sentence(sentence, budget(), word_over)

        for piece in pieces:
            if buf and len(buf) + 1 + len(piece) > budget():
                flush()
            buf = f"{buf} {piece}" if buf else piece
            if len(buf) >= budget():
                flush()

    flush()
    return chunks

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
# PLAYER
# =========================
class Player:
    """Streaming mono playback with real pause/resume.

    sd.play() + sd.wait() can't be paused or fed incrementally, so we own an
    OutputStream and pull from a deque inside its callback. Pausing makes the
    callback emit silence without consuming the queue, which is why resume
    picks up mid-word. The stream is opened on the first chunk of an utterance
    and closed once it drains, so every read re-picks the current default
    playback device.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._q = collections.deque()
        self._cur = None
        self._pos = 0
        self._queued = 0  # unplayed samples, for the lookahead cap
        self._sr = None
        self._stream = None
        self._epoch = None  # only audio from this read is accepted
        self._empty = threading.Event()
        self._empty.set()

    # ---- audio thread ----
    def _callback(self, outdata, frames, _time_info, _status):
        if STATE["paused"]:
            outdata.fill(0)
            return
        filled = 0
        with self._lock:
            while filled < frames:
                if self._cur is None:
                    if not self._q:
                        break
                    self._cur = self._q.popleft()
                    self._pos = 0
                take = min(frames - filled, len(self._cur) - self._pos)
                outdata[filled:filled + take, 0] = self._cur[self._pos:self._pos + take]
                self._pos += take
                self._queued -= take
                filled += take
                if self._pos >= len(self._cur):
                    self._cur = None
            if filled < frames:
                # Underrun (synthesis fell behind) or end of the utterance.
                outdata[filled:, 0] = 0
                if self._cur is None and not self._q:
                    self._empty.set()

    # ---- worker / tray threads ----
    def enqueue(self, wav, sample_rate, epoch=None):
        """Queue one piece of audio. Ignored if `epoch` is no longer the
        current read: the worker can be mid-enqueue when a new F1 press clears
        the player, and without this check that stale chunk would land in the
        fresh queue and play in front of the new text.
        """
        with self._lock:
            if epoch is not None and self._epoch is not None and epoch != self._epoch:
                return False
            self._q.append(wav)
            self._queued += len(wav)
            self._empty.clear()
        self._ensure_stream(sample_rate)
        return True

    def _ensure_stream(self, sample_rate):
        if self._stream is not None and self._sr == sample_rate:
            return
        self._close_stream()
        self._sr = sample_rate
        self._stream = sd.OutputStream(
            samplerate=sample_rate,
            channels=1,
            dtype="float32",
            callback=self._callback,
        )
        self._stream.start()

    def _close_stream(self, graceful=False):
        """Release the device. `graceful` plays out what the device still holds.

        abort() throws away the hardware buffer — right for Stop and barge-in,
        wrong at the end of a read: the device holds ~180ms here, so aborting
        cuts the last words off.
        """
        if self._stream is not None:
            try:
                if graceful:
                    self._stream.stop()  # waits for buffered audio to finish
                else:
                    self._stream.abort()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def output_latency(self):
        return float(getattr(self._stream, "latency", 0.0) or 0.0)

    def clear(self, epoch=None):
        """Drop everything queued and silence the device immediately.

        `epoch` becomes the only read whose audio is accepted from now on.
        """
        with self._lock:
            self._epoch = epoch
            self._q.clear()
            self._cur = None
            self._queued = 0
            self._empty.set()
        self._close_stream()

    def queued_seconds(self):
        with self._lock:
            return self._queued / float(self._sr or 1)

    def wait_drained(self, is_current):
        """Block until the queue empties, then release the device.

        `is_current` returns False once a newer request supersedes this one —
        that is also what unblocks this call while playback is paused.
        """
        while not self._empty.wait(0.05):
            if not is_current():
                return
        # The queue is empty, but the device still holds up to one full output
        # latency of unplayed audio. Wait that out before releasing it.
        time.sleep(self.output_latency() + 0.1)
        if is_current():
            self._close_stream(graceful=True)


player = Player()

# =========================
# INIT MODEL
# =========================
def init_tts():
    global tts, voice_style
    print("[TTS] Loading model safely...")

    tts = TTS(auto_download=True)
    voice_style = tts.get_voice_style(voice_name=STATE["voice"])

    # The first synthesis of a session is ~25% slower than the rest. Burn it
    # here so the user's first hotkey press isn't the one that pays for it.
    try:
        tts.synthesize("Ready.", voice_style=voice_style,
                       total_steps=STATE["total_steps"], speed=STATE["speed"])
    except Exception as e:
        print(f"[TTS] Warmup skipped: {e}")

    STATE["ready"] = True
    print("[TTS] Ready")
    print(f"[Keys] {HOTKEY_SPEAK.upper()} read selection | "
          f"{HOTKEY_PAUSE.upper()} pause/resume | {HOTKEY_STOP.upper()} stop | "
          f"{HOTKEY_SPEED_DOWN}/{HOTKEY_SPEED_UP} speed")

# =========================
# SPEAK
# =========================
def _to_float32_mono(wav):
    """Coerce whatever synthesize() returned into a 1-D float32 array."""
    if hasattr(wav, "cpu"):
        wav = wav.cpu().numpy()  # PyTorch
    elif hasattr(wav, "numpy"):
        wav = wav.numpy()        # TensorFlow / JAX
    elif not isinstance(wav, np.ndarray):
        wav = np.array(wav)

    wav = np.squeeze(wav)
    if wav.ndim != 1:
        wav = wav.flatten()

    if wav.dtype == np.int16:
        wav = wav.astype(np.float32) / 32768.0
    elif wav.dtype != np.float32:
        wav = wav.astype(np.float32)

    return wav


def _trim_silence(wav, sample_rate):
    """Strip the model's lead-in and tail padding from one chunk.

    Every synthesis comes back padded (measured: 0.2-0.9s of silence in front,
    0.3-0.7s behind). In a one-shot utterance that's invisible; when each
    sentence is its own chunk it turns into a pause between every sentence, and
    makes the read feel far slower than the selected speed. We keep a small
    guard either side so soft onsets and trailing consonants survive.
    """
    win = max(1, sample_rate // 100)  # 10ms windows
    frames = len(wav) // win
    if frames < 2:
        return wav

    rms = np.sqrt((wav[:frames * win].reshape(frames, win) ** 2).mean(axis=1))
    peak = float(rms.max())
    if peak <= 0:
        return wav

    loud = np.where(rms > max(peak * SILENCE_REL, 1e-4))[0]
    if len(loud) == 0:
        return wav

    start = max(0, int(loud[0]) * win - int(LEAD_GUARD * sample_rate))
    end = min(len(wav), (int(loud[-1]) + 1) * win + int(TAIL_GUARD * sample_rate))
    return wav[start:end]


def _synth_chunk(text):
    # speed / total_steps / pitch are read per chunk, so a tray or hotkey change
    # takes effect on the next sentence instead of the next selection.
    wav, _duration = tts.synthesize(
        text,
        voice_style=voice_style,
        total_steps=STATE["total_steps"],
        speed=STATE["speed"],
    )
    # The model's true output rate lives on the TTS instance. (The second value
    # returned from synthesize() is the audio duration in seconds — NOT a sample
    # rate and not a real-time factor. Treating it as sr was forcing playback
    # into a 24 kHz fallback, which is what made everything sound robotic.)
    wav = _trim_silence(_to_float32_mono(wav), int(tts.sample_rate))
    return pitch_shift(wav, STATE["pitch"])


def _gap_after(chunk):
    """How much silence to put after this chunk, in seconds."""
    tail = chunk.rstrip("\"')]}»”’")[-1:]
    if tail in ".!?":
        return SENTENCE_GAP
    if tail in ",;:":
        return CLAUSE_GAP
    return 0.0  # mid-phrase continuation: run straight on


def speak(text, epoch):
    text = clean_text(text)
    if not text:
        return

    text = strip_unsupported(text)
    if not text:
        return

    chunks = split_for_streaming(text)
    if not chunks:
        return

    sr = int(tts.sample_rate)

    def is_current():
        return STATE["epoch"] == epoch

    for i, chunk in enumerate(chunks):
        # Stay only a little ahead of playback: bounds memory, and keeps a speed
        # change from having to wait out a pile of already-rendered audio.
        while is_current() and player.queued_seconds() > LOOKAHEAD_SECONDS:
            time.sleep(0.05)
        if not is_current():
            return

        try:
            wav = _synth_chunk(chunk)
        except Exception as e:
            print(f"[TTS Error] {e}")
            continue

        if not is_current():
            return
        if len(wav) == 0:
            continue

        if not player.enqueue(wav, sr, epoch):
            return  # superseded between the check above and the hand-off
        if i < len(chunks) - 1:
            gap = _gap_after(chunk)
            if gap:
                player.enqueue(np.zeros(int(gap * sr), dtype=np.float32), sr, epoch)

    # A little silence behind the last word, so anything the device drops on
    # teardown is padding rather than speech.
    player.enqueue(np.zeros(int(TAIL_PAD * sr), dtype=np.float32), sr, epoch)
    player.wait_drained(is_current)

# =========================
# WORKER
# =========================
def worker():
    while True:
        item = task_queue.get()
        if item == "__exit__":
            break

        text, epoch = item

        if not STATE["ready"] or tts is None:
            # Model still loading — drop the request so we don't crash.
            print("[TTS] Not ready yet, ignoring hotkey press")
            continue

        if STATE["epoch"] != epoch:
            continue  # superseded while it sat in the queue

        try:
            speak(text, epoch)
        except Exception as e:
            # Prevents the thread from dying if an audio glitch occurs
            print(f"[Audio Error] {e}")

# =========================
# CONTROLS
# =========================
def _drain_task_queue():
    try:
        while True:
            task_queue.get_nowait()
    except queue.Empty:
        pass


def _new_epoch():
    STATE["epoch"] += 1
    return STATE["epoch"]


def stop_all():
    """Stop audio now and abandon anything pending (HOTKEY_STOP / tray)."""
    _new_epoch()
    STATE["paused"] = False
    _drain_task_queue()
    player.clear(STATE["epoch"])
    print("[Audio] Stopped")


def toggle_pause():
    """Pause or resume the audio itself, mid-word (HOTKEY_PAUSE / tray)."""
    STATE["paused"] = not STATE["paused"]
    print("[Audio] Paused" if STATE["paused"] else "[Audio] Resumed")


def set_speed(value):
    STATE["speed"] = round(float(value), 2)
    print(f"[Speed] {STATE['speed']}x")


def nudge_speed(direction):
    try:
        i = SPEED_STEPS.index(STATE["speed"])
    except ValueError:
        i = min(range(len(SPEED_STEPS)),
                key=lambda k: abs(SPEED_STEPS[k] - STATE["speed"]))
    set_speed(SPEED_STEPS[max(0, min(len(SPEED_STEPS) - 1, i + direction))])


def set_pitch(semitones):
    STATE["pitch"] = int(semitones)
    print(f"[Pitch] {STATE['pitch']} semitones")


def set_quality(total_steps):
    STATE["total_steps"] = int(total_steps)
    print(f"[Quality] {STATE['total_steps']} steps")


def set_voice(name):
    global voice_style
    STATE["voice"] = name
    if tts is None:
        # init_tts() reads STATE["voice"], so an early click still applies.
        print("[Voice] Queued (model still loading):", name)
        return
    voice_style = tts.get_voice_style(voice_name=name)
    print("[Voice]", name)

# =========================
# CLIPBOARD
# =========================
_SENTINEL = "\x00__supertonic_tts_probe__\x00"

# How long to wait for the selection to reach the clipboard. Well-behaved apps
# (editors, browsers) land in 20-60ms. Outlook and Word publish the clipboard
# *formats* first and render the text lazily, so the text can appear a beat
# after the clipboard stops being ours — polling has to keep going until real
# text shows up, not stop at the first change.
COPY_TIMEOUT = 1.5      # give up after this
COPY_RETRY_AT = 0.55    # re-send Ctrl+C once if nothing has landed by here
COPY_POLL = 0.01


def _clipboard_get():
    """Read the clipboard as text. None = couldn't read (locked/no text)."""
    try:
        return pyperclip.paste()
    except Exception:
        return None  # another app holds the clipboard open; caller retries


def _clipboard_set(text):
    """Write the clipboard, returning False instead of raising.

    pyperclip gives OpenClipboard 500ms and then raises; Outlook in particular
    keeps the clipboard open often enough that an unguarded copy() used to kill
    the capture thread outright, with no audio and no message.
    """
    try:
        pyperclip.copy(text)
        return True
    except Exception as e:
        print(f"[Copy] Clipboard write failed ({e.__class__.__name__})")
        return False


def _send_copy():
    # Release any modifier the user happens to be holding (e.g. Shift from
    # extending a selection) before we synthesise Ctrl+C — otherwise the copy
    # arrives as Ctrl+Shift+C, which opens dev tools in Chromium instead. The
    # `keyboard` library only tracks keys it pressed itself, so its release()
    # can't unpress physical keys; pyautogui (SendInput) actually can.
    for key in ("ctrl", "alt", "shift", "winleft", "winright"):
        try:
            pyautogui.keyUp(key)
        except Exception:
            pass
    try:
        pyautogui.hotkey("ctrl", "c")
        return True
    except Exception as e:
        print(f"[Copy] Could not send Ctrl+C ({e.__class__.__name__})")
        return False


def get_text():
    """Copy the current selection and return it, or None if there wasn't one."""
    previous = _clipboard_get() or ""

    # Write a sentinel into the clipboard so we can unambiguously tell whether
    # Ctrl+C succeeded. (A plain before/after check would mis-treat "user
    # selected the same text already on the clipboard" as a failure.) If the
    # write fails we carry on without it rather than giving up — a diff against
    # the previous contents is still better than nothing.
    have_sentinel = _clipboard_set(_SENTINEL)

    if not _send_copy():
        _clipboard_set(previous)
        return None

    start = time.time()
    deadline = start + COPY_TIMEOUT
    retry_at = start + COPY_RETRY_AT
    retried = False
    clipboard_changed = False
    captured = None

    while time.time() < deadline:
        time.sleep(COPY_POLL)
        text = _clipboard_get()

        if text is None:
            continue  # clipboard locked right now; try again

        if have_sentinel and text == _SENTINEL:
            pass      # nothing copied yet
        elif not have_sentinel and text == previous:
            pass      # can't tell yet; keep waiting for something new
        else:
            clipboard_changed = True
            if text.strip():
                captured = text
                break
            # Clipboard is ours no more but still has no text: an app that
            # renders formats lazily, or a copy of something non-textual.
            # Keep polling until the deadline before deciding.

        if not retried and time.time() >= retry_at:
            # Some apps drop a synthetic Ctrl+C while they're busy. One more
            # attempt costs nothing and fixes Outlook/Word often enough.
            retried = True
            _send_copy()

    if captured is None:
        if clipboard_changed:
            print("[Copy] Copied item had no text (picture, message, or file?)")
        else:
            print("[Copy] Nothing was copied - no selection, or the app ignored "
                  "Ctrl+C. If it runs as administrator, this utility must too.")
        if have_sentinel:
            _clipboard_set(previous)  # leave the clipboard as we found it
        return None

    return clean_text(captured)

# =========================
# HOTKEY HANDLERS
# =========================
_capture_lock = threading.Lock()


def _capture_and_speak():
    try:
        try:
            text = get_text()
        except Exception as e:
            # The capture path talks to the clipboard and the OS input queue,
            # both of which can fail transiently. Losing the thread silently is
            # what "I pressed F1 and nothing happened" looks like from outside.
            print(f"[Copy Error] {e.__class__.__name__}: {e}")
            return
        if not text:
            return
        # Barge-in: a new press replaces whatever is playing, the way SAPI's
        # purge-before-speak does.
        STATE["paused"] = False
        _drain_task_queue()
        epoch = _new_epoch()
        player.clear(epoch)
        task_queue.put((text, epoch))
    finally:
        _capture_lock.release()


def on_speak():
    # Runs on the keyboard hook thread. With suppress=True that thread also
    # gates every other keystroke, so the clipboard round-trip goes on a
    # thread of its own.
    if not STATE["running"]:
        return
    if not _capture_lock.acquire(blocking=False):
        return  # a capture is already in flight; ignore the double-press
    threading.Thread(target=_capture_and_speak, daemon=True).start()

# =========================
# HOTKEY REGISTRATION
# =========================
_hotkey_handles = []


def register_hotkeys():
    if _hotkey_handles:
        return
    _hotkey_handles.extend([
        keyboard.add_hotkey(HOTKEY_SPEAK, on_speak, suppress=SUPPRESS_FKEYS),
        keyboard.add_hotkey(HOTKEY_PAUSE, toggle_pause, suppress=SUPPRESS_FKEYS),
        keyboard.add_hotkey(HOTKEY_STOP, stop_all, suppress=SUPPRESS_FKEYS),
        keyboard.add_hotkey(HOTKEY_SPEED_UP, lambda: nudge_speed(1)),
        keyboard.add_hotkey(HOTKEY_SPEED_DOWN, lambda: nudge_speed(-1)),
    ])


def unregister_hotkeys():
    while _hotkey_handles:
        try:
            keyboard.remove_hotkey(_hotkey_handles.pop())
        except Exception:
            pass


def set_enabled(enabled):
    """Master switch. Disabling releases the suppressed F-keys back to apps."""
    STATE["running"] = bool(enabled)
    if STATE["running"]:
        register_hotkeys()
        print("[Service] Hotkeys active")
    else:
        stop_all()
        unregister_hotkeys()
        print("[Service] Hotkeys released")

# =========================
# STARTUP
# =========================
def start():
    """Launch worker thread, register hotkeys, then load the model.

    Safe to call once from a background thread so the tray icon can appear
    immediately while the (slow) model download/load happens behind it.
    """
    threading.Thread(target=worker, daemon=True).start()
    init_audio()
    register_hotkeys()
    init_tts()
    print("[Service] Running...")
