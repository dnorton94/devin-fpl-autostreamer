#!/usr/bin/env python3
"""Multi-source Premier League football news leads for synced FPL livestream beats.

Pulls reputable RSS feeds (BBC Sport PL + club feeds, Sky Sports, The Guardian), filters out
non-Premier League stories, extracts a headline + key article sentence, matches FPL players
by element ID, and attaches the live FPL angle (price, ownership, form, squad status).
"""
import email.utils
import hashlib
import html
import re
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/137.0 Safari/537.36"}
BBC = "https://feeds.bbci.co.uk/sport/football/"

CLUB_SLUGS = {
    "Man City": "manchester-city",
    "Man Utd": "manchester-united",
    "Spurs": "tottenham-hotspur",
    "Nott'm Forest": "nottingham-forest",
    "Wolves": "wolverhampton-wanderers",
    "Newcastle": "newcastle-united",
    "West Ham": "west-ham-united",
    "Brighton": "brighton-and-hove-albion",
    "Leeds": "leeds-united",
    "Ipswich": "ipswich-town",
    "Leicester": "leicester-city",
    "Hull": "hull-city",
    "Coventry": "coventry-city",
    "Sheffield Utd": "sheffield-united",
    "Luton": "luton-town",
    "Norwich": "norwich-city",
    "Burnley": "burnley",
}

TEAM_ALIASES = {
    "Man City": ["Manchester City", "Man City"],
    "Man Utd": ["Manchester United", "Man Utd", "Man United"],
    "Spurs": ["Tottenham Hotspur", "Tottenham", "Spurs"],
    "Nott'm Forest": ["Nottingham Forest", "Forest"],
    "Wolves": ["Wolverhampton Wanderers", "Wolverhampton", "Wolves"],
    "Brighton": ["Brighton & Hove Albion", "Brighton"],
    "Newcastle": ["Newcastle United", "Newcastle"],
    "West Ham": ["West Ham United", "West Ham"],
    "Leeds": ["Leeds United", "Leeds"],
    "Ipswich": ["Ipswich Town", "Ipswich"],
    "Leicester": ["Leicester City", "Leicester"],
    "Coventry": ["Coventry City", "Coventry"],
}

OFFTOPIC = re.compile(
    r"\b(?:Championship|League One|League Two|National League|boxing|boxer|WSL|"
    r"Women'?s|Scottish|SPL|Premiership rugby|cricket|rugby|tennis|darts|snooker|"
    r"Formula 1|F1|golf|heavyweight|NFL|NBA|MLB|NHL|UFC)\b",
    re.I,
)
INJURY_RE = re.compile(
    r"injur|hamstring|knee|ankle|groin|surgery|ruled out|sidelined|doubt|fitness|scan|setback|illness",
    re.I,
)
FORM_RE = re.compile(
    r"scor|goal|hat-trick|brilliant|shines|magic|star|winner|assist|in form|superb|dazzl|best",
    re.I,
)
BOSS_RE = re.compile(r"sack|manager|head coach|boss|appoint|press conference", re.I)
JUNK_RE = re.compile(
    r"Published|Skip to content|JavaScript|cookies|Copyright|BBC Homepage|Sign in|newsletter|Follow us",
    re.I,
)


