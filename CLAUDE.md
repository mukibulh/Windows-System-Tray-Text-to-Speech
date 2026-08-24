# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Windows-only system-tray TTS utility. Press **F1** to read the currently selected text aloud via the `supertonic-3` ONNX model, **F3** to pause/resume, **F4** to stop. Tray icon exposes the same controls plus voice (10 voices), speed, quality, pitch, and a master hotkey switch.

**Entry point:** `tts_tray.py` — pystray runs on the main thread; `tts_engine.start()` runs on a background thread so the tray icon appears immediately while the model loads.

## Environment & commands

- Always use the bundled `venv/` (Python 3.14). The project is **not** a `uv` project — there is no `pyproject.toml`. Call the venv interpreter directly.
- Production launches use `pythonw.exe` (no console). Debug runs use `python.exe`.

```bash
# Install / re-install deps on a fresh machine
venv/Scripts/pip.exe install -r requirements.txt

# Debug run (console visible — see [Audio] / [TTS] / [Service] / [Keys] logs)
venv/Scripts/python.exe tts_tray.py

# Production run (hidden, what run_tts.lnk invokes)
wscript run_hidden.vbs
```

There is no test suite. "Working" means: tray icon appears within ~4s, `[TTS] Ready` prints, F1 reads the *selected* text (not the clipboard) and audio starts in ~1-1.5s, F3 pauses mid-word and resumes, F4 stops instantly, a multi-paragraph selection plays with no gaps, all 10 voices switchable without crash.

## Architecture

- **`tts_engine.py`** owns synthesis, streaming playback, the clipboard read, the worker queue, the hotkeys, and the model. Importing it is **side-effect-free** — nothing starts until `start()` is called. `STATE` (a module-level dict) is the integration surface. `tts_tray.py` only *reads* `STATE` (to draw radio dots) and calls the engine's setters: `set_voice`, `set_speed`, `set_quality`, `set_pitch`, `toggle_pause`, `stop_all`, `set_enabled`. Keep those names stable when refactoring.
- **`tts_tray.py`** builds the pystray menu, then in `__main__` spawns `tts_engine.start()` on a daemon thread and calls `start_tray()` on the main thread (pystray requires it).
- **Launcher chain:** `run_tts.lnk` → `run_hidden.vbs` (`WshShell.Run ..., 0, False`) → `venv\Scripts\pythonw.exe tts_tray.py`.

### How a read flows

1. F1 fires on the `keyboard` hook thread → `on_speak()` spawns a short-lived thread (the hook thread must not block, it gates every keystroke while `suppress=True`).
2. `get_text()` copies the selection (sentinel + Ctrl+C + clipboard poll).
3. Barge-in: `STATE["epoch"]` is bumped, the task queue is drained, `player.clear()` silences whatever was playing. Then `(text, epoch)` goes on `task_queue`.
4. The single `worker()` thread calls `speak(text, epoch)`, which splits the text (`split_for_streaming`) and synthesizes **chunk by chunk**, enqueuing each into `Player` as soon as it's rendered. Playback starts on chunk 1 while chunk 2 renders.
5. Every loop iteration re-checks `STATE["epoch"]`; a stale epoch means a newer request (or Stop) superseded this one, so the loop returns and the audio is discarded.

## Non-obvious things to know before editing

