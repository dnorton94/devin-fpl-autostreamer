# Devin FPL Autostreamer

An AI-powered Fantasy Premier League (FPL) autostreamer that researches live FPL data and Premier League news, highlights each piece of evidence on screen **before** speaking it with an offline neural TTS voice, enforces strict fact-level no-repeat deduplication, watches Twitch chat (filtering viewbot spam), and broadcasts to HLS or Restream → Twitch.

## Key Features
- **Synced visual-first narration (`director.py`, `stream.py`, `narrator.py`)**: drives Chrome over CDP (`--remote-debugging-port=29229`), highlights and scrolls to the exact evidence on screen before speaking, and refuses to narrate if the text isn't visible.
- **Strict fact-level no-repeat (`fpl_engine.py`)**: logs canonical fact IDs (and prefix `covers`) to `state/said.jsonl` *before* speaking so restarts or cross-page signals can never repeat the same fact. Never loops when out of fresh beats — writes `state/engine_state.json` (`dry`) instead.
- **Live FPL API research (`fpl_engine.py`)**: tracks gameweek deadlines, null-safe live match scores & clean-sheet status (`/api/fixtures/?event=N`), transfer/form/value leaders, injury/availability flags keyed by FPL element ID, and optional squad awareness (`FPL_ENTRY_ID`).
- **Multi-source Premier League news leads (`news.py`)**: pulls RSS feeds from BBC Sport (Premier League + per-club feeds), Sky Sports, and The Guardian, filters out non-Premier League sports/leagues, deduplicates similar headlines, extracts key sentences, and attaches the live FPL angle.
- **Real-time inbox & pause controls**: drop hand-written or chat-triggered beats into `state/inbox/*.json` (archived to `state/done/` after airing); pause with `touch state/PAUSE`.
- **Spam-filtered Twitch chat watcher (`twitch_chat.py`)**: connects anonymously via read-only Twitch IRC (`justinfanNNNNN`), filters viewbot spam, and logs real messages to `state/twitch_chat.jsonl`.
- **Local-first broadcasting (`restream.py`, `twitch.py`)**: preview locally on `http://localhost:8080` by default; pass `--go-live` (Linux) or `-GoLive` (Windows) to prepare Restream RTMP and set Twitch title/category (`Sports` by default).

## Requirements
- Python 3.10+, `ffmpeg` (with `libx264`), Google Chrome (with `--remote-debugging-port=29229`)
- Linux additionally needs an X display (`DISPLAY=:0`), `xdpyinfo`, and `xdotool`
- Python packages:
  ```bash
  pip install -r requirements.txt
  ```
- Optional offline neural voice (captions still work without it):
  ```bash
  pip install piper-tts
  mkdir -p ~/voices && cd ~/voices && python3 -m piper.download_voices en_GB-alan-medium
  ```
- Optional `cloudflared` for a temporary public HLS URL via `./run.sh`.

## Quick Start (Local Preview)

Copy `.env.example` to `.env` (never commit `.env` or `.secrets/`) and run a dry-run or local preview:

```bash
# Dry-run one research pass (prints fresh FPL + news beats without opening a browser)
python3 fpl_engine.py --once --dry-run

# Local preview on http://localhost:8080 (no RTMP broadcast)
./run_fpl.sh
```

On Windows:
```powershell
.\run_fpl.ps1
```

Stop all processes cleanly on Linux:
```bash
./stop.sh
```

## Going Live on Restream → Twitch

1. Create a Restream API app with `stream.read`, `channels.read`, and `channels.write` and redirect URI `http://127.0.0.1:8765/callback`.
2. Export `RESTREAM_CLIENT_ID` and `RESTREAM_CLIENT_SECRET`, then run once:
   ```bash
   python3 restream.py login
   ```
   OAuth tokens are stored in `.secrets/restream.json` (git-ignored).
3. Ensure Twitch is connected in your Restream dashboard.
4. Optional: export `TWITCH_CLIENT_ID` and a broadcaster `TWITCH_ACCESS_TOKEN` (`channel:manage:broadcast`) to automatically set the Twitch category (`Sports` by default) and tags.
5. Start the live broadcast:
   ```bash
   ./run_fpl.sh --go-live
   ```
   Or on Windows:
   ```powershell
   .\run_fpl.ps1 -GoLive
   ```

## Configuration

| Env Var | Default | Description |
| --- | --- | --- |
| `PORT` | `8080` | Local HTTP server port |
| `BIND_HOST` | `127.0.0.1` | Bind address (keep loopback unless intentionally exposing) |
| `AUTO_NARRATE` | `0` (in `run_fpl.*`) | Set `0` for scripted/engine shows so window-switch chatter stays off |
| `CDP_URL` | `http://localhost:29229` | Chrome DevTools Protocol endpoint |
| `VOICE` | `~/voices/en_GB-alan-medium.onnx` | Piper TTS voice model path |
| `FPL_ENTRY_ID` | — | Optional FPL entry ID for squad-aware commentary |
| `FPL_TEAM_NAME` | `Devin` | Display name used when referencing your squad |
| `FPL_NEWS_ENABLED` | `1` | Enable multi-source Premier League news leads (`news.py`) |
| `FPL_REFRESH_SECONDS` | `120` | Seconds between research passes |
| `TWITCH_CHANNEL` | — | Twitch channel name for read-only IRC chat logging |
| `TWITCH_CATEGORY` | `Sports` | Twitch broadcast category |
| `RTMP_URL` | — | Set automatically by `--go-live` / `-GoLive` via Restream |

## Running Tests
```bash
python3 -m unittest discover -s tests -v
```
