#!/usr/bin/env python3
"""Capture an X display with ffmpeg, serve it as a public HLS livestream with live AI activity status and narration."""
import datetime
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from narrator import AUTO_NARRATE, Narrator, auto_narrate

ROOT = Path(__file__).resolve().parent
HLS_DIR = ROOT / "hls"
STATIC_DIR = ROOT / "static"

DISPLAY = os.environ.get("DISPLAY", ":0")
IS_WINDOWS = sys.platform == "win32"
PORT = int(os.environ.get("PORT", "8080"))
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
FPS = int(os.environ.get("FPS", "10"))
WIDTH = int(os.environ.get("WIDTH", "1280"))
TITLE = os.environ.get("STREAM_TITLE", "AI at work")
RTMP_URL = os.environ.get("RTMP_URL", "")
IDLE_AFTER = float(os.environ.get("IDLE_AFTER", "8"))
ACTIVITY_THRESHOLD = float(os.environ.get("ACTIVITY_THRESHOLD", "0.6"))
VIEWER_WINDOW = 15.0
THUMB_W, THUMB_H = 64, 48
LOOPBACK = {"127.0.0.1", "::1"}
SAY_TIMEOUT = 120.0


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started = time.time()
        self.last_activity = 0.0
        self.live = False
        self.viewers: dict[str, float] = {}
        self.events: list[dict] = []
        self.working = False
        self.pdt_offset = 0.0

    def touch_viewer(self, key: str) -> None:
        with self.lock:
            self.viewers[key] = time.time()

    def mark_activity(self) -> None:
        with self.lock:
            self.last_activity = time.time()

    def snapshot(self) -> dict:
        now = time.time()
        with self.lock:
            self.viewers = {k: t for k, t in self.viewers.items() if now - t < VIEWER_WINDOW}
            working = self.live and now - self.last_activity < IDLE_AFTER
            if working != self.working:
                self.working = working
                self.events.append({"t": now, "state": "working" if working else "idle"})
                self.events = self.events[-50:]
            return {
                "title": TITLE,
                "live": self.live,
                "working": working,
                "last_activity": self.last_activity or None,
                "viewers": len(self.viewers),
                "started": self.started,
                "now": now,
                "events": self.events,
                "narration": NARRATOR.snapshot(),
                "pdt_offset": self.pdt_offset,
            }


STATE = State()
NARRATOR = Narrator()
FFMPEG: list[subprocess.Popen] = []


