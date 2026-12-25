"""Reminders about Untappd's time-limited badges (special_badges.json), for the owner.

The catalogue updates itself (a daily routine commits new badges), but nothing said that a badge had appeared or was
about to end. Twice per badge at most: when it is first seen running, and again when LAST_CALL_DAYS or fewer are left.
Before either, the owner's own check-ins inside the badge's window are looked at (one or a few feed pages): a badge
already earned gets no message. Badges dismissed in the Mini App are skipped."""

import asyncio
import datetime
import html
import json
import os
import time
import zoneinfo
from email.utils import parsedate_to_datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

import badge_hints
import badge_stats
import festival_mode
import had_it_index
import i18n
import json_store
import special_badge_dismissals
import untappd_mcp
import user_tokens
import wishlist_items
from web_shared import ws

WARSAW = zoneinfo.ZoneInfo("Europe/Warsaw")
LAST_CALL_DAYS = 2
SEND_HOURS = range(10, 21)       # never wake the owner
CHECK_SECONDS = 3600
FEED_PAGES = 3                   # 25 check-ins each; a badge window is a week or two
MIN_QUOTA_REMAINING = 25         # leave the owner's token its reserve for live check-ins
SUGGESTIONS = 5
TAGS_SHOWN = 6

_path: str | None = None
_task: asyncio.Task | None = None


def init(data_dir: str) -> None:
    global _path
    _path = os.path.join(data_dir, "special_reminders.json")


def _load() -> dict:
    return json_store.load_json(_path, {}) if _path else {}


def _save(state: dict) -> None:
    tmp = _path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(state, ensure_ascii=False, indent=2))
    json_store.replace_file(tmp, _path)


def required_checkins(badge: dict) -> int:
    """Every badge seen so far asks for one check-in; a catalogue entry may say otherwise with "count"."""
    return max(1, int(badge.get("count") or 1))


def due(badges: list[dict], state: dict, dismissed: set, today: datetime.date) -> list[tuple[dict, str]]:
    """[(badge, "new" | "last")] that have something to say today."""
    out = []
    for badge in badges:
        name = badge["badge"]
        seen = state.get(name, {})
        if name in dismissed or seen.get("done"):
            continue
        days_left = (datetime.date.fromisoformat(badge["activeUntil"]) - today).days
        if not seen.get("announced"):
            out.append((badge, "new"))
        elif days_left <= LAST_CALL_DAYS and not seen.get("lastCall"):
            out.append((badge, "last"))
    return out


def count_qualifying(badge: dict, items: list[dict]) -> int:
    """How many of these check-ins (Untappd feed items) count for `badge`: inside its window (Warsaw dates) and of
    its style or brewery country."""
    start = datetime.date.fromisoformat(badge["activeFrom"])
    end = datetime.date.fromisoformat(badge["activeUntil"])
    count = 0
    for item in items:
        try:
            made = parsedate_to_datetime(item.get("created_at") or "").astimezone(WARSAW).date()
        except (TypeError, ValueError):
            continue
        style = (item.get("beer") or {}).get("beer_style") or ""
        country = (item.get("brewery") or {}).get("country_name") or ""
        if start <= made <= end and badge_stats.special_badge_matches(badge, style, country):
            count += 1
    return count


async def _checkins_since(owner_id: int, since: datetime.date) -> list[dict] | None:
    """The owner's check-ins back to `since`, or None when they cannot be read now (no token, no quota, an error)."""
    token = await user_tokens.get_token(owner_id)
    username = ((await user_tokens.get_profile(owner_id)) or {}).get("username")
    if not token or not username:
        return None
    try:
        if not ws._quota_allows(await untappd_mcp.get_untappd_api_usage(token), MIN_QUOTA_REMAINING):
            return None
        items: list[dict] = []
        max_id = None
        with untappd_mcp.caller("special_reminder"):
            for _ in range(FEED_PAGES):
                page = await untappd_mcp.get_user_checkins(token, username, limit=25, max_id=max_id)
                batch = (page.get("checkins") or {}).get("items", [])
                items.extend(batch)
                max_id = (page.get("pagination") or {}).get("max_id")
                if not batch or not max_id:
                    break
                try:
                    oldest = parsedate_to_datetime(batch[-1].get("created_at") or "").astimezone(WARSAW).date()
                except (TypeError, ValueError):
                    break
                if oldest < since:
                    break
        return items
    except untappd_mcp.UntappdMCPError as e:
        ws.logger.warning("special reminders: could not read check-ins: %s", e)
        return None