def fetch(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def clean_html(text: str) -> str:
    text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def content_words(text: str) -> set[str]:
    return set(re.findall(r"[a-z']{4,}", text.lower()))


def is_offtopic(text: str) -> bool:
    return bool(OFFTOPIC.search(text))


def is_similar_headline(title: str, seen_word_sets: list[set[str]], threshold: float = 0.55) -> bool:
    w = content_words(title)
    if len(w) < 3:
        return False
    for prev in seen_word_sets:
        if not prev:
            continue
        overlap = len(w & prev) / min(len(w), len(prev))
        if overlap >= threshold:
            return True
    return False


def parse_rss_items(xml_text: str, source: str, max_age_seconds: int, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    items: list[dict] = []
    for raw_item in re.findall(r"<item>(.*?)</item>", xml_text, re.S):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", raw_item, re.S)
            return clean_html(m.group(1)) if m else ""

        link = tag("link").split("?")[0]
        title = tag("title")
        desc = tag("description")
        if not link or not title:
            continue
        try:
            ts = email.utils.parsedate_to_datetime(tag("pubDate")).timestamp()
        except Exception:
            ts = now
        if now - ts > max_age_seconds:
            continue
        items.append({"ts": ts, "source": source, "title": title, "desc": desc, "link": link})
    return items


def extract_article(html_text: str) -> tuple[str, list[str]]:
    body = re.sub(r"<(script|style|noscript|svg|nav|footer)[^>]*>.*?</\1>", " ", html_text, flags=re.S | re.I)
    h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S | re.I)
    h1 = clean_html(h1_match.group(1)) if h1_match else ""
    paras: list[str] = []
    for m in re.finditer(r"<p[^>]*>(.*?)</p>", body, re.S | re.I):
        p = clean_html(m.group(1))
        if len(p) >= 45 and not JUNK_RE.search(p):
            paras.append(p)
    return h1, paras


def first_sentence(paragraph: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“‘])", paragraph.strip())
    return parts[0] if parts else paragraph.strip()


