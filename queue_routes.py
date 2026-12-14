"""The shared group queue and the personal "My list" (wishlist) routes: list, add, remove, clear and the personal reset.
Both stores cap their size (audit S6) and only known users may use them.

Moved out of webapp_server.py (audit A1) without changing behaviour. Shared names that stay in webapp_server
(configuration, state tests patch, helpers used elsewhere) are reached through `ws`, a late-bound view of that module:
attributes are looked up at call time, so monkeypatching webapp_server still reaches this code."""

import checkin_queue
import input_checks
import json
import pending_checkins
import wishlist_items
from aiohttp import web

from web_shared import ws


async def handle_queue_list(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    token = await ws._resolve_token(tg_user)

    group = await ws._active_group(user_id)
    if not group:
        # Distinct from a genuinely empty queue (total == 0 below) - the
        # Mini App shows a "run /join_group in your festival's chat" hint
        # instead of "черга порожня", which would wrongly imply adding a
        # beer is possible right now.
        return web.json_response({"items": [], "total": 0, "noGroup": True})

    all_items = await checkin_queue.list_items(group["chatId"])

    # Once *you* have checked a beer in *through this queue*, or personally
    # dismissed it with "✕", it drops off your own view - other people (or
    # you, on a beer you haven't completed/hidden) still see it. Deliberately
    # NOT based on lifetime hadIt - someone may have had a beer years ago and
    # still want to queue it up and check in again today. `total` (before
    # this filter) is returned separately so the UI can tell "empty for me"
    # apart from "genuinely empty" - hiding the queue button on the former
    # would make an add you just made look like it silently failed.
    items = [
        it for it in all_items
        if user_id not in (it.get("completedBy") or [])
        and user_id not in (it.get("hiddenBy") or [])
    ]
    # Annotate AFTER filtering - _annotate_had_it only touches the first 5
    # (quota-conserving), and those must be the first 5 the viewer will
    # actually see, not 5 that might include beers already filtered out of
    # their own view (which would both waste quota-costing check_i_had_beer
    # calls on beers this response never returns, and leave later, genuinely
    # visible beers with no had-it badge at all).
    await ws._annotate_had_it(items, user_id, token)
    if not token:
        for it in items:
            it.setdefault("hadIt", None)

    # Mark queue items the viewer already attempted and that got saved to
    # their own "Відкладені" list instead of completing the queue item (see
    # handle_submit) - without this, a queue row that's actually already
    # been tried looks identical to one nobody has touched yet.
    pending_queue_ids = {
        it.get("queueItemId")
        for it in await pending_checkins.list_items(user_id)
        if it.get("queueItemId")
    }
    for it in items:
        it["pendingForMe"] = it.get("id") in pending_queue_ids

    return web.json_response({"items": items, "total": len(all_items), "groupTitle": group["chatTitle"]})


async def handle_queue_add(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    beer_id = body.get("beerId")
    if not isinstance(beer_id, int) or beer_id <= 0:
        return ws._json_error("invalid_beer_id")

    # Defense in depth - the Mini App also hides/disables the "+" button
    # when it knows there's no active group, but this endpoint must refuse
    # on its own too (e.g. a stale page that hasn't re-fetched queue state
    # yet). There's no group to file the item under otherwise.
    group = await ws._active_group(user_id)
    if not group:
        return ws._json_error("no_active_group")

    added_by = {
        "userId": user_id,
        "name": tg_user.get("first_name") or tg_user.get("username") or "?",
    }
    try:
        item, status = await checkin_queue.add_item(body, added_by, group["chatId"])
    except input_checks.StoreFull:
        return ws._json_error("list_full", 409)
    return web.json_response({"ok": True, "item": item, "status": status})


async def handle_queue_remove(request: web.Request) -> web.Response:
    # Despite the route name (kept for API stability), this is a *personal*
    # dismissal, not a delete - see checkin_queue.hide_item's docstring for
    # why "✕ removes it for everyone" was the wrong default.
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    item_id = body.get("id")
    if not item_id:
        return ws._json_error("invalid_id")

    hidden = await checkin_queue.hide_item(item_id, user_id)
    return web.json_response({"ok": True, "removed": hidden})


async def handle_queue_clear(request: web.Request) -> web.Response:
    """Personal "clear all" - empties *this viewer's* queue in one tap
    (see checkin_queue.hide_all). The shared queue itself is untouched for
    everyone else."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    group = await ws._active_group(user_id)
    count = await checkin_queue.hide_all(user_id, group["chatId"]) if group else 0
    return web.json_response({"ok": True, "cleared": count})


async def handle_queue_reset_personal(request: web.Request) -> web.Response:
    """Settings-screen "forget my test check-ins" action - clears the
    caller's own completedBy marker (see checkin_queue.reset_user) so a
    pre-festival test check-in through the queue stops being reported as
    "already had this at the festival", without dumping it back into their
    active queue view. Beers they'd separately hidden on purpose are left
    untouched."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    group = await ws._active_group(user_id)
    count = await checkin_queue.reset_user(user_id, group["chatId"]) if group else 0
    return web.json_response({"ok": True, "reset": count})


async def handle_wishlist_list(request: web.Request) -> web.Response:
    """The webapp's "Мій список" tab - see _get_my_list_items. Annotated
    with hadIt/userRating (same as search - see _annotate_had_it) so an
    already-tried beer shows its checkmark here too, and so selectBeer's
    rating pre-fill (app.js) kicks in when checking it in again."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    token = await ws._resolve_token(tg_user)

    items = await ws._get_my_list_items(user_id)
    # Most of this list resolves for free via the already-synced had_it_index
    # (see _get_had_it) rather than a live call, so a much higher cap than
    # search's quota-conscious default(5) is fine for a personal list this
    # size - but still capped, not len(items), in case someone's imported
    # Sheet is huge and largely outside the synced index.
    await ws._annotate_had_it(items, user_id, token, limit=30)
    group = await ws._active_group(user_id)
    await ws._annotate_queue_status(items, user_id, group["chatId"] if group else None)
    return web.json_response({"items": items})


async def handle_wishlist_add(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    beer_id = body.get("beerId")
    if not isinstance(beer_id, int) or beer_id <= 0:
        return ws._json_error("invalid_beer_id")

    try:
        item, added = await wishlist_items.add_item(user_id, body)
    except input_checks.StoreFull:
        return ws._json_error("list_full", 409)
    return web.json_response({"ok": True, "item": item, "added": added})


async def handle_wishlist_remove(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")

    item_id = body.get("id")
    if not item_id:
        return ws._json_error("invalid_id")

    removed = await wishlist_items.remove_item(user_id, item_id)
    return web.json_response({"ok": True, "removed": removed})
