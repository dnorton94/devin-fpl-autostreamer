"""Text-to-speech narrator: turns queued lines into a real-time PCM audio track for the stream."""
import collections
import ctypes
import itertools
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    from piper import PiperVoice
except ImportError:
    PiperVoice = None

VOICE = os.environ.get("VOICE", str(Path.home() / "voices" / "en_GB-alan-medium.onnx"))
AUTO_NARRATE = os.environ.get("AUTO_NARRATE", "1") == "1"
MAX_QUEUE = 8
MAX_CHARS = 400
CHUNK_SECONDS = 0.05
IGNORED_TITLES = {"", "Desktop", "Plasma", "Desktop — Plasma"}
TITLE_SUFFIXES = re.compile(r"\s+[-—]\s+(Google Chrome( for Testing)?|Mozilla Firefox|Konsole|Plasma)$")


class Line:
    def __init__(self, line_id: int, text: str) -> None:
        self.id = line_id
        self.text = text
        self.start = 0.0
        self.duration = 0.0
        self.done = threading.Event()

    def as_dict(self) -> dict:
        return {"id": self.id, "t": self.start, "dur": self.duration, "text": self.text}


class Narrator:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self.queue: collections.deque[Line] = collections.deque()
        self.lines: list[Line] = []
        self.current: Line | None = None
        self.last_spoken = 0.0
        self.audio_origin = 0.0
        self.voice = None
        self.sample_rate = 22050
        if PiperVoice and Path(VOICE).is_file():
            self.voice = PiperVoice.load(VOICE)
            self.sample_rate = self.voice.config.sample_rate
            print(f"[narrator] voice {Path(VOICE).name} @ {self.sample_rate}Hz", flush=True)
        else:
            print(f"[narrator] no TTS voice at {VOICE}; captions only", flush=True)

    def say(self, text: str) -> Line | None:
        text = " ".join(text.split())[:MAX_CHARS]
        if not text:
            return None
        line = Line(next(self.ids), text)
        with self.lock:
            self.queue.append(line)
            while len(self.queue) > MAX_QUEUE:
                self.queue.popleft().done.set()
        return line

    def busy(self) -> bool:
        with self.lock:
            return bool(self.queue or self.current)

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "speaking": self.current.text if self.current else "",
                "lines": [line.as_dict() for line in self.lines[-30:]],
                "voice": self.voice is not None,
            }

    def _start_next(self) -> bytes:
        with self.lock:
            if not self.queue:
                return b""
            line = self.queue.popleft()
        audio = self._synth(line.text)
        with self.lock:
            line.start = time.time()
            line.duration = len(audio) / 2 / self.sample_rate
            self.current = line
            self.lines = (self.lines + [line])[-30:]
        return audio

    def _synth(self, text: str) -> bytes:
        if not self.voice:
            return bytes(int(self.sample_rate * min(8.0, 0.4 + len(text) / 15)) * 2)
        return b"".join(chunk.audio_int16_bytes for chunk in self.voice.synthesize(text))

    def _finish_current(self) -> None:
        with self.lock:
            if self.current:
                self.current.done.set()
            self.current = None
            self.last_spoken = time.time()

    def pump(self, pipe) -> None:
        """Write a continuous, real-time paced mono s16le track (speech or silence) to an ffmpeg stdin."""
        chunk_bytes = int(self.sample_rate * CHUNK_SECONDS) * 2
        silence = bytes(chunk_bytes)
        pending = b""
        self.audio_origin = time.time()
        start = time.monotonic()
        written = 0
        try:
            while True:
                if not pending:
                    if self.current:
                        self._finish_current()
                    pending = self._start_next()
                chunk, pending = (pending[:chunk_bytes], pending[chunk_bytes:]) if pending else (silence, b"")
                pipe.write(chunk.ljust(chunk_bytes, b"\0"))
                pipe.flush()
                written += chunk_bytes
                ahead = start + written / 2 / self.sample_rate - time.monotonic()
                if ahead > 0:
                    time.sleep(ahead)
                elif ahead < -1:
                    start, written = time.monotonic(), 0
        except (BrokenPipeError, ValueError, OSError):
            return


def active_window_title() -> str:
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        return TITLE_SUFFIXES.sub("", buffer.value.strip())
    out = subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True, text=True)
    return TITLE_SUFFIXES.sub("", out.stdout.strip())


def auto_narrate(narrator: Narrator, stop: threading.Event) -> None:
    """Announce what the AI switches to, when it hasn't narrated anything itself recently."""
    last, candidate, since = "", "", 0.0
    while not stop.wait(1):
        try:
            title = active_window_title()
        except OSError:
            return
        if title != candidate:
            candidate, since = title, time.time()
            continue
        quiet = time.time() - narrator.last_spoken > 6 and not narrator.busy()
        if title not in IGNORED_TITLES and title != last and time.time() - since >= 2 and quiet:
            last = title
            narrator.say(f"Okay, now I'm looking at {title[:80]}.")
