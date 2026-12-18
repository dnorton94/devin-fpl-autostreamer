#!/usr/bin/env python3
"""Close-to-real-time, fact-level-deduplicated FPL & football news research engine.

Key guarantees:
- Fact-level deduplication across pages/sources (logged BEFORE speaking so restarts cannot replay).
- Keyed by FPL element ID (never ambiguous web_name).
- Null-safe live match scores from /api/fixtures/?event=N with score-aware clean-sheet branching.
- Multi-source football news leads (BBC Sport, Sky Sports, The Guardian) via news.py.
- Real-time inbox beats (state/inbox/*.json) with `covers` fact prefixes and `state/PAUSE` support.
- Never loops or repeats when out of fresh facts; writes `state/engine_state.json` ("dry") instead.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from news import NewsEngine

API = "https://fantasy.premierleague.com/api"
STATE_DIR = Path(os.environ.get("FPL_STATE_DIR", "state"))
SAID_FILE = Path(os.environ.get("FPL_SAID_FILE", str(STATE_DIR / "said.jsonl")))
INBOX_DIR = STATE_DIR / "inbox"
DONE_DIR = STATE_DIR / "done"
PAUSE_FILE = STATE_DIR / "PAUSE"
ENGINE_STATE_FILE = STATE_DIR / "engine_state.json"

INTERVAL = int(os.environ.get("FPL_REFRESH_SECONDS", "120"))
ENTRY_ID = os.environ.get("FPL_ENTRY_ID", "").strip()
TEAM_NAME = os.environ.get("FPL_TEAM_NAME", "Devin")
NEWS_ENABLED = os.environ.get("FPL_NEWS_ENABLED", "1") == "1"
NEWS_MAX_AGE_HOURS = int(os.environ.get("FPL_NEWS_MAX_AGE_HOURS", "36"))
DIRECTOR = [sys.executable, str(Path(__file__).with_name("director.py"))]


def fetch_json(path: str):
    req = urllib.request.Request(API + path, headers={"User-Agent": "Devin-FPL-Autostreamer/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def canonical_fact_id(kind: str, *parts) -> str:
    """Normalize a fact key so the same underlying fact from different pages maps to one ID."""
    cleaned = [str(p).strip().lower().replace(" ", "_") for p in parts if p is not None and str(p).strip() != ""]
    return ":".join([kind.strip().lower(), *cleaned])


class FactLog:
    """Append-only fact log supporting exact IDs and prefix coverage (`covers`)."""

    def __init__(self, path: Path = SAID_FILE) -> None:
        self.path = path
        self.ids: set[str] = set()
        self.prefixes: set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("id"):
                self.ids.add(rec["id"])
            for pfx in rec.get("covers", ()):
                self.prefixes.add(pfx)

    def has(self, fact_id: str) -> bool:
        if fact_id in self.ids:
            return True
        return any(fact_id.startswith(pfx) for pfx in self.prefixes)

    def remember(self, fact_id: str, text: str, source: str, covers: list[str] | None = None) -> None:
        covers = list(covers or [])
        self.ids.add(fact_id)
        for pfx in covers:
            self.prefixes.add(pfx)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "id": fact_id,
            "text": text,
            "source": source,
            "covers": covers,
            "at": time.time(),
        }
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")


def write_engine_state(status: str, detail: str = "") -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ENGINE_STATE_FILE.write_text(
        json.dumps({"status": status, "detail": detail, "updated_at": time.time()}, indent=2),
        encoding="utf-8",
    )


def present_on_board(title: str, evidence: str, analysis: str, source: str, dry_run: bool = False) -> bool:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"title": title, "evidence": evidence, "analysis": analysis, "source": source})
    (STATE_DIR / "current.json").write_text(payload, encoding="utf-8")
    if dry_run:
        print(f"[dry-run] {title} | {evidence}\n  -> {analysis}", flush=True)
        return True
    port = os.environ.get("PORT", "8080")
    subprocess.run(DIRECTOR + ["open", f"http://localhost:{port}/research.html", ""], check=False)
    return subprocess.run(DIRECTOR + ["point", evidence, analysis], check=False).returncode == 0


def emit_beat(
    log: FactLog,
    fact_id: str,
    title: str,
    evidence: str,
    analysis: str,
    source: str,
    *,
    covers: list[str] | None = None,
    dry_run: bool = False,
) -> bool:
    if log.has(fact_id):
        return False
    # Log BEFORE speaking so a crash or restart can never replay a fact.
    log.remember(fact_id, analysis, source, covers=covers)
    present_on_board(title, evidence, analysis, source, dry_run=dry_run)
    return True


def build_fixture_beat(fixture: dict, teams: dict[int, str], event_id: int) -> dict | None:
    """Create a null-safe, score-aware beat for an active or finished fixture."""
    started = bool(fixture.get("started"))
    finished = bool(fixture.get("finished") or fixture.get("finished_provisional"))
    if not started and not finished:
        return None
    home = teams.get(fixture["team_h"], f"Team {fixture['team_h']}")
    away = teams.get(fixture["team_a"], f"Team {fixture['team_a']}")
    # Right after kickoff FPL sets started=true while scores are still null — default to 0.
    hs = 0 if fixture.get("team_h_score") is None else int(fixture["team_h_score"])
    as_ = 0 if fixture.get("team_a_score") is None else int(fixture["team_a_score"])
    phase = "ft" if finished else "live"
    fact_id = canonical_fact_id("fixture", event_id, fixture["id"], phase, f"{hs}-{as_}")
    evidence = f"{home} {hs} - {as_} {away}"
    if finished:
        status_phrase = "Full time"
    else:
        mins = fixture.get("minutes") or 0
        status_phrase = f"Underway ({mins}')" if mins else "Underway"
    cs_notes = []
    if hs == 0 and as_ == 0:
        cs_notes.append("Both defences still hold clean sheets.")
    elif hs > 0 and as_ == 0:
        cs_notes.append(f"{home} lead and still hold a clean sheet; {away}'s clean sheet is gone.")
    elif as_ > 0 and hs == 0:
        cs_notes.append(f"{away} lead and still hold a clean sheet; {home}'s clean sheet is gone.")
    else:
        cs_notes.append("Both clean sheets are already gone.")
    analysis = f"{status_phrase}: {home} {hs} - {as_} {away}. {' '.join(cs_notes)}"
    return {
        "fact_id": fact_id,
        "title": f"Gameweek {event_id} match update",
        "evidence": evidence,
        "analysis": analysis,
        "source": "https://fantasy.premierleague.com/fixtures",
    }


def drain_inbox(log: FactLog, dry_run: bool = False) -> int:
    """Process hand-written or chat-triggered beats dropped into state/inbox/*.json."""
    if not INBOX_DIR.is_dir():
        return 0
    DONE_DIR.mkdir(parents=True, exist_ok=True)
    aired = 0
    for path in sorted(INBOX_DIR.glob("*.json")):
        if PAUSE_FILE.exists():
            break
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        fact_id = item.get("fact_id") or item.get("key") or f"inbox:{path.stem}"
        title = item.get("title", "Live desk update")
        evidence = item.get("evidence", title)
        analysis = item.get("analysis") or item.get("line", "")
        source = item.get("source", "https://fantasy.premierleague.com/")
        covers = item.get("covers") or []
        if analysis and emit_beat(log, fact_id, title, evidence, analysis, source, covers=covers, dry_run=dry_run):
            aired += 1
        path.rename(DONE_DIR / path.name)
    return aired


def load_my_squad(event_id: int) -> set[int]:
    if not ENTRY_ID:
        return set()
    try:
        picks = fetch_json(f"/entry/{ENTRY_ID}/event/{event_id}/picks/")
        return {p["element"] for p in picks.get("picks", [])}
    except Exception:
        return set()


def run_pass(log: FactLog, news_engine: NewsEngine | None = None, dry_run: bool = False) -> tuple[int, NewsEngine | None]:
    if PAUSE_FILE.exists():
        write_engine_state("paused", "PAUSE file present")
        return 0, news_engine

    aired = drain_inbox(log, dry_run=dry_run)
    data = fetch_json("/bootstrap-static/")
    players_list = data["elements"]
    players_by_id = {p["id"]: p for p in players_list}
    teams = {t["id"]: t["name"] for t in data["teams"]}
    event = next((e for e in data["events"] if e.get("is_current")), None) or next(
        e for e in data["events"] if e.get("is_next")
    )
    event_id = event["id"]
    my_squad = load_my_squad(event_id)

    # 1. Deadline beat
    deadline = event["deadline_time"]
    if emit_beat(
        log,
        canonical_fact_id("deadline", event_id, deadline),
        f"Gameweek {event_id} deadline",
        f"GW{event_id} deadline: {deadline}",
        f"Gameweek {event_id} has a deadline of {deadline}. Lock transfers only after confirmed team news.",
        "https://fantasy.premierleague.com/fixtures",
        dry_run=dry_run,
    ):
        aired += 1

    # 2. Live fixture updates (null-safe scores)
    try:
        fixtures = fetch_json(f"/fixtures/?event={event_id}")
    except Exception:
        fixtures = []
    for fix in fixtures:
        if PAUSE_FILE.exists():
            break
        fb = build_fixture_beat(fix, teams, event_id)
        if fb and emit_beat(
            log, fb["fact_id"], fb["title"], fb["evidence"], fb["analysis"], fb["source"], dry_run=dry_run
        ):
            aired += 1

    # 3. Market signals (canonical fact IDs prevent cross-page duplicates)
    signals = (
        ("transfers_in_event", "transfers_in", "most transferred in"),
        ("transfers_out_event", "transfers_out", "most transferred out"),
        ("form", "form", "best recent form"),
        ("value_form", "value_form", "best form value"),
    )
    for field, canon, label in signals:
        if PAUSE_FILE.exists():
            break
        top = max(players_list, key=lambda p: float(p.get(field) or 0))
        value = top[field]
        fact_id = canonical_fact_id(canon, event_id, top["id"])
        evidence = f"{top['web_name']} ({teams[top['team']]}) — {label}: {value}"
        squad_tag = f" He is in team {TEAM_NAME}." if top["id"] in my_squad else ""
        analysis = (
            f"{top['web_name']} leads the {label} table at {value}. "
            f"Check {teams[top['team']]}'s upcoming fixtures and £{top['now_cost'] / 10:.1f}m price before moving.{squad_tag}"
        )
        if emit_beat(
            log,
            fact_id,
            "Live FPL market signal",
            evidence,
            analysis,
            "https://fantasy.premierleague.com/statistics",
            covers=[f"{canon}:{event_id}:{top['id']}"],
            dry_run=dry_run,
        ):
            aired += 1

    # 4. Player availability / injury news (keyed by element id)
    for p in players_list:
        if PAUSE_FILE.exists():
            break
        chance = p.get("chance_of_playing_next_round")
        if chance is not None and chance < 100 and (float(p.get("selected_by_percent") or 0) >= 3.0 or p["id"] in my_squad):
            news_txt = (p.get("news") or "availability concern").strip()
            news_hash = hashlib.sha1(news_txt.encode()).hexdigest()[:10]
            fact_id = canonical_fact_id("availability", p["id"], news_hash)
            evidence = f"{p['web_name']} ({teams[p['team']]}) — {news_txt}"
            squad_tag = f" That directly affects team {TEAM_NAME}." if p["id"] in my_squad else ""
            analysis = (
                f"{p['web_name']} is flagged at {chance}% chance: {news_txt}. "
                f"Wait for final press conferences and keep bench cover ready.{squad_tag}"
            )
            if emit_beat(
                log,
                fact_id,
                "Player availability update",
                evidence,
                analysis,
                "https://fantasy.premierleague.com/team-news",
                dry_run=dry_run,
            ):
                aired += 1

    # 5. Multi-source football news leads (BBC Sport, Sky Sports, Guardian)
    if NEWS_ENABLED and not PAUSE_FILE.exists():
        if news_engine is None:
            news_engine = NewsEngine(
                players_by_id,
                teams,
                my_squad_ids=my_squad,
                max_age_hours=NEWS_MAX_AGE_HOURS,
                team_name=TEAM_NAME,
            )
        else:
            news_engine.players = players_by_id
            news_engine.teams = teams
            news_engine.my_squad = my_squad
        for _ in range(3):
            if PAUSE_FILE.exists():
                break
            nb = news_engine.next_beat(log.ids)
            if not nb:
                break
            if emit_beat(
                log,
                nb["fact_id"],
                nb["title"],
                nb["evidence"],
                nb["analysis"],
                nb["source"],
                dry_run=dry_run,
            ):
                aired += 1

    write_engine_state("live" if aired else "dry", f"aired {aired} fresh beat(s)")
    return aired, news_engine


def main() -> None:
    once = "--once" in sys.argv
    dry_run = "--dry-run" in sys.argv
    log = FactLog()
    news_engine = None
    while True:
        try:
            _, news_engine = run_pass(log, news_engine=news_engine, dry_run=dry_run)
        except Exception as exc:
            print(f"[fpl] {exc}", file=sys.stderr, flush=True)
        if once:
            return
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