async def suggestions(owner_id: int, badge: dict) -> list[str]:
    """Beers within reach that would count: the personal list first, then - only while festival mode is on - the
    festival's beers. Any qualifying beer counts for these badges, drunk before or not."""
    candidates = [(it.get("name"), it.get("brewery"), it.get("style")) for it in await wishlist_items.list_items(owner_id)]
    if await festival_mode.is_enabled(owner_id):
        beers, _ = ws._festival_data_for(await ws._resolve_festival_key(owner_id))
        candidates += [(b.get("name"), b.get("brewery"), b.get("style")) for b in beers]
    countries = badge_hints._brewery_countries(await had_it_index.get_all_beers(owner_id))
    out: list[str] = []
    for name, brewery, style in candidates:
        country = countries.get((brewery or "").strip().lower(), "")
        if name and badge_stats.special_badge_matches(badge, style or "", country):
            label = f"{name} ({brewery})" if brewery else name
            if label not in out:
                out.append(label)
        if len(out) >= SUGGESTIONS:
            break
    return out


def _what(badge: dict) -> str:
    tags = [s.lstrip("=") for s in badge.get("styles", [])] or list(badge.get("countries", []))
    shown = ", ".join(tags[:TAGS_SHOWN])
    return f"{shown} +{len(tags) - TAGS_SHOWN}" if len(tags) > TAGS_SHOWN else shown


async def compose(owner_id: int, lang: str, badge: dict, kind: str, have: int | None, today: datetime.date) -> str:
    end = datetime.date.fromisoformat(badge["activeUntil"])
    name = html.escape(badge["badge"])
    if badge.get("sourceUrl"):
        name = f'<a href="{html.escape(badge["sourceUrl"])}">{name}</a>'
    days = (end - today).days
    lines = [
        i18n.t(lang, "special_last" if kind == "last" else "special_new", name=name),
        i18n.t(lang, "special_until_today" if days == 0 else "special_until", date=end.strftime("%d.%m"), days=days),
        i18n.t(lang, "special_need", what=html.escape(_what(badge)), count=required_checkins(badge)),
    ]
    if have is not None and required_checkins(badge) > 1:
        lines.append(i18n.t(lang, "special_progress", have=have, count=required_checkins(badge)))
    picks = await suggestions(owner_id, badge)
    if picks:
        lines.append(i18n.t(lang, "special_suggest") + "\n" + "\n".join(f"• {html.escape(p)}" for p in picks))
    return "\n".join(lines)


async def run_once(owner_id: int, now: datetime.datetime | None = None) -> int:
    """Sends what is due; returns how many messages went out."""
    now = now or datetime.datetime.now(WARSAW)
    if now.hour not in SEND_HOURS or ws._ptb_bot is None:
        return 0
    today = now.date()
    state = _load()
    pending = due(badge_stats.active_special_badges(today), state, await special_badge_dismissals.get_dismissed(owner_id), today)
    if not pending:
        return 0
    checkins = await _checkins_since(owner_id, min(datetime.date.fromisoformat(b["activeFrom"]) for b, _ in pending))
    lang = await user_tokens.get_language(owner_id) or "uk"
    sent = 0
    for badge, kind in pending:
        have = None if checkins is None else count_qualifying(badge, checkins)
        ends_today = badge["activeUntil"] == today.isoformat()
        if have is None and not ends_today:
            continue   # progress unknown: try again next hour rather than nag about a badge that may be earned
        entry = state.setdefault(badge["badge"], {})
        if have is not None and have >= required_checkins(badge):
            entry["done"] = True
            continue
        text = await compose(owner_id, lang, badge, kind, have, today)
        markup = None
        if ws._public_base_url:
            markup = InlineKeyboardMarkup([[InlineKeyboardButton(
                i18n.t(lang, "special_open"), web_app=WebAppInfo(url=f"{ws._public_base_url}/checkin"),
            )]])
        await ws._ptb_bot.send_message(chat_id=owner_id, text=text, parse_mode="HTML",
                                       disable_web_page_preview=True, reply_markup=markup)
        sent += 1
        entry["announced"] = entry.get("announced") or today.isoformat()
        if (datetime.date.fromisoformat(badge["activeUntil"]) - today).days <= LAST_CALL_DAYS:
            entry["lastCall"] = today.isoformat()
    _save(state)
    return sent


async def _loop() -> None:
    await asyncio.sleep(90)   # let the bot finish starting
    while True:
        try:
            await run_once(int(ws.AUTO_TOAST_OWNER_ID))
        except asyncio.CancelledError:
            raise
        except Exception:
            ws.logger.exception("special badge reminder failed")
        await asyncio.sleep(CHECK_SECONDS)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())
