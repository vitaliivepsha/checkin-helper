"""The badges screens: the user's badge progress, the time-limited special badges with their dismissals, and the beer
style info screen.

Moved out of webapp_server.py (audit A1) without changing behaviour. Shared names that stay in webapp_server
(configuration, state tests patch, helpers used elsewhere) are reached through `ws`, a late-bound view of that module:
attributes are looked up at call time, so monkeypatching webapp_server still reaches this code."""

import badge_hints
import badge_index
import badge_stats
import bjcp_styles
import had_it_index
import i18n
import json
import special_badge_dismissals
import user_tokens
import venue_index
from aiohttp import web

from web_shared import ws


async def handle_badges_get(request: web.Request) -> web.Response:
    """Real Untappd style/country badge progress (badge_stats.py), computed
    entirely from had_it_index's already-synced beer history - no live
    Untappd calls, no extra quota. Sorted so the most actionable badges (done
    first, then closest to the next level) surface at the top of a ~130-entry
    list instead of the reader having to hunt for them."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    beers = await had_it_index.get_all_beers(user_id)
    visited_categories = await venue_index.get_visited_venue_categories(user_id)
    visited_regions = await venue_index.get_visited_regions(user_id)
    had_it_synced = await had_it_index.is_fully_synced(user_id)
    venue_synced = await venue_index.is_fully_synced(user_id)
    profile = await user_tokens.get_profile(user_id)
    is_supporter = bool((profile or {}).get("is_supporter"))
    rows = (
        badge_stats.compute_progress(beers, is_supporter=is_supporter)
        + badge_stats.compute_distinct_progress(beers)
        + badge_stats.compute_range_progress(beers)
        + badge_stats.compute_venue_progress(visited_categories, visited_regions)
    )
    # personalUrl (untappd.com/user/{username}/badges/{user_badge_id}) is
    # the real per-earned-instance page - only known once badge_index.py has
    # actually seen this exact badge in the owner's check-in history (see
    # its own docstring for why there's no way to look this up on demand),
    # and only used when it matches the level actually shown (see below,
    # right after the level correction it depends on). Falls back to the
    # catalog's generic badges.untappd.com page client-side when absent -
    # see app.js's renderBadgeDetail.
    #
    # badge_index.py's level is also the source of GROUND TRUTH for the
    # level itself: compute_progress only ever *estimates* a level from our
    # own style/country catalog counting had_it_index's beers, which can
    # undercount if that catalog's matching is ever imperfect (confirmed to
    # happen at least once this session already). badge_index.py's level
    # comes straight from Untappd's own check-in "badges" array, so when
    # it's HIGHER than our estimate, it wins - see badge_stats.level_floor's
    # own comment on why the corrected row shows pct=0 rather than a
    # fabricated fraction. The reverse can also happen though: badge_index's
    # capture depends on having actually fetched a check-in carrying that
    # exact "(Level N)" badge, so it can lag BEHIND compute_progress's own
    # estimate too - that's exactly when personalUrl must NOT be used.
    username = (profile or {}).get("username")
    earned = await badge_index.get_all(user_id)
    # "1-4 to a new level" for the screen's filter - the same rule as the list labels, taken before the correction below.
    near = badge_hints.near_levels(rows, earned)
    for row in rows:
        if row["name"] in near:
            row["near"] = near[row["name"]]
    if username:
        for row in rows:
            entry = earned.get(row["name"])
            if not entry:
                continue
            confirmed_level = entry.get("level")
            if row["levels"] <= 1:
                # Single-tier badge - any recorded instance at all confirms
                # it's earned, regardless of confirmed_level (always None
                # for these - there's no "(Level N)" suffix to parse).
                if not row["done"]:
                    row["level"] = 1
                    row["pct"] = 100
                    row["done"] = True
            elif confirmed_level is not None and confirmed_level > row["level"]:
                level_start, next_threshold = badge_stats.level_floor(
                    row["countPerLevel"], row["levels"], confirmed_level, row["firstLevelCount"],
                )
                row["level"] = confirmed_level
                row["current"] = level_start
                row["nextThreshold"] = next_threshold
                # pct=0 ("don't fabricate a fraction we can't support" - see
                # badge_stats.level_floor's own comment) only makes sense
                # for a non-final corrected level, where there genuinely IS
                # an unknown fraction hiding somewhere inside it. Once the
                # corrected level reaches the catalog's own cap
                # (next_threshold is None - nothing left to level up
                # toward), there's no fraction left to be honest or
                # dishonest about - the badge is unambiguously done, same
                # as badge_stats._row's own pct=100 for that case. Proven
                # live: without this, a maxed-out badge showed "500 / 500"
                # in text (app.js falls back to `current` when
                # nextThreshold is null) right next to a visually EMPTY
                # progress ring, since the ring's fill directly uses pct.
                row["pct"] = 100 if next_threshold is None else 0
                row["done"] = next_threshold is None
            # personalUrl is ideally only used when badge_index.py actually
            # captured the SAME level being shown - it only records a level
            # when it happens to see that exact "(Level N)" badge attached to
            # a fetched check-in, which can lag behind compute_progress's own
            # independent beer-count estimate (confirmed to happen: a badge
            # whose count/level is already correct on-screen still linked out
            # to an old, long-superseded level's page - each personalUrl is a
            # FROZEN snapshot of one specific award moment, not a live page,
            # so a stale one really does show a lower number when clicked).
            #
            # Confirmed live (2026-09-22, user's own real Untappd profile):
            # compute_progress's count can be exactly right - 56/284/285,
            # matching Untappd's own display digit for digit - while
            # badge_index still sits on a stale level 53 catch, because
            # Untappd itself never tagged the check-ins that crossed 54-56
            # with a "(Level N)" badge at all; no amount of re-walking finds
            # what was never tagged. Refusing personalUrl forever in that
            # case throws away a real, working link for no benefit once
            # there's nothing left to passively discover - so a stale link is
            # still offered once the RELEVANT index has completed at least
            # one full walk (had_it_index for style/country badges,
            # venue_index for venue badges - see each one's own
            # is_fully_synced), just labeled with the level it actually shows
            # (personalUrlStaleLevel) so the Mini App can caption it honestly
            # instead of presenting a lower number as if it were current.
            user_badge_id = entry.get("userBadgeId")
            if user_badge_id:
                if row["levels"] <= 1 or confirmed_level == row["level"]:
                    row["personalUrl"] = f"https://untappd.com/user/{username}/badges/{user_badge_id}"
                elif confirmed_level is not None and confirmed_level < row["level"]:
                    source_synced = had_it_synced if row["kind"] in ("style", "country", "distinct", "range") else venue_synced
                    if source_synced:
                        row["personalUrl"] = f"https://untappd.com/user/{username}/badges/{user_badge_id}"
                        row["personalUrlStaleLevel"] = confirmed_level
    # Default order only - the Mini App re-sorts/filters this same fetched
    # list client-side (level ascending, alphabetical, search), so this is
    # just the initial "most actionable first" view, not the only one.
    rows.sort(key=lambda r: (-r["level"], -r["pct"]))
    return web.json_response({"badges": rows})


async def handle_special_badges_get(request: web.Request) -> web.Response:
    """Untappd's own time-limited promotional badges currently active
    (special_badges.json, hand-curated from untappd.com/blog - see
    badge_stats.compute_special_badges' own docstring for why this can
    only ever recommend what to check in, never confirm it's already
    done). No live Untappd call, no extra quota - had_it_index's
    already-synced beer history is enough to suggest matches."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    beers = await had_it_index.get_all_beers(user_id)
    dismissed = await special_badge_dismissals.get_dismissed(user_id)
    rows = [r for r in badge_stats.compute_special_badges(beers) if r["badge"] not in dismissed]
    rows.sort(key=lambda r: r["daysRemaining"])
    return web.json_response({"badges": rows})