class NewsEngine:
    def __init__(
        self,
        players_by_id: dict[int, dict],
        teams_by_id: dict[int, str],
        my_squad_ids: set[int] | None = None,
        max_age_hours: int = 36,
        team_name: str = "Devin",
    ) -> None:
        self.players = players_by_id
        self.teams = teams_by_id
        self.my_squad = my_squad_ids or set()
        self.max_age = max_age_hours * 3600
        self.team_name = team_name
        self.feeds = [
            ("BBC Sport", BBC + "premier-league/rss.xml"),
            ("BBC Sport", BBC + "rss.xml"),
            ("Sky Sports", "https://www.skysports.com/rss/12040"),
            ("The Guardian", "https://www.theguardian.com/football/premierleague/rss"),
        ]
        for tname in teams_by_id.values():
            slug = CLUB_SLUGS.get(tname, tname.lower().replace(" ", "-"))
            self.feeds.append(("BBC Sport", f"{BBC}teams/{slug}/rss.xml"))
        self.seen_links: set[str] = set()
        self.seen_headlines: list[set[str]] = []
        self.queue: list[dict] = []
        self.last_fetched = 0.0

    def match_team_ids(self, text: str) -> list[int]:
        matched: list[int] = []
        for tid, tname in self.teams.items():
            names = [tname] + TEAM_ALIASES.get(tname, [])
            if any(re.search(rf"\b{re.escape(n)}\b", text) for n in names):
                matched.append(tid)
        return matched

    def match_player_ids(self, text: str, team_ids: list[int]) -> list[int]:
        team_set = set(team_ids)
        scored: list[tuple[int, float, int]] = []
        for pid, p in self.players.items():
            full = f"{p.get('first_name', '')} {p.get('second_name', '')}".strip()
            web = p.get("web_name", "")
            full_hit = bool(full and len(full) >= 6 and re.search(rf"\b{re.escape(full)}\b", text))
            web_hit = bool(web and len(web) >= 4 and p.get("team") in team_set and re.search(rf"\b{re.escape(web)}\b", text))
            if full_hit or web_hit:
                own = float(p.get("selected_by_percent") or 0)
                in_squad = 1 if pid in self.my_squad else 0
                scored.append((in_squad, own, pid))
        scored.sort(reverse=True)
        return [pid for _, _, pid in scored]

    def refresh(self, force: bool = False) -> int:
        if not force and time.time() - self.last_fetched < 300:
            return len(self.queue)
        self.last_fetched = time.time()
        discovered: list[dict] = []
        for src, url in self.feeds:
            try:
                xml_text = fetch(url, timeout=8)
            except Exception:
                continue
            discovered.extend(parse_rss_items(xml_text, src, self.max_age))
        discovered.sort(key=lambda x: x["ts"], reverse=True)
        for item in discovered:
            if item["link"] in self.seen_links:
                continue
            self.seen_links.add(item["link"])
            if is_offtopic(item["title"] + " " + item["desc"]):
                continue
            if is_similar_headline(item["title"], self.seen_headlines):
                continue
            self.seen_headlines.append(content_words(item["title"]))
            self.queue.append(item)
        return len(self.queue)

    def next_beat(self, seen_fact_ids: set[str]) -> dict | None:
        self.refresh()
        while self.queue:
            item = self.queue.pop(0)
            fact_id = "news:" + hashlib.sha1(item["link"].encode()).hexdigest()[:10]
            if fact_id in seen_fact_ids:
                continue
            try:
                page_html = fetch(item["link"], timeout=10)
            except Exception:
                continue
            h1, paras = extract_article(page_html)
            headline = h1 or item["title"]
            if is_offtopic(headline + " " + item["title"] + " " + item["desc"]):
                continue
            text = " ".join([headline, item["desc"]] + paras[:12])
            team_ids = self.match_team_ids(text)
            player_ids = self.match_player_ids(text, team_ids)
            if not team_ids and not player_ids:
                continue

            lead_player = self.players[player_ids[0]] if player_ids else None
            names = []
            if lead_player:
                names += [lead_player["web_name"], lead_player.get("second_name", "")]
            for tid in team_ids:
                names.append(self.teams[tid])
                names.extend(TEAM_ALIASES.get(self.teams[tid], []))
            names = [n for n in names if n]

            quote_para = next(
                (p for p in paras[:15] if any(n in p for n in names) and p[:50] not in item["desc"]),
                paras[0] if paras else item["desc"],
            )
            quote = first_sentence(quote_para) if quote_para else ""

            fpl_angle = self._build_fpl_angle(text, lead_player, team_ids)
            evidence = f"{item['source']}: {headline}"
            analysis = f"{item['source']} reports: {headline}. "
            if quote and quote.lower() != headline.lower():
                analysis += f"{quote} "
            analysis += fpl_angle
            return {
                "fact_id": fact_id,
                "title": f"{item['source']} — Premier League lead",
                "evidence": evidence,
                "quote": quote,
                "analysis": analysis.strip(),
                "source": item["link"],
                "player_id": lead_player["id"] if lead_player else None,
                "team_ids": team_ids,
            }
        return None

    def _build_fpl_angle(self, text: str, player: dict | None, team_ids: list[int]) -> str:
        if player:
            price = player.get("now_cost", 0) / 10.0
            own = player.get("selected_by_percent", "0")
            form = player.get("form", "0.0")
            club = self.teams.get(player.get("team", -1), "")
            tag = f"He's in team {self.team_name}. " if player["id"] in self.my_squad else ""
            if INJURY_RE.search(text):
                return (
                    f"FPL angle: {player['web_name']} ({club}, £{price:.1f}m, {own}% owned) "
                    f"is an availability watch. {tag}Check confirmed team news before making a transfer."
                )
            if FORM_RE.search(text):
                return (
                    f"FPL angle: {player['web_name']} ({club}) sits at £{price:.1f}m with {own}% ownership "
                    f"and {form} form. {tag}Worth tracking ahead of the next deadline."
                )
            return (
                f"FPL angle: {player['web_name']} plays for {club} at £{price:.1f}m, owned by {own}% "
                f"with {form} form. {tag}"
            ).strip()

        club_names = [self.teams[tid] for tid in team_ids[:2] if tid in self.teams]
        mine = [
            p["web_name"]
            for pid, p in self.players.items()
            if pid in self.my_squad and p.get("team") in team_ids
        ]
        mine_note = f" We own {' and '.join(mine)} in team {self.team_name}." if mine else ""
        if BOSS_RE.search(text):
            return f"FPL angle: managerial news around {' and '.join(club_names)} can shift minutes and tactics fast.{mine_note}"
        return f"FPL angle: worth watching how this affects {' and '.join(club_names)} assets for the upcoming gameweek.{mine_note}"
