#!/usr/bin/env python3
"""Daily Giveaway Finder.

Checks giveaway / competition / freebie sources once a day, drops scams,
expired and already-seen items, and sends one digest (email and/or Telegram).
It never enters competitions for you: it only finds them.

Run:  python bot.py              (collect + send)
      python bot.py --dry-run    (collect + write digest.html, send nothing)
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import smtplib
import sys
import time
from dataclasses import dataclass, field
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import feedparser
import requests
import yaml
from dateutil import parser as dateparser

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
SEEN_PATH = ROOT / "data" / "seen.json"
DIGEST_HTML = ROOT / "data" / "digest.html"
DIGEST_TXT = ROOT / "data" / "digest.txt"
SEEN_KEEP_DAYS = 90
UA = "Mozilla/5.0 (compatible; GiveawayFinder/1.0; personal daily digest)"
TODAY = dt.date.today()


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
@dataclass
class Item:
    title: str
    link: str
    source: str
    type: str
    summary: str = ""
    published: dt.date | None = None
    end_date: dt.date | None = None
    countries: set[str] = field(default_factory=set)
    prize: str = ""
    local_state: list[str] | None = None

    @property
    def key(self) -> str:
        return normalize_url(self.link)

    @property
    def title_key(self) -> str:
        return re.sub(r"[^a-z0-9]", "", self.title.lower())[:60]


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def normalize_url(url: str) -> str:
    p = urlparse(url.strip())
    query = "&".join(
        q for q in p.query.split("&")
        if q and not q.lower().startswith(("utm_", "fbclid", "ref=", "aff", "gclid"))
    )
    host = p.netloc.lower().removeprefix("www.")
    return urlunparse((p.scheme.lower() or "https", host, p.path.rstrip("/"), "", query, ""))


def strip_html(text: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text or "", flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def to_date(value) -> dt.date | None:
    if not value or str(value).strip().upper() in {"N/A", "NONE", "NULL", ""}:
        return None
    if isinstance(value, time.struct_time):
        return dt.date(*value[:3])
    try:
        return dateparser.parse(str(value), dayfirst=False).date()
    except (ValueError, OverflowError, TypeError):
        return None


MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
END_PATTERNS = [
    # Ends 12/31/2026, Ends: 12-31-26, closing date 31/12/2026
    rf"(?:ends?|ending|closes?|closing(?: date)?|deadline|end date|expires?|until|thru|through)"
    rf"\s*(?:on|:|-)?\s*(\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}})",
    # Ends December 31, 2026 / Ends Dec 31
    rf"(?:ends?|ending|closes?|closing(?: date)?|deadline|end date|expires?|until|thru|through)"
    rf"\s*(?:on|:|-)?\s*({MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?(?:\s+\d{{4}})?)",
    # Closes 31st December 2026 (UK style)
    rf"(?:ends?|ending|closes?|closing(?: date)?|deadline|end date|expires?|until)"
    rf"\s*(?:on|:|-)?\s*(\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTHS},?(?:\s+\d{{4}})?)",
    # 2026-12-31
    r"(?:ends?|ending|closes?|closing(?: date)?|deadline|end date|expires?)\s*(?:on|:|-)?\s*(\d{4}-\d{2}-\d{2})",
]


def find_end_date(text: str, uk_style: bool = False) -> dt.date | None:
    low = text.lower()
    for pat in END_PATTERNS:
        m = re.search(pat, low)
        if not m:
            continue
        raw = re.sub(r"(\d)(st|nd|rd|th)", r"\1", m.group(1))
        try:
            d = dateparser.parse(raw, dayfirst=uk_style, default=dt.datetime(TODAY.year, 1, 1)).date()
        except (ValueError, OverflowError):
            continue
        # "Ends Jan 5" with no year, seen in December -> next year
        if not re.search(r"\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2}", raw) and d < TODAY - dt.timedelta(days=30):
            d = d.replace(year=d.year + 1)
        if TODAY - dt.timedelta(days=400) < d < TODAY + dt.timedelta(days=730):
            return d
    return None


COUNTRY_PATTERNS = {
    "Worldwide": r"\b(world ?wide|international(?:ly)?|global(?:ly)?|all countries|\[ww\]|\(ww\)|\bww\b|\[int\]|open to everyone)\b",
    "US": r"\b(usa|u\.s\.a?\.?|united states|us only|us residents|\[us\]|\(us\)|50 states|contiguous|lower 48|48 states|us/ca|us & ca|us and canada)\b|\bstates only\b",
    "CA": r"\b(canada|canadian|\[ca\]|\(ca\)|us/ca|us & ca|us and canada|excluding quebec)\b",
    "UK": r"\b(uk|u\.k\.|united kingdom|great britain|england|scotland|wales|\[uk\]|\(uk\))\b",
    "AU": r"\b(australia|australian|aus only|\[au\]|\(au\)|\[aus\])\b",
    "NZ": r"\b(new zealand|\[nz\]|\(nz\))\b",
    "IE": r"\b(ireland|irish|roi\b)\b",
    "IN": r"\b(india only|\[in\]|indian residents)\b",
}


def find_countries(text: str) -> set[str]:
    low = text.lower()
    found = {code for code, pat in COUNTRY_PATTERNS.items() if re.search(pat, low)}
    return found


def get(url: str, **kw) -> requests.Response:
    r = requests.get(url, headers={"User-Agent": UA}, timeout=30, **kw)
    r.raise_for_status()
    return r


# ----------------------------------------------------------------------------
# Fetchers (one per kind of source)
# ----------------------------------------------------------------------------
def fetch_rss(src: dict, url: str | None = None) -> list[Item]:
    resp = get(url or src["url"])
    feed = feedparser.parse(resp.content)
    items = []
    for e in feed.entries:
        tags = " ".join(t.get("term", "") for t in e.get("tags", []))
        body = strip_html(e.get("summary", "") or "")
        if e.get("content"):
            body = strip_html(" ".join(c.get("value", "") for c in e.content)) or body
        items.append(Item(
            title=strip_html(e.get("title", "")),
            link=e.get("link", ""),
            source=src["name"],
            type=src["type"],
            summary=(body + " " + tags).strip(),
            published=to_date(e.get("published_parsed") or e.get("updated_parsed")),
        ))
    return items


def fetch_reddit(src: dict) -> list[Item]:
    sub = src["url"]
    items = fetch_rss(src, f"https://www.reddit.com/r/{sub}/new/.rss?limit=50")
    for it in items:
        it.summary = it.summary.replace("[link]", "").replace("[comments]", "")
    return items


def fetch_wp_json(src: dict) -> list[Item]:
    data = get(src["url"]).json()
    items = []
    for p in data:
        title = strip_html(p.get("title", {}).get("rendered", ""))
        body = strip_html(p.get("content", {}).get("rendered", ""))
        items.append(Item(
            title=title,
            link=p.get("link", ""),
            source=src["name"],
            type=src["type"],
            summary=body,
            published=to_date(p.get("date")),
            end_date=to_date(p.get("end_date")),
            prize=p["fst_prize"] if isinstance(p.get("fst_prize"), str) else "",
        ))
    return items


def fetch_gamerpower(src: dict) -> list[Item]:
    data = get(src["url"]).json()
    items = []
    for g in data:
        if g.get("status", "Active") != "Active":
            continue
        worth = g.get("worth", "")
        items.append(Item(
            title=g.get("title", ""),
            link=g.get("open_giveaway_url") or g.get("gamerpower_url", ""),
            source=src["name"],
            type=src["type"],
            summary=f"{g.get('type', '')} on {g.get('platforms', '')}. {g.get('description', '')}",
            published=to_date(g.get("published_date")),
            end_date=to_date(g.get("end_date")),
            countries={"Worldwide"},
            prize=f"Normally {worth}" if worth and worth != "N/A" else "",
        ))
    return items


FETCHERS = {"rss": fetch_rss, "reddit": fetch_reddit, "wp_json": fetch_wp_json, "gamerpower": fetch_gamerpower}


# ----------------------------------------------------------------------------
# Pipeline
# ----------------------------------------------------------------------------
COMP_WORDS = re.compile(r"\b(win|winners?|contest|giveaway|sweepstakes|competition|prize draw|instant win)\b", re.I)


def enrich(item: Item, src: dict, cfg: dict | None = None) -> None:
    text = f"{item.title} {item.summary}"
    if item.type == "freebie" and COMP_WORDS.search(item.title):
        item.type = "competition"
    state = re.match(r"\s*\[(NSW|VIC|QLD|SA|WA|TAS|ACT|NT)(?:[/,\s]+[A-Z]+)*\]", item.title)
    if state and cfg and cfg.get("au_state"):
        item.local_state = re.findall(r"[A-Z]+", state.group(0))
    uk = src.get("country") in {"UK", "AU", "NZ", "IE"}
    if not item.end_date:
        item.end_date = find_end_date(text, uk_style=uk)
    if not item.countries:
        item.countries = find_countries(text)
    if not item.countries and src.get("country"):
        item.countries = {src["country"]}
    if not item.countries:
        item.countries = {"Unknown"}


def is_scam(item: Item, cfg: dict) -> str | None:
    text = f" {item.title} {item.summary} ".lower()
    for w in cfg.get("block_words", []):
        if re.search(r"(?<![a-z])" + re.escape(w.lower()) + r"(?![a-z])", text):
            return f"blocked word '{w}'"
    if item.type == "freebie":
        for w in cfg.get("freebie_block_words", []):
            if w.lower() in text:
                return f"not free: '{w}'"
    host = urlparse(item.link).netloc.lower().removeprefix("www.")
    if not item.link.startswith(("http://", "https://")):
        return "bad link"
    for d in cfg.get("block_domains", []):
        if host == d or host.endswith("." + d):
            return f"blocked domain {d}"
    return None


def keep(item: Item, cfg: dict, log: dict) -> bool:
    if not item.title or not item.link:
        return False
    if item.type not in cfg["include_types"]:
        return False
    if item.local_state and cfg.get("au_state") and cfg["au_state"] not in item.local_state:
        log["country"] += 1  # in-store freebie in another Australian state
        return False
    reason = is_scam(item, cfg)
    if reason:
        log["scam"] += 1
        return False
    if item.end_date and item.end_date < TODAY:
        log["expired"] += 1
        return False
    if not item.end_date and item.published and (TODAY - item.published).days > cfg["max_age_days"]:
        log["old"] += 1
        return False
    if not (item.countries & set(cfg["include_countries"])):
        log["country"] += 1
        return False
    return True


def load_seen() -> dict:
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text())
    return {}


def save_seen(seen: dict) -> None:
    cutoff = (TODAY - dt.timedelta(days=SEEN_KEEP_DAYS)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    SEEN_PATH.write_text(json.dumps(seen, indent=0, sort_keys=True))


def collect(cfg: dict) -> tuple[list[Item], dict]:
    log = {"fetched": 0, "scam": 0, "expired": 0, "old": 0, "country": 0, "seen": 0, "errors": []}
    seen = load_seen()
    out, keys, titles = [], set(), set()
    for src in cfg["sources"]:
        try:
            raw = FETCHERS[src["kind"]](src)
        except Exception as e:  # one bad source must not stop the rest
            log["errors"].append(f"{src['name']}: {type(e).__name__}: {str(e)[:120]}")
            continue
        log["fetched"] += len(raw)
        print(f"  {src['name']}: {len(raw)} items")
        for it in raw:
            enrich(it, src, cfg)
            if not keep(it, cfg, log):
                continue
            if it.key in seen or it.key in keys or it.title_key in titles:
                log["seen"] += 1
                continue
            keys.add(it.key)
            titles.add(it.title_key)
            out.append(it)
    return out, log


def mark_seen(items: list[Item]) -> None:
    seen = load_seen()
    for it in items:
        seen[it.key] = TODAY.isoformat()
    save_seen(seen)


# ----------------------------------------------------------------------------
# Digest
# ----------------------------------------------------------------------------
GROUP_ORDER = ["Open to you", "USA", "UK", "Canada", "Other countries", "Country not stated (check the rules)"]
NAMES = {"US": "USA", "UK": "UK", "CA": "Canada", "AU": "Australia", "NZ": "New Zealand",
         "IE": "Ireland", "IN": "India", "Worldwide": "Worldwide", "Unknown": "Not stated"}
TYPE_ICON = {"competition": "🏆", "freebie": "🎁", "free game": "🎮"}


def group_of(item: Item, home: set[str]) -> str:
    if item.countries & home:
        return "Open to you"
    if "US" in item.countries:
        return "USA"
    if "UK" in item.countries:
        return "UK"
    if "CA" in item.countries:
        return "Canada"
    if item.countries == {"Unknown"}:
        return "Country not stated (check the rules)"
    return "Other countries"


def sort_key(it: Item):
    return (it.end_date or dt.date.max, it.title.lower())


TYPE_ORDER = {"competition": 0, "freebie": 1, "free game": 2}


def build_groups(items: list[Item], cfg: dict) -> dict[str, list[Item]]:
    """Sections by country; inside each, competitions first, then freebies, then games.
    Each type has its own cap so one busy source can't crowd out the rest.
    Anything over the cap isn't marked as sent, so it shows up another day."""
    home = set(cfg["home_countries"])
    caps = cfg.get("max_per_type", {"competition": 20, "freebie": 12, "free game": 12})
    counts: dict[tuple[str, str], int] = {}
    groups: dict[str, list[Item]] = {g: [] for g in GROUP_ORDER}
    for it in sorted(items, key=sort_key):
        sec = group_of(it, home)
        n = counts.get((sec, it.type), 0)
        if n < caps.get(it.type, 12):
            counts[(sec, it.type)] = n + 1
            groups[sec].append(it)
    for g in groups.values():
        g.sort(key=lambda it: (TYPE_ORDER.get(it.type, 9), sort_key(it)))
    return {g: v for g, v in groups.items() if v}


