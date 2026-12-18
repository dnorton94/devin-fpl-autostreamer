#!/usr/bin/env python3
"""Make the stream narrator speak and wait until the line has been spoken.

    ./say.py "Hey chat, let's look at black holes"      # blocks until spoken
    ./say.py --no-wait "Queued line"                     # returns immediately
"""
import json
import os
import sys
import urllib.request

args = sys.argv[1:]
wait = "--no-wait" not in args
text = " ".join(a for a in args if a != "--no-wait") or sys.stdin.read()
req = urllib.request.Request(
    f"http://127.0.0.1:{os.environ.get('PORT', '8080')}/api/say",
    data=json.dumps({"text": text, "wait": wait}).encode(),
    headers={"Content-Type": "application/json"},
)
urllib.request.urlopen(req, timeout=120).read()