- **Latency is a design property, not a CPU property.** Measured on the dev machine (steps=8, speed=1.5): synthesis costs roughly `0.13s + 0.024s per character` and produces about `0.058s of raw audio per character` (~0.044s after silence trimming) — i.e. it renders ~2x faster than real time (~1.8x at steps=12). Playing the *whole* selection only after it finished rendering is what made the old version take ~14s on a paragraph. Streaming is the entire fix; don't "optimize" it back into a single `synthesize()` call.
- **Time-to-first-word depends on where the first natural pause is**, because the opening chunk ends at a real clause or sentence boundary: ~1.3s when the first sentence is short or has an early comma, up to ~2.5s when it doesn't. Buying that back by cutting mid-phrase is what the seam rule above deliberately rejects.
- **`speed` is not the suspect if speech sounds slow.** The model divides predicted duration by `speed` (`core.py`: `dur_onnx = dur_onnx / speed`), verified: 1.0 = 150 wpm, 1.5 = ~224 wpm on a single utterance, ~250 wpm end-to-end through the streaming path. When speech *feels* slow, look for silence between chunks, not at the speed knob.
- **The playback device holds ~180ms that `abort()` throws away.** Measured `OutputStream.latency` on this machine is 0.18s. At the end of a read the queue empties *before* the device has played what it already holds, so tearing the stream down with `abort()` (or after a fixed 0.15s) cut the last word or two — intermittently, which made it look like a text-capture problem. `wait_drained()` now sleeps `output_latency() + 0.1s` and closes with `_close_stream(graceful=True)` (`stream.stop()` plays the buffer out), and `speak()` queues `TAIL_PAD` (0.2s) of silence after the last chunk so anything still dropped is padding. `clear()` keeps using `abort()` — Stop and barge-in *want* instant silence.
- **The silence gate has to sit near the noise floor.** A soft onset — the closure before a "p", an initial fricative — is far below 1% of peak RMS. Gating at 1.5% was measured eating up to 80ms off the front of a chunk, i.e. an audibly missing first sound. It's 0.4% now, with 0.08s/0.12s guards; verified at 0ms clipped against a 0.2% reference.
- **`Player` is epoch-aware on purpose.** `enqueue(wav, sr, epoch)` drops audio whose epoch is no longer current, and `clear(epoch)` sets which read is current. Without it the worker could be *inside* `enqueue` when a new F1 press clears the player, landing a stale chunk in the fresh queue — you'd hear a fragment of the previous read in front of the new one.
- **Every chunk must be silence-trimmed.** The model pads each synthesis with **0.2-0.9s of lead-in and 0.3-0.7s of tail**. In the old one-shot design that was invisible (once per read); with one chunk per sentence it becomes a stutter between every sentence and drags the effective pace far below the selected speed — reported as "it pauses mid-sentence" *and* "1.5x sounds slow". `_trim_silence()` cuts it with an RMS gate and small guards, and `_gap_after()` then inserts our own gap: 0.14s after `.!?`, 0.05s after `,;:`, nothing mid-phrase. Removing the trim silently brings both complaints back.
- **Seams only go where the text already pauses.** `_split_sentence()` cuts at a real comma/semicolon/colon, searching out to twice the budget, and picks the boundary *closest to* the budget (not the last one). A mid-phrase word cut — which needs a fake comma appended, or the model's preprocessing would end the sentence with a full stop — happens only past `WORD_CUT_OVER` (200 chars; 160 for the opening chunk). An earlier version cut the first sentence at ~45 chars every time, which is what made reads sound chopped up. Sentences under `SPLIT_SENTENCE_OVER` (130) are never split: past the opening chunk there is no latency to win, only prosody to lose.
- **The chunk ramp is load-bearing.** `CHUNK_RAMP = [55, 65, 110]`, then `CHUNK_MAX = 150`. The first chunk is small because it sets time-to-first-word; later chunks grow because queued audio covers their render time. After trimming, speech runs ~0.044s/char while rendering costs ~0.024s/char at steps=8, so the budgets must keep each chunk's render time under the speech already queued — the tightest point is the 1st→2nd transition (measured margin ~0.7s). A too-eager ramp was measured producing a ~0.7s dry queue at steps=12 — an audible mid-sentence gap. If you change the ramp, re-measure with `player.queued_seconds()` polled during a long read at `total_steps=12` (the worst case), not at 8.
- **`synthesize()`'s second return value is the audio duration in seconds** — not a sample rate and not a real-time factor. The real sample rate lives on the instance as `tts.sample_rate` (44100). An earlier version parsed it as sr, failed a sanity check, and played 44.1 kHz audio at 24 kHz — that was the "robotic voice" bug. Always use `tts.sample_rate`.
- **Playback is a `sd.OutputStream` + callback, never `sd.play()`.** `sd.play()`/`sd.wait()` can't be paused or fed incrementally, which is why the old "Pause" only gated *new* text. `Player._callback` pulls from a deque; `STATE["paused"]` makes it emit silence without consuming the queue, so resume continues mid-word. The stream is opened on the first chunk and closed when the queue drains, so each read re-picks the current default playback device.
- **Hotkeys are bare F-keys with `suppress=True`** (TinySpeech-style), so the focused app never sees them — that's what makes F1 work in apps that already use F1 for Help. The trade-off is real: while the engine runs, F1/F3/F4 belong to it. The tray's "Hotkeys enabled" item calls `set_enabled(False)`, which *unhooks* them and hands the keys back. Keys live in constants at the top of `tts_engine.py` (`HOTKEY_SPEAK` etc.).
- **Modifier release before copy.** Bare F-keys removed the old Ctrl+Alt collision, but `get_text()` still calls `pyautogui.keyUp(...)` on ctrl/alt/shift/win first: a user extending a selection with Shift held would otherwise turn our Ctrl+C into Ctrl+Shift+C (dev tools in Chromium). The `keyboard` library's `release()` can't help — it only unpresses keys *it* pressed. `keyboard` is kept only for `add_hotkey` registration.
- **Clipboard capture has to tolerate three different app behaviours.** `get_text()` was silently failing in Outlook while working in Sublime Text, and each of these was part of it:
  1. **Delayed rendering.** Outlook and Word publish clipboard *formats* immediately and render the text lazily. The poll loop must keep going until real, non-empty text appears — an earlier version stopped at the first change, got `""`, and returned `None` with no sound and no message.
  2. **A locked clipboard.** pyperclip gives `OpenClipboard` 500ms and then *raises*; Outlook holds the clipboard open often. Both directions go through `_clipboard_get()` / `_clipboard_set()`, which return `None`/`False` instead of throwing, and `_capture_and_speak()` logs anything that still escapes. An unguarded `pyperclip.copy()` used to kill the capture thread outright.
  3. **A dropped Ctrl+C.** Busy apps ignore the first synthetic keystroke, so `get_text()` re-sends it once at `COPY_RETRY_AT` (0.55s) within a `COPY_TIMEOUT` of 1.5s. TinySpeech waits ~1s for the same reason.
  The sentinel itself still earns its keep: writing a known string before Ctrl+C tells "nothing was copied" apart from "the user re-copied identical text", which a before/after diff cannot — and matters for Windows 11 clipboard-history users. If the sentinel write fails we fall back to the diff rather than giving up. On failure the previous clipboard is restored and the reason is printed: no text in the copied item, versus nothing copied at all (which also hints at the elevation case below).