def closes_text(it: Item) -> str:
    if not it.end_date:
        return "Closing date: see rules"
    days = (it.end_date - TODAY).days
    when = it.end_date.strftime("%a %d %b %Y")
    if days == 0:
        return f"Closes TODAY ({when})"
    if days <= 3:
        return f"Closes in {days} day{'s' if days > 1 else ''} ({when})"
    return f"Closes {when}"


def render_text(groups: dict, log: dict) -> str:
    total = sum(len(v) for v in groups.values())
    lines = [f"Daily Giveaway Digest - {TODAY:%A %d %B %Y}", f"{total} new giveaways found", ""]
    for g, items in groups.items():
        lines.append(f"== {g} ({len(items)}) ==")
        for it in items:
            where = ", ".join(NAMES.get(c, c) for c in sorted(it.countries))
            lines.append(f"{TYPE_ICON.get(it.type, '')} {it.title}")
            if it.prize:
                lines.append(f"   Prize: {it.prize}")
            lines.append(f"   {closes_text(it)} | Open to: {where} | via {it.source}")
            lines.append(f"   {it.link}")
        lines.append("")
    lines.append("Always read the official rules before entering. Never pay a fee or give bank details to claim a prize.")
    if log["errors"]:
        lines.append(f"(Sources that didn't respond today: {len(log['errors'])})")
    return "\n".join(lines)


