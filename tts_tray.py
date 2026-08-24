import os
import threading
import pystray
from pystray import MenuItem as item
from PIL import Image, ImageDraw
import tts_engine

# =========================
# ICON
# =========================
def create_icon():
    img = Image.new("RGB", (64, 64), "black")
    d = ImageDraw.Draw(img)
    d.text((18, 20), "TTS", fill="white")
    return img

# =========================
# CONTROLS
# =========================
# Every control routes through tts_engine so the tray and the hotkeys can't
# drift apart — the engine owns the state, the tray only draws it.
def toggle_pause(icon, _):
    tts_engine.toggle_pause()

def stop_audio(icon, _):
    tts_engine.stop_all()

def toggle_enabled(icon, _):
    tts_engine.set_enabled(not tts_engine.STATE["running"])

def exit_app(icon, _):
    tts_engine.stop_all()
    icon.stop()
    os._exit(0)

# =========================
# MENU
# =========================
MALE_VOICES = ["M1", "M2", "M3", "M4", "M5"]
FEMALE_VOICES = ["F1", "F2", "F3", "F4", "F5"]

# (label, total_steps). Higher = better quality, slower. Below ~8 the model
# starts to sound flat; above ~12 synthesis stops outrunning playback and
# streaming can stutter.
QUALITIES = [("Fast (5 steps)", 5), ("Balanced (8 steps)", 8),
             ("Best (12 steps)", 12)]

PITCHES = [("-6", -6), ("-4", -4), ("-2", -2), ("0 (Normal)", 0),
           ("+2", 2), ("+4", 4), ("+6", 6)]

# A radio dot marks the active choice. Speed and quality apply from the next
# sentence onwards; voice and pitch from the next chunk.
def _voice_item(name):
    return item(name, lambda icon, _: tts_engine.set_voice(name), radio=True,
                checked=lambda _i, n=name: tts_engine.STATE["voice"] == n)

def _speed_item(value):
    label = f"{value}x (Normal)" if value == 1.0 else f"{value}x"
    return item(label, lambda icon, _: tts_engine.set_speed(value), radio=True,
                checked=lambda _i, v=value: tts_engine.STATE["speed"] == v)

def _quality_item(label, value):
    return item(label, lambda icon, _: tts_engine.set_quality(value), radio=True,
                checked=lambda _i, v=value: tts_engine.STATE["total_steps"] == v)

def _pitch_item(label, value):
    return item(label, lambda icon, _: tts_engine.set_pitch(value), radio=True,
                checked=lambda _i, v=value: tts_engine.STATE["pitch"] == v)

menu = pystray.Menu(
    item(lambda _i: ("Resume Audio" if tts_engine.STATE["paused"] else "Pause Audio")
         + f"  ({tts_engine.HOTKEY_PAUSE.upper()})", toggle_pause),
    item(f"Stop  ({tts_engine.HOTKEY_STOP.upper()})", stop_audio),
    pystray.Menu.SEPARATOR,
    item("Voices", pystray.Menu(
        item("Male", pystray.Menu(*[_voice_item(v) for v in MALE_VOICES])),
        item("Female", pystray.Menu(*[_voice_item(v) for v in FEMALE_VOICES])),
    )),
    item("Speed", pystray.Menu(*[_speed_item(v) for v in tts_engine.SPEED_STEPS])),
    item("Quality", pystray.Menu(*[_quality_item(l, v) for l, v in QUALITIES])),
    item("Pitch (semitones)", pystray.Menu(*[_pitch_item(l, v) for l, v in PITCHES])),
    pystray.Menu.SEPARATOR,
    # Unchecking this unhooks the hotkeys, which hands F1/F3/F4 back to
    # whatever app is in the foreground.
    item("Hotkeys enabled", toggle_enabled,
         checked=lambda _i: tts_engine.STATE["running"]),
    item("Exit", exit_app),
)

# =========================
# TRAY START
# =========================
def start_tray():
    icon = pystray.Icon("TTS Service", create_icon(), "TTS Service", menu)
    icon.run()  # MUST run in main thread

# =========================
# MAIN
# =========================
if __name__ == "__main__":
    # Load the model + register the hotkeys on a background thread so the
    # tray icon appears immediately. icon.run() takes the main thread.
    threading.Thread(target=tts_engine.start, daemon=True).start()
    start_tray()
