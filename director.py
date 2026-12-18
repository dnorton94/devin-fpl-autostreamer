#!/usr/bin/env python3
"""Drive the on-stream browser so the narrator only talks about what viewers can see.

Needs Chrome with --remote-debugging-port (CDP_URL, default http://localhost:29229) and the stream server running.

    ./director.py open URL ["line spoken while it loads"]
    ./director.py look                         # print the text currently visible on screen
    ./director.py point "exact phrase" "line"  # highlight + centre the phrase, then talk about it
    ./director.py scroll [PIXELS] ["line"]
    ./director.py chat "line"                  # talk to chat without changing the screen

Every command returns only once its line has been spoken. `point` refuses to speak (exit 2) if the phrase isn't on the
page, so the voice can never describe something that isn't showing.
"""
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

import websockets

CDP_URL = os.environ.get("CDP_URL", "http://localhost:29229")
SAY_URL = f"http://127.0.0.1:{os.environ.get('PORT', '8080')}/api/say"
WINDOW = os.environ.get("SOURCE_WINDOW", "")
SKIP_TABS = ("notes.html",)
CLEANUP = ("#siteNotice,#centralNotice,.cn-fundraising,.frb,.mwe-popups,"
           "[id*=cookie i][class*=banner i],[class*=cookie-banner i]")

HIGHLIGHT_JS = """(() => {
  document.querySelectorAll('mark.director-hl').forEach(m => m.replaceWith(...m.childNodes));
  document.body.normalize();
  const sel = getSelection();
  sel.removeAllRanges();
  if (!window.find(%s, false, false, true)) return false;
  const range = sel.getRangeAt(0);
  const mark = document.createElement('mark');
  mark.className = 'director-hl';
  mark.style.cssText = 'background:#ffe14d;color:#000;outline:3px solid #ffb300;border-radius:3px;'
    + 'box-shadow:0 0 0 6px rgba(255,200,0,.35);transition:box-shadow .4s';
  try { range.surroundContents(mark); } catch (e) { mark.appendChild(range.extractContents()); range.insertNode(mark); }
  sel.removeAllRanges();
  const r = mark.getBoundingClientRect();
  scrollBy({ top: r.top - innerHeight / 3, behavior: 'smooth' });
  return true;
})()"""

ON_SCREEN_JS = """(() => {
  const r = document.querySelector('mark.director-hl')?.getBoundingClientRect();
  return !!r && r.top >= 0 && r.bottom <= innerHeight;
})()"""

LOOK_JS = """(() => {
  const seen = new Set(), out = [];
  for (const el of document.querySelectorAll('h1,h2,h3,p,li,td,figcaption,blockquote')) {
    const r = el.getBoundingClientRect();
    if (r.bottom < 0 || r.top > innerHeight || !r.height) continue;
    const t = el.innerText.trim().replace(/\\s+/g, ' ');
    if (t && !seen.has(t) && ![...seen].some(s => s.includes(t))) { seen.add(t); out.push(t); }
  }
  return location.href + '\\n' + document.title + '\\n---\\n' + out.join('\\n');
})()"""


def say(text: str) -> None:
    req = urllib.request.Request(SAY_URL, data=json.dumps({"text": text, "wait": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()


def speaking(text: str) -> threading.Thread:
    thread = threading.Thread(target=say if text else lambda _: None, args=(text,), daemon=True)
    thread.start()
    return thread


def tab() -> dict:
    tabs = json.load(urllib.request.urlopen(f"{CDP_URL}/json/list"))
    pages = [t for t in tabs if t["type"] == "page" and not any(s in t["url"] for s in SKIP_TABS)]
    return next((t for t in pages if "localhost:8080/research.html" in t["url"]), pages[0])


async def cdp(method: str, **params):
    async with websockets.connect(tab()["webSocketDebuggerUrl"], max_size=None) as ws:
        await ws.send(json.dumps({"id": 1, "method": method, "params": params}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") == 1:
                return msg.get("result", {})


def js(expr: str):
    return asyncio.run(cdp("Runtime.evaluate", expression=expr, returnByValue=True)).get("result", {}).get("value")


def xdo(*args: str) -> None:
    subprocess.run(["xdotool", *args], check=True)


def park_mouse() -> None:
    """Keep the pointer off the page so link previews / hover cards don't cover what's being discussed."""
    if sys.platform == "win32":
        return
    height = subprocess.run(["xdotool", "getdisplaygeometry"], capture_output=True, text=True).stdout.split()[-1]
    xdo("mousemove", "0", str(int(height) // 2))


def open_url(url: str, line: str) -> None:
    voice = speaking(line)
    if WINDOW and sys.platform != "win32":
        xdo("windowactivate", "--sync", WINDOW)
        park_mouse()
        xdo("key", "ctrl+l")
        time.sleep(0.4)
        xdo("type", "--delay", "30", url)
        time.sleep(0.4)
        xdo("key", "Return")
    else:
        asyncio.run(cdp("Page.navigate", url=url if "://" in url else f"https://{url}"))
    time.sleep(1.5)
    for _ in range(40):
        if js("document.readyState") == "complete":
            break
        time.sleep(0.25)
    js(f"document.querySelectorAll({json.dumps(CLEANUP)}).forEach(e => e.remove())")
    voice.join()
    time.sleep(1.5)


def point(phrase: str, line: str) -> int:
    park_mouse()
    if not js(HIGHLIGHT_JS % json.dumps(phrase)):
        print(f"not on page: {phrase!r}", file=sys.stderr)
        return 2
    time.sleep(1.2)
    if not js(ON_SCREEN_JS):
        js("document.querySelector('mark.director-hl').scrollIntoView({block: 'center'})")
        time.sleep(0.5)
    say(line)
    time.sleep(0.6)
    return 0


def main(argv: list[str]) -> int:
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "open" and args:
        open_url(args[0], args[1] if len(args) > 1 else "")
    elif cmd == "look":
        print(js(LOOK_JS))
    elif cmd == "point" and len(args) == 2:
        return point(*args)
    elif cmd == "scroll":
        voice = speaking(args[1] if len(args) > 1 else "")
        park_mouse()
        js(f"scrollBy({{top: {int(args[0]) if args else 600}, behavior: 'smooth'}})")
        time.sleep(1.5)
        voice.join()
    elif cmd == "chat" and args:
        say(args[0])
        time.sleep(0.4)
    else:
        print(__doc__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
