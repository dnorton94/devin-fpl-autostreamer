#!/usr/bin/env python3
"""Read-only anonymous Twitch IRC chat watcher with viewbot spam filtering.

Connects as `justinfanNNNNN` (no OAuth token required), logs real viewer messages to
`state/twitch_chat.jsonl`, and ignores common viewer-bot spam so it is never read on air.
"""
import json
import os
import random
import re
import socket
import sys
import time
from pathlib import Path

IRC_HOST = "irc.chat.twitch.tv"
IRC_PORT = 6667
STATE_DIR = Path(os.environ.get("FPL_STATE_DIR", "state"))
CHAT_LOG = Path(os.environ.get("TWITCH_CHAT_LOG", str(STATE_DIR / "twitch_chat.jsonl")))

SPAM_PATTERNS = re.compile(
    r"streamboo|best\s+viewers|buy\s+(?:viewers|followers|subs)|cheap\s+viewers|"
    r"promote\s+your\s+(?:channel|stream)|viewbot|bigfollows|streamelements\.com/giveaway|"
    r"want\s+to\s+become\s+famous",
    re.I,
)
PRIVMSG_RE = re.compile(r"^:([^!]+)![^ ]+ PRIVMSG #[^ ]+ :(.*)$")


def is_spam(username: str, message: str) -> bool:
    combined = f"{username} {message}"
    return bool(SPAM_PATTERNS.search(combined))


def parse_privmsg(line: str) -> tuple[str, str] | None:
    m = PRIVMSG_RE.match(line.strip())
    if not m:
        return None
    return m.group(1), m.group(2).strip()


def record_message(username: str, message: str, log_path: Path = CHAT_LOG) -> bool:
    if not message or is_spam(username, message):
        return False
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"user": username, "message": message, "at": time.time()}
    with log_path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")
    return True


def watch(channel: str) -> None:
    channel = channel.lstrip("#").lower()
    if not channel:
        raise SystemExit("Set TWITCH_CHANNEL or pass a channel name.")
    nick = f"justinfan{random.randint(10000, 99999)}"
    while True:
        try:
            with socket.create_connection((IRC_HOST, IRC_PORT), timeout=60) as sock:
                sock.sendall(f"NICK {nick}\r\nJOIN #{channel}\r\n".encode("utf-8"))
                print(f"[chat] watching #{channel} as {nick}", flush=True)
                buf = ""
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="replace")
                    while "\r\n" in buf:
                        line, buf = buf.split("\r\n", 1)
                        if line.startswith("PING "):
                            sock.sendall(("PONG " + line[5:] + "\r\n").encode("utf-8"))
                            continue
                        parsed = parse_privmsg(line)
                        if parsed and record_message(*parsed):
                            print(f"[chat] {parsed[0]}: {parsed[1]}", flush=True)
        except Exception as exc:
            print(f"[chat] reconnecting after error: {exc}", file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    watch(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("TWITCH_CHANNEL", ""))
