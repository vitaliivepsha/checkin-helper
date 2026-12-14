"""Outcome log for the Untappd Lens userscript's lookups (webapp_server's
/api/lens/lookup): ONE aggregated record per distinct (brewery, shop title),
holding the latest FINAL result - matched / no results / ambiguous / error -
and how many times it was looked up.

Why it exists: bot_log.txt records every intermediate query variant the
resolver tries, so "misses" there are mostly the resolver working through
fallbacks (thousands of lines for far fewer real products), and a WRONG
match - the worst failure, another beer's rating shown with full confidence -
never appears in any log at all. This keeps the final outcome per product,
plus how the match relates to the shop title (beer_match.classify_match), so
a review can start from the two lists that matter: products that stayed
unmatched, and matches that look suspicious. See report() and
webapp_server.handle_lens_report.

Same module shape as the other JSON stores (module-level _path/_lock, atomic
tmp-file + os.replace writes), with an in-memory mirror since every shop page
view updates it."""

import asyncio
import json
import os

import json_store
import time

import beer_match

_path: str | None = None
_lock = asyncio.Lock()
_mirror: dict | None = None
MAX_ENTRIES = 20000
STALE_AFTER_SECONDS = 14 * 24 * 3600  # re-check a product that matched this long ago
MAX_CANDIDATES_KEPT = 5
# Matches at least this many words apart from the shop title are worth a look.
SUSPICIOUS_DELTA = 3


def init(data_dir: str) -> None:
    global _path, _mirror
    _path = os.path.join(data_dir, "lens_log.json")
    _mirror = None


def _load() -> dict:
    global _mirror
    if _mirror is not None:
        return _mirror
    _mirror = json_store.load_json(_path, {})   # assigned only after a successful read: an unreadable file raises
    return _mirror


def _save() -> None:
    tmp = _path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(_mirror, ensure_ascii=False, separators=(",", ":")))
    json_store.replace_file(tmp, _path)


def _key(brewery: str, name: str) -> str:
    return f"{beer_match.scan_norm(brewery)}|{beer_match.scan_norm(name)}"


def _clean_url(value) -> str:
    """A shop page link as sent by the userscript or the crawl: https only, bounded, no whitespace."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if value.startswith("https://") and len(value) <= 300 and not any(c.isspace() for c in value) else ""


def _note_source(entry: dict, item: dict) -> None:
    """Where this shop title was seen: the shop's name (up to 3 kept) and the last product link
    (`shopUrl`) - the review queue's "source"."""
    shop = _clean_label(item.get("shop"))
    if shop and shop not in entry.setdefault("shops", []) and len(entry["shops"]) < 3:
        entry["shops"].append(shop)
    link = _clean_url(item.get("url") or item.get("page"))
    if link:
        entry["shopUrl"] = link


def _clean_label(value) -> str:
    return value.strip()[:60] if isinstance(value, str) else ""


def _probable_brief(probable: dict | None) -> dict | None:
    if not isinstance(probable, dict) or probable.get("bid") is None:
        return None
    return {k: probable.get(k) for k in ("bid", "name", "brewery", "style", "rating", "ratingCount")}


def _candidate_list(candidates) -> list[dict] | None:
    """The first few lookalikes the search found (bid, name, brewery) - the review queue's options."""
    out = [
        {"bid": c.get("bid"), "name": c.get("name"), "brewery": c.get("brewery")}
        for c in (candidates or [])[:3] if isinstance(c, dict) and c.get("bid") is not None and c.get("name")
    ]
    return out or None


def _is_suspicious(e: dict) -> bool:
    return e.get("outcome") == "matched" and (
        e.get("matchKind") == "different"
        or (e.get("matchKind") in ("candidate_longer", "query_longer") and e.get("delta", 0) >= SUSPICIOUS_DELTA)
    )


def _outcome(result: dict) -> str:
    if result.get("error"):
        return "error"
    if result.get("matched"):
        return "matched"
    return "ambiguous" if result.get("candidates") else "no_results"


