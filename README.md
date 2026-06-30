# Supertonic TTS — Windows System Tray Text-to-Speech

A lightweight, always-on Windows system-tray utility that reads selected text aloud using the **supertonic-3 ONNX model**. Press **Ctrl+Shift+Q** to speak the highlighted text with your choice of 10 AI voices, adjustable speed, and pitch shifting.

![Python 3.14](https://img.shields.io/badge/Python-3.14-3776ab?logo=python&logoColor=white)
![Windows Only](https://img.shields.io/badge/OS-Windows%2011-0078d4?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

---

## Features

- **Global Hotkey**: Press **Ctrl+Shift+Q** anywhere to read selected text
- **10 Voices**: 5 male (M1–M5) and 5 female (F1–F5) voices
- **Speed Control**: 0.75× to 2.0× playback speed
- **Pitch Shifting**: ±6 semitones via real-time waveform manipulation
- **Quality Knob**: Adjustable synthesis steps (5–12) for quality/latency trade-offs
- **System Tray**: Pause/resume, voice selection, stop playback, and exit from a clean tray menu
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
   git clone https://github.com/yourusername/supertonic-tts.git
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

### Hotkey

- **Ctrl+Shift+Q** — Read the currently selected text aloud

> **Tip**: The utility reads *selected* text, not the clipboard. This makes it work reliably in browsers, IDEs, terminals, and PDFs without accidentally reading stale clipboard content.

### Tray Menu

Right-click the tray icon to access:

| Option | Effect |
|--------|--------|
| **Pause / Resume** | Toggle playback on/off |
| **Voices → Male/Female** | Choose from M1–M5 or F1–F5 |
| **Speed** | 0.75×, 1.0×, 1.25×, 1.5×, 1.75×, 2.0× |
| **Pitch (semitones)** | -6, -4, -2, 0 (normal), +2, +4, +6 |
| **Stop Audio** | Halt current playback |
| **Exit** | Close the application |

---

## Configuration

All configuration lives in `STATE` (module-level dict in `tts_engine.py`):

```python
STATE = {
    "running": True,              # Pause/resume toggle
    "voice": "F3",                # Default voice (M1-M5, F1-F5)
    "total_steps": 12,            # Synthesis quality (5-12; 12=best, slower)
    "speed": 1.5,                 # Playback speed (0.7-2.0)
    "pitch": 0,                   # Pitch shift in semitones (-12 to +12)
}
```

**Quality vs. Latency**: Higher `total_steps` produces clearer speech but takes longer per utterance.
- `5–7`: Fast, acceptable quality
- `8–10`: Balanced (library default is 8, sounds slightly robotic)
- `11–12`: Highest quality (recommended)

---

## Architecture

### `tts_engine.py`
Core TTS engine. Owns:
- Model loading and synthesis (supertonic-3 ONNX)
- Audio playback (sounddevice)
- Clipboard read via Ctrl+C (pyautogui + pyperclip)
- Global hotkey registration (keyboard library)
- Worker thread + task queue for non-blocking speech
- Pitch-shifting via numpy-based phase vocoder

**Key Detail**: Importing `tts_engine` is side-effect-free — nothing loads until `start()` is called.

### `tts_tray.py`
System tray UI (pystray). Builds the menu and:
1. Spawns `tts_engine.start()` on a daemon thread (model loads in background)
2. Runs pystray's `icon.run()` on the main thread (required by pystray)
3. Mutates `tts_engine.STATE` to control audio playback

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
| **keyboard** | 0.13.5 | Global hotkey registration (Ctrl+Shift+Q) |
| **pystray** | 0.19.5 | System tray icon and menu |
| **Pillow** | 12.2.0 | Tray icon rendering |
| **numpy** | 2.4.6 | Audio processing (pitch shift phase vocoder) |

---

## Non-Obvious Implementation Details

### Real-Time Factor, Not Sample Rate
`tts.synthesize()` returns `(wav, rtf)` where `rtf` is a **real-time factor** (~3.89), NOT a sample rate.
- The real sample rate lives on the TTS instance: `tts.sample_rate` (44100 Hz)
- An earlier version confused these, causing audio to play at the wrong speed (24 kHz instead of 44.1 kHz) — the "robotic voice" bug

### Hotkey Modifier Release
When Ctrl+Shift+Q fires, the user is still physically holding those keys.
- `keyboard` library's `release()` only unpresses keys it pressed itself
- We use `pyautogui.keyUp(...)` (Windows SendInput) to release physical modifiers
- Then `pyautogui.hotkey("ctrl", "c")` to send a clean copy command
- Needed because Chromium rejects Ctrl+Alt+C while physical Alt is held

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
Set before importing `onnxruntime`. Ensures portability and consistent behavior across machines regardless of NVIDIA drivers.

### Pitch Shifting Without External Libraries
Custom numpy-based phase vocoder (STFT → magnitude/phase → time-stretch → phase-vocoder interpolation → ISTFT) to avoid scipy/librosa dependencies and keep the venv lightweight.

---

## Troubleshooting

### Tray icon doesn't appear
- Check console output: `venv\Scripts\python.exe tts_tray.py`
- Look for `[TTS] Ready` message

### Hotkey doesn't work
- Verify Ctrl+Shift+Q isn't claimed by another app
- Try a different app with text selection (e.g., Notepad)

### Audio plays but sounds robotic
- Increase `STATE["total_steps"]` to 12 (default 8 is balanced, not perfect)
- Check that the correct voice is selected (default F3)

### Model download fails
- Supertonic auto-downloads ~400 MB on first run
- Requires internet connection
- Weights are cached in the OS temp directory; they don't re-download

### Text isn't captured
- The utility reads *selected* text, not the clipboard
- Some apps (e.g., images in Chrome) don't support Ctrl+C selection
- Check for `[TTS] Skipped unsupported character(s)` logs for glyphs the model can't pronounce

---

## Development

### Running Tests
There is no test suite. "Working" verification:
1. Tray icon appears within ~4 seconds
2. `[TTS] Ready` is printed to console
3. Ctrl+Shift+Q reads the selected text in multiple apps
4. All 10 voices are selectable without crash
5. Speed and pitch changes apply to the next utterance

### Modifying the Quality Knob
Edit `STATE["total_steps"]` in `tts_engine.py`:
```python
STATE = {
    ...
    "total_steps": 12,  # Higher = better quality, slower
    ...
}
```

### Changing the Hotkey
Edit `keyboard.add_hotkey(...)` in `tts_engine.py`:
```python
keyboard.add_hotkey("ctrl+shift+q", on_hotkey)  # Change the key combo here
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

- **Model Load Time**: ~2–3 seconds on first run (model weights cached thereafter)
- **Synthesis Time**: Depends on text length and `total_steps`
  - 12 steps on a 2019 CPU: ~1–2 seconds for a sentence
  - 5 steps: ~0.5 seconds for a sentence
- **Memory**: ~800 MB (model loaded + temporary audio buffers)
- **CPU**: Peaks during synthesis; idles when paused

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

**Q: Why Ctrl+Shift+Q and not Ctrl+Alt+S?**  
A: Ctrl+Alt+S is globally reserved on many Windows systems (e.g., screenshot tools). Ctrl+Shift+Q is less common.

**Q: Can I use this on Mac or Linux?**  
A: Currently Windows-only due to pystray, pyautogui, and the Windows event loop. Porting would require replacing these with cross-platform equivalents.

**Q: Does this require internet?**  
A: Only for the first run (model download). Subsequent runs use cached weights.

**Q: Can I adjust the default voice?**  
A: Yes, edit `STATE["voice"]` in `tts_engine.py` to "M1", "F1", etc., before running.