def render_html(groups: dict, log: dict) -> str:
    total = sum(len(v) for v in groups.values())
    e = html.escape
    parts = [
        "<html><body style='font-family:Arial,sans-serif;max-width:720px;margin:auto;color:#222'>",
        f"<h2 style='margin-bottom:4px'>Daily Giveaway Digest</h2>",
        f"<div style='color:#666;margin-bottom:16px'>{TODAY:%A %d %B %Y} &middot; {total} new giveaways</div>",
    ]
    if not total:
        parts.append("<p>Nothing new today. The bot will check again tomorrow.</p>")
    for g, items in groups.items():
        parts.append(f"<h3 style='border-bottom:2px solid #eee;padding-bottom:4px'>{e(g)} ({len(items)})</h3>")
        for it in items:
            where = ", ".join(NAMES.get(c, c) for c in sorted(it.countries))
            urgent = it.end_date and (it.end_date - TODAY).days <= 3
            parts.append(
                "<div style='margin:0 0 14px 0'>"
                f"{TYPE_ICON.get(it.type, '')} <a href='{e(it.link)}' style='font-weight:bold;color:#1a5fb4'>{e(it.title)}</a><br>"
                + (f"<span style='color:#333'>Prize: {e(it.prize)}</span><br>" if it.prize else "")
                + f"<span style='font-size:13px;color:{'#c01c28' if urgent else '#555'}'>{e(closes_text(it))}</span>"
                f"<span style='font-size:13px;color:#555'> &middot; Open to: {e(where)} &middot; via {e(it.source)}</span>"
                "</div>"
            )
    parts.append(
        "<hr><p style='font-size:12px;color:#777'>Always read the official rules before entering. "
        "Real giveaways never ask you to pay a fee or give bank details to claim a prize."
        + (f" ({len(log['errors'])} source(s) didn't respond today.)" if log["errors"] else "")
        + "</p></body></html>"
    )
    return "".join(parts)


