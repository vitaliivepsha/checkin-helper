"""What an untried beer would do for a user's badges: the label on festival and search lists.

A level badge is mentioned only when the beer completes its next level (left == 1) or leaves exactly one more to go
(left == 2) - more than that would label half a list. And only when the level computed from the local history agrees
with the real one Untappd reported (badge_index): where they differ the count behind "1 left" cannot be trusted, so
the badge is left out rather than guessed. Time-limited special badges are mentioned while they are running."""

import collections
import datetime

import badge_stats

MAX_LEFT = 2


def _brewery_countries(beers: dict) -> dict[str, str]:
    """{brewery: most common country} from the user's own history - festival lists and search results do not carry the
    country, and most breweries on them are ones the user has drunk before."""
    seen: dict[str, collections.Counter] = {}
    for beer in beers.values():
        brewery, country = (beer.get("brewery") or "").strip().lower(), beer.get("country")
        if brewery and country:
            seen.setdefault(brewery, collections.Counter())[country] += 1
    return {brewery: counts.most_common(1)[0][0] for brewery, counts in seen.items()}


def _trusted(row: dict, earned: dict) -> bool:
    if not earned:
        return True   # no real levels known for this user: the same numbers the badges screen shows
    entry = earned.get(row["name"])
    real = entry.get("level") if isinstance(entry, dict) else None
    if row["levels"] <= 1:
        return entry is None
    if entry is None:
        return row["level"] == 0
    return real == row["level"]


class Hints:
    def __init__(self, beers: dict, earned: dict, is_supporter: bool = False, today: datetime.date | None = None):
        self._today = today or datetime.date.today()
        self._countries = _brewery_countries(beers)
        self._rows = [
            row for row in badge_stats.compute_progress(beers, is_supporter=is_supporter)
            if not row["done"] and row["nextThreshold"] - row["current"] <= MAX_LEFT and _trusted(row, earned)
        ]

    def for_beer(self, style: str | None, brewery: str | None, name: str | None) -> dict:
        """{} or any of {"level": {"badge", "level", "left"}, "special": {"badge", "daysRemaining"}}."""
        country = self._countries.get((brewery or "").strip().lower(), "")
        out: dict = {}
        matches = badge_stats.badges_matching_beer(self._rows, style or "", country, name or "")
        if matches:
            best = min(matches, key=lambda r: (r["nextThreshold"] - r["current"], -r["level"], r["name"]))
            out["level"] = {"badge": best["name"], "level": best["level"] + 1, "left": best["nextThreshold"] - best["current"]}
        special = badge_stats.special_badges_for_beer(style or "", country, self._today)
        if special:
            out["special"] = min(special, key=lambda s: s["daysRemaining"])
        return out