async def record(items: list, results: list[dict], source: str = "lens") -> None:
    """items[i] is the {name, brewery} the shop page sent, results[i] what the
    lookup returned for it (same order). source "lens" = a real page view
    (counts toward `count`, i.e. someone looked at it); "crawl" = the daily
    shop crawl (counts toward `crawlSeen` only), so products people actually
    open rank above ones only the crawler has seen."""
    now = int(time.time())
    async with _lock:
        data = _load()
        for item, result in zip(items, results):
            if not isinstance(item, dict) or not isinstance(result, dict):
                continue
            name = (item.get("name") or "").strip()
            brewery = (item.get("brewery") or "").strip()
            if not name:
                continue
            outcome = _outcome(result)
            match_kind, delta = (None, 0)
            if outcome == "matched":
                match_kind, delta = beer_match.classify_match(name, brewery, result.get("name") or "")
            entry = data.get(_key(brewery, name))
            if entry is None:
                entry = data[_key(brewery, name)] = {"count": 0, "crawlSeen": 0, "firstSeen": now}
            elif entry.get("outcome") != outcome or entry.get("bid") != result.get("bid"):
                entry["previous"] = {"outcome": entry.get("outcome"), "bid": entry.get("bid"), "until": now}
            entry.update({
                "queryName": name, "queryBrewery": brewery, "outcome": outcome,
                "matchKind": match_kind, "delta": delta,
                "bid": result.get("bid") if outcome == "matched" else None,
                "matchedName": result.get("name") if outcome == "matched" else None,
                "matchedBrewery": result.get("brewery") if outcome == "matched" else None,
                "candidates": [c.get("name") for c in (result.get("candidates") or [])[:MAX_CANDIDATES_KEPT]],
                "lastSeen": now, "resolvedAt": now, "matcherVersion": beer_match.MATCHER_VERSION,
                "via": result.get("via") or None if outcome == "matched" else None,
                "probable": _probable_brief(result.get("probable")) if outcome != "matched" else None,
                "candidateList": _candidate_list(result.get("candidates")) if outcome != "matched" else None,
            })
            entry.pop("recheck", None)  # a fresh result answers a review decision (see mark_recheck)
            if source == "crawl":
                entry["crawlSeen"] = entry.get("crawlSeen", 0) + 1
                entry["lastCrawl"] = now
            elif source == "recheck":
                pass  # re-resolving an old entry says nothing about anyone looking at it again
            else:
                entry["count"] = entry.get("count", 0) + 1
            _note_source(entry, item)
        if len(data) > MAX_ENTRIES:
            for k in sorted(data, key=lambda k: data[k].get("lastSeen", 0))[: len(data) - MAX_ENTRIES]:
                del data[k]
        _save()


async def due_for_crawl(items: list[dict]) -> list[dict]:
    """The subset of crawled products worth resolving now, most useful first:
    products still unmatched (they may have been fixed since), then new ones,
    then matched ones not re-checked for STALE_AFTER_SECONDS."""
    now = int(time.time())
    async with _lock:
        data = _load()
        buckets: tuple[list, list, list] = ([], [], [])
        for item in items:
            entry = data.get(_key(item.get("brewery") or "", item.get("name") or ""))
            if entry is not None and entry.get("absent"):
                continue
            if entry is None:
                buckets[1].append(item)
            elif entry.get("outcome") != "matched":
                if _unmatched_worth_retrying(entry, now):
                    buckets[0].append(item)
            elif _needs_recheck_rank(entry) == 1:
                buckets[0].append(item)
            elif now - entry.get("resolvedAt", 0) > STALE_AFTER_SECONDS:
                buckets[2].append(item)
    return buckets[0] + buckets[1] + buckets[2]


UNMATCHED_RETRY_SECONDS = 7 * 24 * 3600   # a product Untappd does not list is searched again after this long


def _unmatched_worth_retrying(entry: dict, now: float | None = None) -> bool:
    """An unmatched product is searched again only when the matcher changed since the last try, a review decision
    is waiting, or a week has passed (the beer may have been added to Untappd). Before, every nightly crawl re-ran
    every unmatched product - up to 10 live searches each - for a result that had not changed (audit M4)."""
    if entry.get("recheck") or entry.get("matcherVersion") != beer_match.MATCHER_VERSION:
        return True
    return (now if now is not None else time.time()) - entry.get("resolvedAt", 0) > UNMATCHED_RETRY_SECONDS


