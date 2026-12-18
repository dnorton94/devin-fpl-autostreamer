#!/usr/bin/env python3
"""Set Twitch title/category using an existing broadcaster OAuth token."""
import json
import os
import sys
import urllib.parse
import urllib.request

API = "https://api.twitch.tv/helix"
DEFAULT_CATEGORY = "Sports"


def call(path, *, method="GET", data=None):
    token = os.environ.get("TWITCH_ACCESS_TOKEN")
    client_id = os.environ.get("TWITCH_CLIENT_ID")
    if not token or not client_id:
        raise SystemExit(
            "Set TWITCH_ACCESS_TOKEN and TWITCH_CLIENT_ID (scope: channel:manage:broadcast)."
        )
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(
        API + path,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Client-Id": client_id,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def configure(title, category=DEFAULT_CATEGORY):
    user = call("/users")["data"][0]
    query = urllib.parse.urlencode({"query": category})
    results = call("/search/categories?" + query).get("data", [])
    exact = next((x for x in results if x["name"].lower() == category.lower()), None)
    if not exact:
        raise SystemExit(f"Twitch category not found: {category}")
    call(
        "/channels?" + urllib.parse.urlencode({"broadcaster_id": user["id"]}),
        method="PATCH",
        data={
            "title": title,
            "game_id": exact["id"],
            "tags": ["FPL", "FantasyFootball", "PremierLeague", "AI"],
        },
    )
    print(f"Twitch configured: {title} [{exact['name']}]")


if __name__ == "__main__":
    configure(
        sys.argv[1] if len(sys.argv) > 1 else "AI manages my FPL team LIVE | Team news, transfers & picks",
        os.environ.get("TWITCH_CATEGORY", DEFAULT_CATEGORY),
    )