- **An elevated foreground app defeats the copy, not the hotkey.** A non-elevated process's low-level keyboard hook still *sees* F1 when an administrator-level window is focused, but UIPI blocks its `SendInput`, so the Ctrl+C never arrives. Symptom: the hotkey fires, nothing is captured. The fix is running this utility elevated too; `get_text()` prints that hint when a copy produces nothing at all.
- **CPU-only is forced** at the very top of `tts_engine.py` via `ORT_DISABLE_GPU=1` and `CUDA_VISIBLE_DEVICES=""`, *above every other import*, because `supertonic` imports `onnxruntime` at module level. Don't move them below the imports.
- **ONNX thread count: leave it alone.** `SUPERTONIC_INTRA_OP_THREADS` exists, but measured on this 8-core machine, ORT's automatic setting beat an explicit 4 by ~35% and an explicit 8 by ~2x.
- **Quality knob: `STATE["total_steps"]`** (default `8`, tray menu offers 5/8/12). Supertonic accepts 1-100. 8 is the library default and preserves the streaming headroom; 12 sounds slightly better but nearly halves the margin and can stutter on long chunks. Don't raise the default without re-measuring the ramp.
- **Mid-sentence splits end with a comma on purpose.** The model's preprocessing appends a full stop to any unpunctuated text, so a fragment cut at a word boundary would sound like the sentence ended. `_split_sentence()` prefers cutting at a real comma/semicolon/colon; a word cut is a last resort, allowed only for sentences over `WORD_CUT_OVER` (160 chars) — or over `FIRST_SPLIT_OVER` (60) for the opening chunk, where the wait is actually felt.
- **Voices.** Supertonic-3 ships 10 built-ins: `M1`-`M5`, `F1`-`F5`, exposed as Male / Female submenus. A voice picked before the model finishes loading is stored in `STATE["voice"]` and applied by `init_tts()`, so an early click is not lost.
- **`init_tts()` does a throwaway warmup synthesis.** The first synthesis of a session is ~25% slower; burning it at startup keeps the user's first F1 press fast.
- **`clean_text` silent filter.** Drops any text containing `"WScript"` or `"uv run"` — a guard against speaking the launcher command if it lands on the clipboard. Surprising when debugging "why didn't it speak that?".
- **`STATE["pitch"]` is expensive.** The pure-numpy phase vocoder runs per chunk and eats into the streaming margin. It's a no-op at 0 (the default); large selections with pitch set may stutter.

## Decisions already made (don't re-litigate)

- **Not a SAPI voice.** Making Supertonic available to every Windows app (and to tools like TinySpeech) would mean implementing the `ISpTTSEngine` COM interface in C++/C#, plus registration, 32/64-bit builds, and an installer. Rejected as far too much ongoing maintenance for a two-person team.
- **Not an AutoIt front-end + Python server.** AutoIt can't run ONNX, so it would need a local HTTP hop to `supertonic serve`, a second language to maintain, and sentence streaming rebuilt on the AutoIt side. No latency benefit over doing it in Python.
- **The `keyboard` library stays** for hotkey registration only; `pyautogui` (SendInput) does all synthetic key output.

## Project files

- `tts_engine.py`, `tts_tray.py` — the two source files
- `requirements.txt` — pinned direct deps for portability across machines
- `run_hidden.vbs`, `run_tts.lnk` — Windows launcher chain
- `.vscode/settings.json` — points Pylance at the venv interpreter so imports resolve
- `venv/` — Python 3.14 virtual environment (recreate from `requirements.txt` on a new machine)