# ----------------------------------------------------------------------------
# Delivery (add a new sender here to support another channel)
# ----------------------------------------------------------------------------
def send_email(subject: str, text: str, html_body: str) -> None:
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ["EMAIL_USER"]
    password = os.environ["EMAIL_PASSWORD"]
    to = os.environ.get("EMAIL_TO") or user
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP(host, port, timeout=60) as s:
        s.starttls()
        s.login(user, password)
        s.sendmail(user, [a.strip() for a in to.split(",")], msg.as_string())
    print(f"Email sent to {to}")


def send_telegram(subject: str, text: str, html_body: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    api = f"https://api.telegram.org/bot{token}"
    if not chat_id:  # find the chat of whoever last messaged the bot
        updates = requests.get(f"{api}/getUpdates", timeout=30).json().get("result", [])
        chats = [u["message"]["chat"]["id"] for u in updates if "message" in u]
        if not chats:
            raise RuntimeError("Send any message to your Telegram bot first, then run again.")
        chat_id = chats[-1]
    chunk, chunks = "", []
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 3800:
            chunks.append(chunk)
            chunk = ""
        chunk += line + "\n"
    chunks.append(chunk)
    for c in chunks:
        r = requests.post(f"{api}/sendMessage", timeout=30,
                          data={"chat_id": chat_id, "text": c, "disable_web_page_preview": "true"})
        r.raise_for_status()
    print(f"Telegram: sent {len(chunks)} message(s)")


SENDERS = {"email": send_email, "telegram": send_telegram}


# ----------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="don't send or mark as seen")
    args = ap.parse_args()

    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    print(f"Checking {len(cfg['sources'])} sources...")
    items, log = collect(cfg)
    groups = build_groups(items, cfg)
    total = sum(len(v) for v in groups.values())
    text, html_body = render_text(groups, log), render_html(groups, log)
    DIGEST_HTML.parent.mkdir(parents=True, exist_ok=True)
    DIGEST_HTML.write_text(html_body, encoding="utf-8")
    DIGEST_TXT.write_text(text, encoding="utf-8")

    print(f"Fetched {log['fetched']}, kept {total}. Dropped: scam {log['scam']}, expired {log['expired']}, "
          f"old {log['old']}, other country {log['country']}, already sent {log['seen']}.")
    for err in log["errors"]:
        print("  source error:", err)

    if args.dry_run:
        print(f"Dry run: digest written to {DIGEST_HTML}\n")
        print(text)
        return 0

    subject = f"🎁 {total} new giveaways - {TODAY:%a %d %b}"
    methods = [m.strip() for m in os.environ.get("DELIVERY", cfg.get("delivery", "email")).split(",") if m.strip()]
    sent_any = False
    for m in methods:
        try:
            SENDERS[m](subject, text, html_body)
            sent_any = True
        except Exception as e:
            print(f"Could not send by {m}: {type(e).__name__}: {e}", file=sys.stderr)
    if sent_any:
        mark_seen([it for v in groups.values() for it in v])
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