def _needs_recheck_rank(entry: dict) -> int | None:
    """0 = still unmatched, 1 = matched but questionable (the report's
    "suspicious" set) under matching rules older than the current
    beer_match.MATCHER_VERSION, None = nothing to re-check."""
    if entry.get("absent"):
        return None  # marked "not on Untappd": nothing to re-resolve
    if entry.get("recheck"):
        return 1  # a review decision (rejected/confirmed) is waiting to be re-resolved
    if entry.get("outcome") in ("no_results", "ambiguous"):
        return 0 if _unmatched_worth_retrying(entry) else None
    if entry.get("outcome") == "matched" and entry.get("matcherVersion") != beer_match.MATCHER_VERSION and (
        entry.get("matchKind") == "different"
        or (entry.get("matchKind") in ("candidate_longer", "query_longer") and entry.get("delta", 0) >= SUSPICIOUS_DELTA)
    ):
        return 1  # questionable, and judged by older matching rules
    return None


async def entries_to_recheck(crawled_items: list[dict], limit: int, is_junk=None) -> list[dict]:
    """Logged products worth resolving again that today's crawl did NOT list
    (so it never re-resolves them itself - e.g. ones only the userscript ever
    saw): [{"name", "brewery"}], at most `limit` - still-unmatched ones first
    (most-looked-at first), then questionable matches (largest name
    difference first). Lets a matcher fix show up in the report - a found
    beer, or a wrong match that is now refused - without waiting for someone
    to open that page again. Entries `is_junk` calls not-a-beer (wine,
    cocktails, merchandise) are dropped from the log instead."""
    seen = {_key(it.get("brewery") or "", it.get("name") or "") for it in crawled_items}
    async with _lock:
        data = _load()
        ranked, dropped = [], False
        for key, e in data.items():
            rank = _needs_recheck_rank(e)
            if rank is None or key in seen or not e.get("queryName"):
                continue
            item = {"name": e.get("queryName") or "", "brewery": e.get("queryBrewery") or ""}
            if is_junk is not None and is_junk(item):
                del_keys = key
                ranked.append((None, del_keys, item))
                continue
            order = (-e.get("count", 0), -e.get("lastSeen", 0)) if rank == 0 else (-e.get("delta", 0), -e.get("count", 0))
            ranked.append(((rank,) + order, key, item))
        for sort_key, key, item in [r for r in ranked if r[0] is None]:
            del data[key]
            dropped = True
        if dropped:
            _save()
    keep = sorted((r for r in ranked if r[0] is not None), key=lambda r: r[0])
    return [item for _, _, item in keep][:limit]


async def entry_via(brewery: str, name: str) -> str:
    """The matcher route that accepted this product (beer_match._match_route), "" when unknown."""
    async with _lock:
        entry = _load().get(_key(brewery or "", name or ""))
    return (entry or {}).get("via") or ""


async def mark_absent(brewery: str, name: str) -> None:
    """Flags a product as not being on Untappd (the owner said so in the review queue): it leaves the
    unmatched list and is neither re-resolved nor asked about again."""
    async with _lock:
        entry = _load().get(_key(brewery or "", name or ""))
        if entry is not None:
            entry["absent"] = True
            entry.pop("recheck", None)
            _save()


async def choose_candidates(limit: int, skip=None) -> list[dict]:
    """Unmatched products the search found lookalikes for, most-looked-at first: one answer (which of
    the options is it) fixes every future view of that product. `skip(entry)` drops decided or recently
    asked ones. Each result is a copy with its log "key"."""
    async with _lock:
        data = _load()
        picked = []
        for key, e in data.items():
            if e.get("absent") or e.get("outcome") != "ambiguous" or not e.get("candidateList"):
                continue
            if skip is not None and skip({**e, "key": key}):
                continue
            picked.append((-(e.get("count", 0) * 3 + e.get("crawlSeen", 0)), key, e))
        picked.sort(key=lambda p: p[:2])
        return [{**e, "key": key} for _, key, e in picked[:limit]]


async def mark_recheck(brewery: str, name: str) -> None:
    """Flags a product for the next crawl to re-resolve - after a review decision changed what the
    matcher must answer for it (a rejection or a confirmation)."""
    async with _lock:
        entry = _load().get(_key(brewery or "", name or ""))
        if entry is not None:
            entry["recheck"] = True
            _save()


