"""The check-ins of one year, with their dates - for "my year in beer".

had_it_index knows every beer a user has had but not when. So for a user who asked for their year, the check-in feed
is walked back to 1 January (a page at a time, by webapp_server's year loop, on spare quota) and afterwards topped up
from the newest end. Stored per user: {"year", "done", "cursor", "topAt", "topCursor", "checkins": {id: record}}."""

import asyncio
import collections
import datetime
import json
import os
import time
import zoneinfo
from email.utils import parsedate_to_datetime

import json_store

WARSAW = zoneinfo.ZoneInfo("Europe/Warsaw")
TOP_UP_SECONDS = 6 * 3600     # how often a finished year looks for newer check-ins
TOP_N = 5

_path: str | None = None
_lock = asyncio.Lock()
_rotation = 0


def init(data_dir: str) -> None:
    global _path
    _path = os.path.join(data_dir, "year_log.json")


def _load() -> dict:
    return json_store.load_json(_path, {}) if _path else {}


def _save(data: dict) -> None:
    tmp = _path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    json_store.replace_file(tmp, _path)


def current_year(today: datetime.date | None = None) -> int:
    """The year the screen is about: during January still the one that just ended."""
    today = today or datetime.datetime.now(WARSAW).date()
    return today.year - 1 if today.month == 1 else today.year


def _fresh(year: int) -> dict:
    return {"year": year, "done": False, "cursor": None, "topAt": 0, "topCursor": None, "checkins": {}}


async def request(user_id: int, year: int) -> dict:
    """Marks that this user wants `year` collected (a new year starts over) and returns the entry."""
    async with _lock:
        data = _load()
        entry = data.get(str(user_id))
        if not entry or entry.get("year") != year:
            entry = data[str(user_id)] = _fresh(year)
            _save(data)
        return entry


async def next_job(now: float | None = None) -> tuple[int, int, int | None, str] | None:
    """(user_id, year, max_id, kind) of the next page to fetch, taking users in turn: "back" continues the walk to
    1 January, "top" looks for check-ins newer than the stored ones."""
    global _rotation
    now = now if now is not None else time.time()
    async with _lock:
        data = _load()
        users = sorted(data)
        for i in range(len(users)):
            uid = users[(_rotation + i) % len(users)]
            entry = data[uid]
            if not entry.get("done"):
                job = (int(uid), entry["year"], entry.get("cursor"), "back")
            elif entry.get("topCursor") or now - entry.get("topAt", 0) > TOP_UP_SECONDS:
                job = (int(uid), entry["year"], entry.get("topCursor"), "top")
            else:
                continue
            _rotation = (_rotation + i + 1) % len(users)
            return job
        return None


def _record(item: dict) -> list | None:
    """[unix time, bid, rating, beer, brewery, style, country] of a feed item."""
    beer, brewery = item.get("beer") or {}, item.get("brewery") or {}
    try:
        made = parsedate_to_datetime(item.get("created_at") or "").timestamp()
    except (TypeError, ValueError):
        return None
    return [int(made), beer.get("bid"), item.get("rating_score") or 0, beer.get("beer_name"), brewery.get("brewery_name"),
            beer.get("beer_style"), brewery.get("country_name")]


def _year_of(ts: float) -> int:
    return datetime.datetime.fromtimestamp(ts, WARSAW).year


async def record_page(user_id: int, year: int, items: list[dict], next_max_id: int | None, kind: str) -> None:
    async with _lock:
        data = _load()
        entry = data.get(str(user_id))
        if not entry or entry.get("year") != year:
            return
        checkins = entry["checkins"]
        reached_known = reached_before = False
        for item in items:
            cid, record = item.get("checkin_id"), _record(item)
            if cid is None or record is None:
                continue
            y = _year_of(record[0])
            if y < year:
                reached_before = True
                continue
            if str(cid) in checkins:
                reached_known = True
            if y == year:
                checkins[str(cid)] = record
        ended = not items or not next_max_id
        if kind == "back":
            entry["cursor"] = next_max_id
            if reached_before or ended:
                entry["done"], entry["cursor"], entry["topAt"] = True, None, time.time()
        else:
            if reached_known or reached_before or ended:
                entry["topCursor"], entry["topAt"] = None, time.time()
            else:
                entry["topCursor"] = next_max_id
        _save(data)


def summarize(checkins: dict) -> dict:
    """The numbers of the screen, from the stored records."""
    records = sorted(checkins.values())
    if not records:
        return {"checkins": 0}

    def top(index: int) -> list:
        counts = collections.Counter(r[index] for r in records if r[index])
        return [[name, n] for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_N]]

    rated = [r for r in records if r[2]]
    best, seen = [], set()
    for r in sorted(rated, key=lambda r: (-r[2], r[0])):
        if r[1] not in seen:
            seen.add(r[1])
            best.append({"name": r[3], "brewery": r[4], "rating": r[2], "bid": r[1]})
        if len(best) >= TOP_N:
            break
    months = [0] * 12
    days: collections.Counter = collections.Counter()
    for r in records:
        day = datetime.datetime.fromtimestamp(r[0], WARSAW).date()
        months[day.month - 1] += 1
        days[day] += 1
    busiest, busiest_n = max(days.items(), key=lambda kv: (kv[1], kv[0]))
    return {
        "checkins": len(records),
        "beers": len({r[1] for r in records if r[1]}),
        "breweries": len({r[4] for r in records if r[4]}),
        "styles": len({r[5] for r in records if r[5]}),
        "countries": len({r[6] for r in records if r[6]}),
        "avgRating": round(sum(r[2] for r in rated) / len(rated), 2) if rated else None,
        "topStyles": top(5), "topBreweries": top(4), "topCountries": top(6),
        "best": best, "months": months,
        "busiestDay": {"date": busiest.isoformat(), "count": busiest_n},
        "since": datetime.datetime.fromtimestamp(records[0][0], WARSAW).date().isoformat(),
    }


async def view(user_id: int, year: int) -> dict:
    entry = await request(user_id, year)
    return {"year": year, "complete": bool(entry.get("done")), "stats": summarize(entry["checkins"])}
