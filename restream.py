#!/usr/bin/env python3
"""Authenticate with Restream and prepare its connected Twitch channel for RTMP streaming."""
import argparse
import base64
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

API = "https://api.restream.io"
TOKEN_FILE = Path(os.environ.get("RESTREAM_TOKEN_FILE", ".secrets/restream.json"))


def request(path, *, method="GET", token=None, data=None, headers=None):
    body = json.dumps(data).encode() if data is not None else None
    hdr = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        hdr["Content-Type"] = "application/json"
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(API + path, data=body, headers=hdr, method=method)
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def load_tokens():
    if os.environ.get("RESTREAM_ACCESS_TOKEN"):
        return {"access_token": os.environ["RESTREAM_ACCESS_TOKEN"]}
    if not TOKEN_FILE.is_file():
        raise SystemExit("Restream is not connected. Run: python restream.py login")
    return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))


def save_tokens(tokens):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


def refresh(tokens):
    expires_at = tokens.get("saved_at", 0) + int(tokens.get("expires_in", 3600)) - 60
    if time.time() < expires_at or not tokens.get("refresh_token"):
        return tokens
    client_id = os.environ.get("RESTREAM_CLIENT_ID", "")
    client_secret = os.environ.get("RESTREAM_CLIENT_SECRET", "")
    form = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}).encode()
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    req = urllib.request.Request(API + "/oauth/token", data=form, headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        updated = json.load(response)
    updated["saved_at"] = time.time()
    save_tokens(updated)
    return updated


def access_token():
    return refresh(load_tokens())["access_token"]


def login():
    client_id = os.environ.get("RESTREAM_CLIENT_ID", "")
    client_secret = os.environ.get("RESTREAM_CLIENT_SECRET", "")
    redirect = os.environ.get("RESTREAM_REDIRECT_URI", "http://127.0.0.1:8765/callback")
    if not client_id or not client_secret:
        raise SystemExit("Set RESTREAM_CLIENT_ID and RESTREAM_CLIENT_SECRET from your Restream API application.")
    state = secrets.token_urlsafe(24)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result.update({k: v[0] for k, v in query.items()})
            ok = result.get("state") == state and bool(result.get("code"))
            message = b"Restream connected. You may close this tab." if ok else b"Restream login failed."
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers(); self.wfile.write(message)
        def log_message(self, *_):
            pass

    params = urllib.parse.urlencode({"response_type": "code", "client_id": client_id,
                                     "redirect_uri": redirect, "state": state})
    url = API + "/login?" + params
    print("Opening Restream authorization in your browser...")
    webbrowser.open(url)
    server = HTTPServer(("127.0.0.1", 8765), Callback)
    server.timeout = 300
    while "code" not in result and "error" not in result:
        server.handle_request()
    if result.get("state") != state or not result.get("code"):
        raise SystemExit("OAuth callback failed state validation or contained no code.")
    form = urllib.parse.urlencode({"grant_type": "authorization_code", "redirect_uri": redirect,
                                   "code": result["code"]}).encode()
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    req = urllib.request.Request(API + "/oauth/token", data=form, headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        tokens = json.load(response)
    tokens["saved_at"] = time.time()
    save_tokens(tokens)
    print("Restream connected; tokens saved outside Git tracking.")


def channels(token):
    payload = request("/v2/user/channels", token=token)
    return payload.get("channels", payload) if isinstance(payload, dict) else payload


def twitch_channel(token):
    matches = [c for c in channels(token) if "twitch" in json.dumps(c).lower()]
    if not matches:
        raise SystemExit("No Twitch destination is connected in Restream.")
    return matches[0]


def prepare(title):
    token = access_token()
    channel = twitch_channel(token)
    channel_id = channel["id"]
    request(f"/v2/user/channel/{channel_id}", method="PATCH", token=token, data={"active": True})
    request(f"/v2/user/channel-meta/{channel_id}", method="PATCH", token=token, data={"title": title})
    key = request("/v2/user/streamKey", token=token)["streamKey"]
    return "rtmp://live.restream.io/live/" + key


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login")
    prep = sub.add_parser("prepare")
    prep.add_argument("--title", default="Live FPL analysis with Devin")
    sub.add_parser("status")
    args = parser.parse_args()
    if args.command == "login": login()
    elif args.command == "prepare": print(prepare(args.title))
    else:
        token = access_token(); channel = twitch_channel(token)
        safe = {k: v for k, v in channel.items() if "key" not in k.lower() and "token" not in k.lower()}
        print(json.dumps(safe, indent=2))


if __name__ == "__main__":
    main()
