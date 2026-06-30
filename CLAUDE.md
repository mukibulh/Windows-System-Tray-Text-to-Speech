# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Windows-only system-tray TTS utility. Press **Ctrl+Alt+S** to read the currently selected text aloud via the `supertonic-3` ONNX model. Tray icon exposes pause/resume, voice selection (10 voices), stop-audio, and exit.

**Entry point:** `tts_tray.py` — pystray runs on the main thread; `tts_engine.start()` runs on a background thread so the tray icon appears immediately while the model loads.

## Environment & commands

- Always use the bundled `venv/` (Python 3.14). The project is **not** a `uv` project — there is no `pyproject.toml`. Call the venv interpreter directly.
- Production launches use `pythonw.exe` (no console). Debug runs use `python.exe`.

```bash
# Install / re-install deps on a fresh machine
venv/Scripts/pip.exe install -r requirements.txt

# Debug run (console visible — see [Audio] / [TTS] / [Service] / [Audio Error] logs)
venv/Scripts/python.exe tts_tray.py

# Production run (hidden, what run_tts.lnk invokes)
wscript run_hidden.vbs
```

There is no test suite. "Working" means: tray icon appears within ~4s, `[TTS] Ready` prints, hotkey reads the *selected* text (not the clipboard), all 10 voices switchable without crash.

## Architecture

- **`tts_engine.py`** owns synthesis, audio playback, the clipboard read, the worker queue, the hotkey, and the model. Importing it is **side-effect-free** — nothing starts until `start()` is called. `STATE` (a module-level dict) is the integration surface; `tts_tray.py` mutates `STATE["running"]`, `STATE["voice"]`, and reassigns `tts_engine.voice_style`. Keep those names stable when refactoring.
- **`tts_tray.py`** builds the pystray menu, then in `__main__` spawns `tts_engine.start()` on a daemon thread and calls `start_tray()` on the main thread (pystray requires it).
- **Launcher chain:** `run_tts.lnk` → `run_hidden.vbs` (`WshShell.Run ..., 0, False`) → `venv\Scripts\pythonw.exe tts_tray.py`.

## Non-obvious things to know before editing

- **`synthesize()`'s second return value is NOT a sample rate.** It returns `(wav, rtf)` where `rtf` is a real-time-factor float around 3.89. The real sample rate lives on the instance as `tts.sample_rate` (44100). An earlier version of `speak()` parsed `rtf` as sr, failed a sanity check, and played 44.1 kHz audio at 24 kHz — that was the "robotic voice" bug. Always use `tts.sample_rate`.
- **Hotkey-modifier collision in copy.** When the `ctrl+alt+s` callback fires, the user is still physically holding Ctrl+Alt. The `keyboard` library's `release()` only unpresses keys *it* pressed, so it can't help. We use `pyautogui.keyUp(...)` (Windows `SendInput`) to release the physical modifiers, then `pyautogui.hotkey("ctrl", "c")` to send a clean copy. The `keyboard` library is kept only for `add_hotkey` registration.
- **Sentinel-based copy detection.** `get_text()` writes a sentinel string into the clipboard *before* sending Ctrl+C. If the sentinel is still there afterwards, the copy failed (nothing selected, or target app didn't honour Ctrl+C) and we restore the previous clipboard. This is more reliable than a before/after diff, which would mis-treat "user selected the same text already on clipboard" as a failure — important for Windows 11 clipboard-history users where stale items could be read back.
- **CPU-only is forced** at import via `ORT_DISABLE_GPU=1` and `CUDA_VISIBLE_DEVICES=""`. Don't move these — they must be set before `onnxruntime` is touched.
- **Quality knob: `STATE["total_steps"]`** (default `12`). Supertonic accepts 1–100; recommended range is 5–12. 8 is the library default but sounds slightly robotic. Higher = better quality, slower per-utterance.
- **Voices.** Supertonic-3 ships 10 built-ins: `M1`–`M5`, `F1`–`F5`. They are exposed as Male / Female submenus in `tts_tray.py`. Voice changes before the model has finished loading are queued in `STATE["voice"]` and the user must re-click after `[TTS] Ready` to apply (intentional — keeps init simple).
- **`clean_text` silent filter.** Drops any text containing `"WScript"` or `"uv run"` — a guard against speaking the launcher command if it lands on the clipboard. Surprising when debugging "why didn't it speak that?".

## Project files

- `tts_engine.py`, `tts_tray.py` — the two source files
- `requirements.txt` — pinned direct deps for portability across machines
- `run_hidden.vbs`, `run_tts.lnk` — Windows launcher chain
- `.vscode/settings.json` — points Pylance at the venv interpreter so imports resolve
- `venv/` — Python 3.14 virtual environment (recreate from `requirements.txt` on a new machine)