async def review_candidates(limit: int, skip=None) -> list[dict]:
    """Products worth a human look, most-looked-at first: questionable matches (the report's
    "suspicious" set) and probable matches (🤔). `skip(entry)` drops the ones already decided or
    asked about. Each result is a copy with its log "key"."""
    async with _lock:
        data = _load()
        picked = []
        for key, e in data.items():
            if not (_is_suspicious(e) or (e.get("probable") and e.get("outcome") != "matched")):
                continue
            if skip is not None and skip({**e, "key": key}):
                continue
            picked.append((-(e.get("count", 0) * 3 + e.get("crawlSeen", 0)), -e.get("delta", 0), key, e))
        picked.sort(key=lambda p: p[:3])
        return [{**e, "key": key} for _, _, key, e in picked[:limit]]


async def mark_crawled(items: list[dict]) -> None:
    """Products the crawl saw again but didn't need to re-resolve."""
    now = int(time.time())
    async with _lock:
        data = _load()
        touched = False
        for item in items:
            entry = data.get(_key(item.get("brewery") or "", item.get("name") or ""))
            if entry is not None:
                entry["crawlSeen"] = entry.get("crawlSeen", 0) + 1
                entry["lastCrawl"] = entry["lastSeen"] = now
                _note_source(entry, item)   # every product the crawl lists gets its source, resolved or not
                touched = True
        if touched:
            _save()


async def report(limit: int = 50) -> dict:
    """The review view: overall counts, unmatched products by how often they
    were looked up, matches whose catalog name is far from the shop title
    (the likely-wrong ones), and products whose outcome changed since the
    last time (e.g. after a matcher fix)."""
    async with _lock:
        entries = list(_load().values())
    outcomes: dict = {}
    kinds: dict = {}
    for e in entries:
        outcomes[e["outcome"]] = outcomes.get(e["outcome"], 0) + 1
        if e.get("matchKind"):
            kinds[e["matchKind"]] = kinds.get(e["matchKind"], 0) + 1

    def brief(e: dict) -> dict:
        return {k: e.get(k) for k in (
            "queryBrewery", "queryName", "outcome", "matchKind", "delta", "bid", "matchedName", "via", "probable", "shopUrl", "candidateList",
            "candidates", "count", "crawlSeen", "shops", "lastSeen", "previous",
        ) if e.get(k) not in (None, [], 0) or k in ("queryName", "queryBrewery")}

    unmatched = sorted(
        (e for e in entries if e["outcome"] in ("no_results", "ambiguous") and not e.get("absent")),
        key=lambda e: (-e.get("count", 0), -e.get("crawlSeen", 0), -e.get("lastSeen", 0)),
    )
    suspicious = sorted(
        (e for e in entries if e["outcome"] == "matched" and (
            e.get("matchKind") == "different"
            or (e.get("matchKind") in ("candidate_longer", "query_longer") and e.get("delta", 0) >= SUSPICIOUS_DELTA)
        )),
        key=lambda e: (-e.get("delta", 0), -e.get("count", 0)),
    )
    changed = sorted((e for e in entries if e.get("previous")), key=lambda e: -e.get("lastSeen", 0))
    vias: dict = {}
    for e in entries:
        if e.get("via"):
            vias[e["via"]] = vias.get(e["via"], 0) + 1
    # Matches whose catalog brewery shares no words with the shop's brewery text - the pairs a "check the brewery"
    # rule in the matcher would demote (aliases are not logged, so some of these are fine).
    brewery_mismatch = sorted(
        (e for e in entries if e["outcome"] == "matched" and e.get("queryBrewery") and e.get("matchedBrewery")
         and not beer_match.brewery_names_match(e["queryBrewery"], e["matchedBrewery"])),
        key=lambda e: -e.get("count", 0),
    )
    return {
        "total": len(entries), "outcomes": outcomes, "matchKinds": kinds, "viaCounts": vias,
        "breweryMismatchTotal": len(brewery_mismatch),
        "breweryMismatch": [
            {k: e.get(k) for k in ("queryBrewery", "queryName", "matchedBrewery", "matchedName", "via", "count")}
            for e in brewery_mismatch[:limit]
        ],
        "unmatched": [brief(e) for e in unmatched[:limit]],
        "suspicious": [brief(e) for e in suspicious[:limit]],
        "changed": [brief(e) for e in changed[:limit]],
    }