def screen_size() -> str:
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        try:
            user32.SetProcessDPIAware()
        except AttributeError:
            pass
        return f"{user32.GetSystemMetrics(0)}x{user32.GetSystemMetrics(1)}"
    out = subprocess.run(["xdpyinfo", "-display", DISPLAY], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if "dimensions:" in line:
            return line.split()[1]
    raise RuntimeError(f"Could not read size of display {DISPLAY}")


def ffmpeg_cmd(size: str) -> list[str]:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    if IS_WINDOWS:
        cmd += ["-f", "gdigrab", "-draw_mouse", "1", "-framerate", str(FPS), "-i", "desktop"]
    else:
        cmd += ["-f", "x11grab", "-draw_mouse", "1", "-framerate", str(FPS), "-video_size", size, "-i", DISPLAY]
    cmd += ["-thread_queue_size", "1024", "-f", "s16le", "-ar", str(NARRATOR.sample_rate), "-ac", "1", "-i", "pipe:0"]
    split = (
        f"[0:v]split=3[h][r][b];[h]scale={WIDTH}:-2,format=yuv420p[v];"
        f"[r]scale={WIDTH}:-2,format=yuv420p[rv];"
        f"[b]fps=2,scale={THUMB_W}:{THUMB_H},format=gray[t]"
        if RTMP_URL else
        f"[0:v]split=2[h][b];[h]scale={WIDTH}:-2,format=yuv420p[v];"
        f"[b]fps=2,scale={THUMB_W}:{THUMB_H},format=gray[t]"
    )
    cmd += [
        "-filter_complex",
        split,
        "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
        "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0",
        "-map", "1:a", "-c:a", "aac", "-b:a", "96k", "-ar", "44100",
        "-f", "hls", "-hls_time", "2", "-hls_list_size", "6",
        "-hls_flags", "delete_segments+omit_endlist+independent_segments+program_date_time",
        str(HLS_DIR / "live.m3u8"),
        "-map", "[t]", "-f", "rawvideo", "pipe:1",
    ]
    if RTMP_URL:
        cmd += [
            "-map", "[rv]", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "2500k",
            "-g", str(FPS * 2), "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-f", "flv", RTMP_URL,
        ]
    return cmd


def watch_activity(pipe) -> None:
    frame_size = THUMB_W * THUMB_H
    prev: bytes | None = None
    while True:
        frame = pipe.read(frame_size)
        if len(frame) < frame_size:
            return
        if prev is not None:
            diff = sum(abs(a - b) for a, b in zip(frame, prev)) / frame_size
            if diff > ACTIVITY_THRESHOLD:
                STATE.mark_activity()
        prev = frame


def probe_start(path: Path, stream: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=start_time",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    ).stdout.split()
    return float(out[0])


def calibrate_captions(proc: subprocess.Popen) -> None:
    """Find how far HLS program-date-time runs ahead of real time, so captions can match the audio viewers hear.

    Audio pts 0 is the moment the narrator started writing, so the first segment's audio start, expressed in
    program-date-time, minus that wall-clock moment is the offset.
    """
    playlist, first = HLS_DIR / "live.m3u8", HLS_DIR / "live0.ts"
    while proc.poll() is None:
        text = playlist.read_text() if playlist.is_file() else ""
        match = re.search(r"#EXT-X-PROGRAM-DATE-TIME:(\S+)\nlive0\.ts", text)
        if match and first.is_file():
            pdt = datetime.datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S.%f%z").timestamp()
            try:
                audio_pdt = pdt + probe_start(first, "a") - probe_start(first, "v")
            except (ValueError, IndexError):
                return
            STATE.pdt_offset = round(audio_pdt - NARRATOR.audio_origin, 3)
            print(f"[stream] caption offset {STATE.pdt_offset}s", flush=True)
            return
        time.sleep(0.5)


def run_ffmpeg(stop: threading.Event) -> None:
    size = screen_size()
    while not stop.is_set():
        shutil.rmtree(HLS_DIR, ignore_errors=True)
        HLS_DIR.mkdir(parents=True)
        proc = subprocess.Popen(ffmpeg_cmd(size), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        FFMPEG.append(proc)
        threading.Thread(target=NARRATOR.pump, args=(proc.stdin,), daemon=True).start()
        threading.Thread(target=calibrate_captions, args=(proc,), daemon=True).start()
        STATE.live = True
        source = "Windows desktop" if IS_WINDOWS else DISPLAY
        print(f"[stream] capturing {source} ({size}) -> {WIDTH}px @ {FPS}fps", flush=True)
        watch_activity(proc.stdout)
        proc.wait()
        STATE.live = False
        if not stop.is_set():
            print(f"[stream] ffmpeg exited ({proc.returncode}); restarting in 2s", file=sys.stderr, flush=True)
            time.sleep(2)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt, *args) -> None:
        pass

    def viewer_key(self) -> str:
        return (
            self.headers.get("CF-Connecting-IP")
            or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or self.client_address[0]
        ) + "|" + self.headers.get("User-Agent", "")

    def end_headers(self) -> None:
        if self.path.endswith(".m3u8") or self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/state/current.json":
            target = ROOT / "state" / "current.json"
            if not target.is_file():
                self.send_error(404); return
            data = target.read_bytes()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        if path == "/api/status":
            body = json.dumps(STATE.snapshot()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/hls/"):
            target = HLS_DIR / Path(path).name
            if path.endswith(".m3u8"):
                STATE.touch_viewer(self.viewer_key())
            if not target.is_file():
                self.send_error(404)
                return
            ctype = "application/vnd.apple.mpegurl" if target.suffix == ".m3u8" else "video/mp2t"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def do_POST(self) -> None:
        if self.path.split("?")[0] != "/api/say":
            self.send_error(404)
            return
        forwarded = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")
        if forwarded or self.client_address[0] not in LOOPBACK:
            self.send_error(403, "Narration can only be sent from this machine")
            return
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            text, wait = str(payload.get("text", "")), bool(payload.get("wait", False))
        except (ValueError, AttributeError):
            self.send_error(400, "Expected JSON body {\"text\": \"...\", \"wait\": true}")
            return
        line = NARRATOR.say(text)
        if line and wait:
            line.done.wait(SAY_TIMEOUT)
        body = json.dumps(line.as_dict() if line else {}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def track_transitions(stop: threading.Event) -> None:
    while not stop.wait(1):
        STATE.snapshot()


def main() -> None:
    stop = threading.Event()
    threading.Thread(target=track_transitions, args=(stop,), daemon=True).start()
    threading.Thread(target=run_ffmpeg, args=(stop,), daemon=True).start()
    if AUTO_NARRATE:
        threading.Thread(target=auto_narrate, args=(NARRATOR, stop), daemon=True).start()
    server = ThreadingHTTPServer((BIND_HOST, PORT), Handler)

    def shutdown(*_):
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(f"[stream] viewer page on http://localhost:{PORT}", flush=True)
    server.serve_forever()
    for proc in FFMPEG:
        proc.terminate()


if __name__ == "__main__":
    main()
