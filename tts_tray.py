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
def toggle_pause(icon, _):
    tts_engine.STATE["running"] = not tts_engine.STATE["running"]
    print("[Tray] Running:", tts_engine.STATE["running"])

def set_voice(icon, voice):
    tts_engine.STATE["voice"] = voice
    if tts_engine.tts is None:
        print("[Tray] Voice queued (model still loading):", voice)
        return
    tts_engine.voice_style = tts_engine.tts.get_voice_style(voice_name=voice)
    print("[Tray] Voice:", voice)

def set_speed(speed):
    tts_engine.STATE["speed"] = speed
    print("[Tray] Speed:", speed)

def set_pitch(semitones):
    tts_engine.STATE["pitch"] = semitones
    print("[Tray] Pitch (semitones):", semitones)

def stop_audio(icon, _):
    import sounddevice as sd
    sd.stop()

def exit_app(icon, _):
    icon.stop()
    os._exit(0)

# =========================
# MENU
# =========================
def _voice_item(name):
    return item(name, lambda icon, _: set_voice(icon, name))

MALE_VOICES = ["M1", "M2", "M3", "M4", "M5"]
FEMALE_VOICES = ["F1", "F2", "F3", "F4", "F5"]

# (label, value). A radio dot marks the active choice; clicking applies it to
# the next utterance (current playback is unaffected).
SPEEDS = [("0.75x", 0.75), ("1.0x (Normal)", 1.0), ("1.25x", 1.25),
          ("1.5x", 1.5), ("1.75x", 1.75), ("2.0x", 2.0)]
PITCHES = [("-6", -6), ("-4", -4), ("-2", -2), ("0 (Normal)", 0),
           ("+2", 2), ("+4", 4), ("+6", 6)]

def _speed_item(label, value):
    return item(label, lambda icon, _: set_speed(value), radio=True,
                checked=lambda _i, v=value: tts_engine.STATE["speed"] == v)

def _pitch_item(label, value):
    return item(label, lambda icon, _: set_pitch(value), radio=True,
                checked=lambda _i, v=value: tts_engine.STATE["pitch"] == v)

menu = pystray.Menu(
    item("Pause / Resume", toggle_pause),
    item("Voices", pystray.Menu(
        item("Male", pystray.Menu(*[_voice_item(v) for v in MALE_VOICES])),
        item("Female", pystray.Menu(*[_voice_item(v) for v in FEMALE_VOICES])),
    )),
    item("Speed", pystray.Menu(*[_speed_item(l, v) for l, v in SPEEDS])),
    item("Pitch (semitones)", pystray.Menu(*[_pitch_item(l, v) for l, v in PITCHES])),
    item("Stop Audio", stop_audio),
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
    # Load the model + register the hotkey on a background thread so the
    # tray icon appears immediately. icon.run() takes the main thread.
    threading.Thread(target=tts_engine.start, daemon=True).start()
    start_tray()
