# Supertonic TTS — Windows System Tray Text-to-Speech

A lightweight, always-on Windows system-tray utility that reads selected text aloud using the **supertonic-3 ONNX model**. Press **F1** to speak the highlighted text with your choice of 10 AI voices, adjustable speed, and pitch shifting. Speech starts in about a second and keeps rendering while it plays, so a long selection doesn't sit in silence first.

![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab?logo=python&logoColor=white)
![Windows Only](https://img.shields.io/badge/OS-Windows%2011-0078d4?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

---

## Features

- **Global Hotkeys**: **F1** read selection, **F3** pause/resume, **F4** stop — captured system-wide, so they work even in apps that already use those keys
- **Streaming Playback**: the first phrase plays while the rest is still being synthesized (~1.4s to first word instead of ~14s for a paragraph)
- **Real Pause/Resume**: pauses mid-word and continues where it left off
- **10 Voices**: 5 male (M1–M5) and 5 female (F1–F5) voices
- **Speed Control**: 0.7× to 2.0×, changeable mid-read with **Ctrl+Alt+Up / Ctrl+Alt+Down**
- **Pitch Shifting**: ±6 semitones via real-time waveform manipulation
- **Quality Knob**: Adjustable synthesis steps (5 / 8 / 12) for quality/latency trade-offs
- **System Tray**: All of the above plus a master switch that releases the hotkeys
- **Robust Text Handling**: Automatic filtering of unsupported characters so stray glyphs never crash playback
- **CPU-Only**: Forces ONNX Runtime to use CPU (no GPU required, safer for portability)

---

## Quick Start

### Prerequisites

- **Windows 11** (or Windows 10 with Python 3.14 support)
- **Python 3.14** (bundled in the venv)
- ~400 MB free disk space (for the supertonic-3 ONNX weights, downloaded on first run)

### Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/mukibulh/supertonic-tts.git
   cd supertonic-tts
   ```

2. **Set up the virtual environment** (Python 3.14)
   ```bash
   py -3.14 -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```

3. **Run in debug mode** (console visible, logs printed)
   ```bash
   venv\Scripts\python.exe tts_tray.py
   ```

4. **Or run in production mode** (hidden, no console)
   ```bash
   wscript run_hidden.vbs
   ```

5. **Create a desktop shortcut** (optional)
   - Use `run_tts.lnk` or create your own pointing to `run_hidden.vbs`

---

## Usage

### Hotkeys

| Key | Effect |
|-----|--------|
| **F1** | Read the currently selected text aloud (pressing it again reads the new selection immediately) |
| **F3** | Pause / resume — mid-word, not just between sentences |
| **F4** | Stop and discard the rest of the read |
| **Ctrl+Alt+Up / Down** | Speed up / slow down; takes effect within a sentence or two |

> **Tip**: The utility reads *selected* text, not the clipboard. This makes it work reliably in browsers, IDEs, terminals, and PDFs without accidentally reading stale clipboard content.

> **Note**: F1/F3/F4 are captured globally — the focused app never sees them while the utility is running. That is what makes F1 work everywhere instead of opening Help. Untick **Hotkeys enabled** in the tray menu to hand the keys back, or change them at the top of `tts_engine.py`.

### Tray Menu

Right-click the tray icon to access:

| Option | Effect |
|--------|--------|
| **Pause / Resume Audio (F3)** | Pause the current read mid-word, resume where it stopped |
| **Stop (F4)** | Halt playback and drop the rest of the text |
| **Voices → Male/Female** | Choose from M1–M5 or F1–F5 |
| **Speed** | 0.7×, 0.85×, 1.0×, 1.15×, 1.3×, 1.5×, 1.75×, 2.0× |
| **Quality** | Fast (5 steps), Balanced (8), Best (12) |
| **Pitch (semitones)** | -6, -4, -2, 0 (normal), +2, +4, +6 |
| **Hotkeys enabled** | Master switch — unticking releases F1/F3/F4 back to other apps |
| **Exit** | Close the application |

---

## Configuration

All configuration lives in `STATE` (module-level dict in `tts_engine.py`):

```python
STATE = {
    "running": True,              # Master switch (False = hotkeys unhooked)
    "voice": "F3",                # Default voice (M1-M5, F1-F5)
    "total_steps": 8,             # Synthesis quality (5-12; higher = slower)
    "speed": 1.5,                 # Playback speed (0.7-2.0)
    "pitch": 0,                   # Pitch shift in semitones (-12 to +12)
    "paused": False,              # Audio paused mid-utterance
    "epoch": 0,                   # Bumped to cancel an in-progress read
}
```

Hotkeys and streaming behaviour are constants at the top of `tts_engine.py`
(`HOTKEY_SPEAK`, `SUPPRESS_FKEYS`, `CHUNK_RAMP`, `LOOKAHEAD_SECONDS`, ...).

**Quality vs. Latency**: Higher `total_steps` produces clearer speech but renders slower.
- `5`: Fast, noticeably flatter
- `8`: Balanced — the default, and the setting the streaming margin is tuned for
- `12`: Best quality; synthesis is only ~1.8× real-time, so long chunks have little headroom

---

## Architecture

### `tts_engine.py`
Core TTS engine. Owns:
- Model loading and chunk-by-chunk synthesis (supertonic-3 ONNX)
- Streaming audio playback (`sounddevice.OutputStream` + callback, with pause/resume)
- Clipboard read via Ctrl+C (pyautogui + pyperclip)
- Global hotkey registration (keyboard library)
- Worker thread + task queue for non-blocking speech
- Pitch-shifting via numpy-based phase vocoder

**Key Detail**: Importing `tts_engine` is side-effect-free — nothing loads until `start()` is called.

### `tts_tray.py`
System tray UI (pystray). Builds the menu and:
1. Spawns `tts_engine.start()` on a daemon thread (model loads in background)
2. Runs pystray's `icon.run()` on the main thread (required by pystray)
3. Calls `tts_engine` setters (`set_voice`, `set_speed`, `toggle_pause`, ...) — the engine owns the state, the tray just draws it

### Startup Chain

```
User clicks run_tts.lnk
     ↓
run_hidden.vbs (WshShell.Run with hidden window)
     ↓
pythonw.exe tts_tray.py
     ↓
tts_tray.py spawns tts_engine.start() on background thread
     ↓
Tray icon appears immediately (~1s)
Model loads in background (~3s more)
     ↓
[TTS] Ready printed when model is loaded
```

---

## Dependencies

All direct dependencies are pinned in `requirements.txt`:

| Package | Version | Purpose |
|---------|---------|---------|
| **supertonic** | 1.3.1 | ONNX TTS model (auto-downloads weights on first run) |
| **sounddevice** | 0.5.5 | Audio playback |
| **pyperclip** | 1.11.0 | Clipboard read/write |
| **pyautogui** | 0.9.54 | SendInput-based keyboard simulation (more reliable than keyboard lib alone) |
| **keyboard** | 0.13.5 | Global hotkey registration (F1/F3/F4, suppressed) |
| **pystray** | 0.19.5 | System tray icon and menu |
| **Pillow** | 12.2.0 | Tray icon rendering |
| **numpy** | 2.4.6 | Audio processing (pitch shift phase vocoder) |

---

## Non-Obvious Implementation Details

### Streaming, Not One Big Synthesis
`tts.synthesize()` renders the whole string before returning, so reading a paragraph used to mean ~14 seconds of silence first. The engine now splits the text itself and plays each chunk as it finishes.
- Measured cost: ~`0.13s + 0.024s per character` to render, producing ~`0.058s of audio per character` (steps=8, speed=1.5) — about 2× faster than real time
- Chunk sizes ramp (`55 -> 65 -> 110 -> 150` characters) so the first word arrives fast and later chunks stay covered by already-queued audio
- Growing the ramp too fast makes the queue run dry at `total_steps=12` — an audible mid-sentence gap

### Silence Trimming and Seams
Two things decide whether a streamed read sounds continuous or chopped up:
- **The model pads every chunk** with 0.2–0.9s of lead-in and 0.3–0.7s of tail. Once per read that is invisible; once per *sentence* it is a stutter between every sentence, and it drags the effective pace far below the selected speed. Each chunk is trimmed with an RMS gate, then the engine inserts its own gap: 0.14s after `.!?`, 0.05s after `,;:`, nothing mid-phrase.
- **Chunk seams are only placed where the text already pauses** — a real comma, semicolon, colon, or sentence end. Cutting mid-phrase (which needs a comma invented, or the model ends the sentence with a full stop) is reserved for sentences over 200 characters with no punctuation at all. This costs up to about a second of extra wait on the first chunk, and is worth it.

### Why the Last Word Used to Get Cut
The audio device holds about 180 ms of already-queued sound. Our own queue empties before the device has finished playing it, so releasing the stream with `abort()` (which discards the hardware buffer) clipped the end of a read — sometimes a word, sometimes nothing, depending on timing. The engine now waits one full output latency, closes with `stream.stop()` (which plays the buffer out), and queues 0.2 s of silence after the last chunk so any remaining loss is padding. Stop (F4) and barge-in still abort instantly — there, cutting the sound off is the point.

### Duration, Not Sample Rate
`tts.synthesize()` returns `(wav, duration_seconds)` — the second value is **not** a sample rate and not a real-time factor.
- The real sample rate lives on the TTS instance: `tts.sample_rate` (44100 Hz)
- An earlier version confused these, causing audio to play at the wrong speed (24 kHz instead of 44.1 kHz) — the "robotic voice" bug

### Pause That Actually Pauses
`sd.play()` / `sd.wait()` can neither be paused nor fed incrementally, so the old "Pause" only stopped *new* text from being read. Playback is now an `OutputStream` whose callback pulls from a queue; pausing makes it emit silence without consuming the queue, so resume continues mid-word.

### Hotkey Modifier Release
Bare F-keys removed the old Ctrl+Alt collision, but the copy still starts by releasing physical modifiers.
- A user extending a selection with Shift held would otherwise turn our Ctrl+C into Ctrl+Shift+C (dev tools, in Chromium)
- `keyboard` library's `release()` only unpresses keys it pressed itself
- So `pyautogui.keyUp(...)` (Windows SendInput) releases them, then `pyautogui.hotkey("ctrl", "c")` sends a clean copy

### Sentinel-Based Copy Detection
We write a unique sentinel (`\x00__supertonic_tts_probe__\x00`) into the clipboard before sending Ctrl+C.
- If the sentinel is still there after copy, nothing was selected or the app didn't honor Ctrl+C
- More robust than before/after diff, which would miss "user reselected the same text already on clipboard"
- Especially important for Windows 11 clipboard-history users

### CPU-Only Forced at Import
```python
os.environ["ORT_DISABLE_GPU"] = "1"
os.environ["CUDA_VISIBLE_DEVICES"] = ""
```
Set at the very top of `tts_engine.py`, **above every other import** — `supertonic` imports `onnxruntime` at module level. Ensures portability and consistent behavior across machines regardless of NVIDIA drivers.

ONNX Runtime's thread count is deliberately left on automatic: measured on an 8-core machine, `SUPERTONIC_INTRA_OP_THREADS=4` was ~35% slower and `=8` about 2× slower than the default.

### Pitch Shifting Without External Libraries
Custom numpy-based phase vocoder (STFT → magnitude/phase → time-stretch → phase-vocoder interpolation → ISTFT) to avoid scipy/librosa dependencies and keep the venv lightweight.

---

## Troubleshooting

### Tray icon doesn't appear
- Check console output: `venv\Scripts\python.exe tts_tray.py`
- Look for `[TTS] Ready` message

### Hotkey doesn't work
- Another global hook (or an elevated app in the foreground) can win over ours; try Notepad first
- If a program you use needs its own F1/F3/F4, untick **Hotkeys enabled** in the tray menu or edit `HOTKEY_SPEAK` / `HOTKEY_PAUSE` / `HOTKEY_STOP` in `tts_engine.py`

### Audio plays but sounds robotic
- Raise **Quality** to 12 in the tray menu
- Check that the correct voice is selected (default F3)

### First or last word missing
- Fixed in the current version (device-buffer teardown plus a too-aggressive silence gate). If it reappears, raise `LEAD_GUARD` / `TAIL_GUARD` or lower `SILENCE_REL` in `tts_engine.py` — those control how close to the noise floor the trimmer dares to cut.

### Audio gaps mid-sentence
- Usually Quality 12 plus a heavy CPU load, or a non-zero **Pitch** (the phase vocoder costs real time per chunk)
- Drop Quality back to 8, or shrink `CHUNK_MAX` in `tts_engine.py`

### Model download fails
- Supertonic auto-downloads ~400 MB on first run
- Requires internet connection
- Weights are cached in the OS temp directory; they don't re-download

### Text isn't captured
- The utility reads *selected* text, not the clipboard
- Run in debug mode and watch for a `[Copy]` line — it distinguishes "nothing was copied" from "the copied item had no text" (a picture, a message in a list, a file)
- If the app runs **as administrator** and this utility doesn't, Windows blocks the synthetic Ctrl+C. Run the utility elevated too
- Apps that render the clipboard lazily (Outlook, Word) are handled: the engine waits up to 1.5s and re-sends Ctrl+C once
- Check for `[TTS] Skipped unsupported character(s)` logs for glyphs the model can't pronounce

---

## Development

### Running Tests
There is no test suite. "Working" verification:
1. Tray icon appears within ~4 seconds
2. `[TTS] Ready` is printed to console
3. F1 reads the selected text in multiple apps, with audio starting in ~1-1.5s
4. F3 pauses mid-word and resumes; F4 stops instantly; F1 again interrupts and reads the new selection
5. A multi-paragraph selection plays through with no gaps
6. All 10 voices are selectable without crash
7. Speed changes apply within a sentence or two

### Modifying the Quality Knob
Pick it from the tray's **Quality** menu, or change the default in `tts_engine.py`:
```python
STATE = {
    ...
    "total_steps": 8,  # Higher = better quality, slower
    ...
}
```

### Changing the Hotkeys
Edit the constants at the top of `tts_engine.py`:
```python
HOTKEY_SPEAK = "f1"
HOTKEY_PAUSE = "f3"
HOTKEY_STOP = "f4"
SUPPRESS_FKEYS = True   # False = let the focused app see the key too
```

---

## Building an Executable

To create a standalone `.exe` (optional, not required for normal use):

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name SupertonicTTS tts_tray.py
```

The `.exe` will be in the `dist/` folder. Note: it will still need the model weights (~400 MB), which download on first run.

---

## Performance Notes

Measured on the dev machine (8-core CPU, `total_steps=8`, `speed=1.5`):

- **Model Load Time**: ~2-3 seconds, plus a throwaway warmup synthesis so the first real read isn't the slow one
- **Time to First Word**: ~1.3–2.5 seconds depending on where the first sentence's natural pause falls; independent of how much text is selected
- **Effective Pace**: ~250 wpm at 1.5× speed, measured end-to-end through the streaming path (150 wpm at 1.0×)
- **Synthesis Rate**: ~`0.25s + 0.023s per character`, i.e. about 2× faster than the audio plays (~1.8× at `total_steps=12`)
- **Memory**: ~800 MB (model loaded + queued audio, capped at ~8 seconds of lookahead)
- **CPU**: Peaks during synthesis; drops as soon as the queue is full enough

---

## License

MIT License — See LICENSE file for details.

---

## Contributing

Contributions welcome! To contribute:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/your-feature`)
3. Test thoroughly (especially across voices and apps)
4. Submit a pull request

---

## Acknowledgments

- **Supertonic**: Open-source ONNX text-to-speech model
- **Pystray**: System tray library for Python
- **Numpy**: Audio processing and pitch shifting
- **Sounddevice**: Cross-platform audio playback

---

## Q&A

**Q: Why bare F-keys instead of a Ctrl+Alt combo?**  
A: Two reasons. A modifier combo means the user is still holding Ctrl+Alt when the copy fires, which browsers interpret as a different shortcut. And suppressed F-keys can't clash with an app's own Ctrl/Alt bindings. The cost is that F1/F3/F4 belong to the utility while it runs — the tray's **Hotkeys enabled** switch gives them back.

**Q: Why not make Supertonic a normal Windows (SAPI) voice, so any app can use it?**  
A: That would mean implementing a COM speech engine in C++/C#, with registration, 32/64-bit builds, and an installer to maintain. Far more ongoing work than it saves for a small team.

**Q: Can I use this on Mac or Linux?**  
A: Currently Windows-only due to pystray, pyautogui, and the Windows event loop. Porting would require replacing these with cross-platform equivalents.

**Q: Does this require internet?**  
A: Only for the first run (model download). Subsequent runs use cached weights.

**Q: Can I adjust the default voice?**  
A: Yes, edit `STATE["voice"]` in `tts_engine.py` to "M1", "F1", etc., before running.