async def handle_special_badges_dismiss(request: web.Request) -> web.Response:
    """"Вже отримав" - hides one special-badge card for this user (see
    special_badge_dismissals.py's own docstring: purely a display filter,
    not a claim to Untappd that anything was actually earned)."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    badge_name = (body.get("badge") or "").strip()
    if not badge_name:
        return ws._json_error("invalid_badge")

    await special_badge_dismissals.dismiss(user_id, badge_name)
    return web.json_response({"ok": True})


async def handle_style_info(request: web.Request) -> web.Response:
    """The badge-detail screen's clickable style tags - "what actually IS
    this style" for one of a style badge's own catalog tags (e.g. "Stout
    - Pastry"). See bjcp_styles.py's own module docstring for why BJCP
    (not Untappd, which has no such page/API of its own) is the
    description source, and why a fuzzy but ungrounded guess is refused
    rather than risking a wrong style's description shown as fact."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    style = (body.get("style") or "").strip()
    if not style:
        return ws._json_error("invalid_style")

    match = bjcp_styles.find_style(style)
    if not match:
        return web.json_response({"matched": False, "guideUrl": ws.BJCP_GENERAL_GUIDE_URL})
    if match.get("note"):
        lang_code = (init_data.get("user") or {}).get("language_code") or "en"
        match = {**match, "note": i18n.t(lang_code, match["note"])}
    return web.json_response({"matched": True, **match})
