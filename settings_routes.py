"""The owner's automation and settings routes: auto-toast (status, targets, friends), comment watch, festival mode, the
maintenance flag, the recent-events screen with its reply, and the command-flags screen.

Moved out of webapp_server.py (audit A1) without changing behaviour. Shared names that stay in webapp_server
(configuration, state tests patch, helpers used elsewhere) are reached through `ws`, a late-bound view of that module:
attributes are looked up at call time, so monkeypatching webapp_server still reaches this code."""

import auto_toast
import comment_watch
import event_log
import feature_flags
import festival_mode
import i18n
import json
import maintenance_mode
import time
import untappd_mcp
from aiohttp import web

from web_shared import ws


async def handle_autotoast_friends(request: web.Request) -> web.Response:
    """Personal friends list for the "🍻 Авто-тост" screen's checkbox UI,
    merged with which ones are currently auto-toast targets. Cached per
    viewer for _AUTOTOAST_FRIENDS_CACHE_TTL - a full fetch can be many
    calls (see _fetch_all_friends), and a friend list rarely changes."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    if not ws._is_auto_toast_owner(user_id):
        return ws._json_error("owner_only", 403)
    token = await ws._resolve_token(tg_user)
    if not token:
        return ws._json_error("not_connected", 403)

    now = time.time()
    cached = ws._autotoast_friends_cache.get(user_id)
    if cached and now - cached["fetchedAt"] < ws._AUTOTOAST_FRIENDS_CACHE_TTL:
        friends = cached["friends"]
    else:
        try:
            friends = await ws._fetch_all_friends(token)
        except untappd_mcp.UntappdRateLimited:
            return ws._json_error("rate_limited", 429)
        except untappd_mcp.UntappdMCPError as e:
            ws.logger.warning("autotoast friends fetch failed: %s", e)
            return ws._json_error("friends_failed", 502)
        ws._autotoast_friends_cache[user_id] = {"friends": friends, "fetchedAt": now}

    config = await auto_toast.get_config(user_id)
    target_lower = {u.lower() for u in config["targets"]}
    result = [{**f, "enabled": f["username"].lower() in target_lower} for f in friends]

    # A target added earlier (e.g. via /auto_toast add) that isn't a mutual
    # Untappd friend, or just isn't in this (possibly stale) cached page,
    # must still show up checked - otherwise the UI would silently drop
    # them the moment its owner saves the checkbox state back.
    friend_lower = {f["username"].lower() for f in friends}
    for username in config["targets"]:
        if username.lower() not in friend_lower:
            result.append({"username": username, "name": username, "avatar": None, "enabled": True})

    return web.json_response({"friends": result, "enabled": config["enabled"]})


async def handle_autotoast_toggle(request: web.Request) -> web.Response:
    """Global pause/resume for the caller's own auto-toast - e.g. during a
    festival, to keep the token's quota for real check-ins."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    if not ws._is_auto_toast_owner(user_id):
        return ws._json_error("owner_only", 403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    await auto_toast.set_enabled(user_id, bool(body.get("enabled")))
    return web.json_response({"ok": True})


async def handle_autotoast_status(request: web.Request) -> web.Response:
    """Just the on/off flag - unlike /autotoast/friends, this never touches
    Untappd (no get_user_friends call), so the "🔔" quick-settings screen
    can cheaply show all three watch features' state in one screen open.
    Non-owners get a fixed "off, unavailable" shape rather than an error -
    the settings screen renders this alongside two features everyone gets,
    so it degrades quietly instead of showing an error state."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    if not ws._is_auto_toast_owner(user_id):
        return web.json_response({"enabled": False, "available": False})
    cfg = await auto_toast.get_config(user_id)
    return web.json_response({"enabled": cfg["enabled"], "available": True})


async def handle_comment_watch_get(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    cfg = await comment_watch.get_config(user_id)
    return web.json_response(cfg)


async def handle_comment_watch_toggle(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    await comment_watch.set_enabled(user_id, bool(body.get("enabled")))
    return web.json_response({"ok": True})


async def handle_festival_mode_get(request: web.Request) -> web.Response:
    """Pauses had_it/venue backfill + auto-toast for the caller (see
    festival_mode.py's own module docstring) - e.g. for the duration of an
    actual festival, to keep quota entirely for live search/check-ins."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    enabled = await festival_mode.is_enabled(user_id)
    return web.json_response({"enabled": enabled})


async def handle_festival_mode_toggle(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    await festival_mode.set_enabled(user_id, bool(body.get("enabled")))
    return web.json_response({"ok": True})


async def handle_maintenance_get(request: web.Request) -> web.Response:
    """Global maintenance-mode status for the Mini App's own splash gate
    (app.js checks this before rendering anything else - see maintenance_
    mode.py). Deliberately requires NO init-data validation, unlike every
    other handler here - the whole point is to still answer honestly even
    if something else about the session/auth path is degraded, so the
    splash can show instead of a confusing blank/broken screen. Toggled
    only via /maintenance in Telegram (bot.py, owner-only), never from the
    Mini App itself."""
    status = await maintenance_mode.get_status()
    return web.json_response(status)


async def handle_events_get(request: web.Request) -> web.Response:
    """Recent events (auto-toasted check-ins, new comments, festival
    novelties) for the "🔔" screen - a glance-back convenience, not a full
    history (see event_log.py). Local read only, no Untappd/quota cost."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    events = await event_log.get_events(user_id)
    return web.json_response({"events": events})


async def handle_events_reply(request: web.Request) -> web.Response:
    """Posts a reply straight from the "🔔" screen to a "comment" event's
    check-in - the Mini App equivalent of bot.py's "💬 Відповісти" button
    flow, same "@username, <text>" convention (see comment_watch.py)."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    token = await ws._resolve_token(tg_user)
    if not token:
        return ws._json_error("not_connected", 403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    checkin_id = body.get("checkinId")
    reply_text = (body.get("text") or "").strip()
    username = body.get("username")
    if not checkin_id or not reply_text:
        return ws._json_error("invalid_reply")
    comment_text = f"@{username}, {reply_text}" if username else reply_text
    try:
        await untappd_mcp.comment_checkin(token, int(checkin_id), comment_text)
    except untappd_mcp.UntappdRateLimited:
        return ws._json_error("rate_limited", 429)
    except untappd_mcp.UntappdMCPError as e:
        ws.logger.warning("events reply failed: %s", e)
        return ws._json_error("reply_failed", 502)
    return web.json_response({"ok": True})


async def handle_autotoast_set_targets(request: web.Request) -> web.Response:
    """Full replace of the caller's auto-toast target list, driven by the
    checkbox screen - see auto_toast.set_targets."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    if not ws._is_auto_toast_owner(user_id):
        return ws._json_error("owner_only", 403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    targets = body.get("targets")
    if not isinstance(targets, list):
        return ws._json_error("invalid_targets")
    await auto_toast.set_targets(user_id, [str(t) for t in targets])
    return web.json_response({"ok": True})


async def handle_autotoast_remove_target(request: web.Request) -> web.Response:
    """Removes a single target - the "✕" quick-action on a "toast" event in
    the "🔔" screen (see event_log.py), for "oh, I didn't mean to keep
    watching them" without having to open the full checkbox screen."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    user_id = tg_user.get("id")
    if not ws._is_auto_toast_owner(user_id):
        return ws._json_error("owner_only", 403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    username = (body.get("username") or "").strip()
    if not username:
        return ws._json_error("invalid_username")
    removed = await auto_toast.remove_target(user_id, username)
    return web.json_response({"ok": True, "removed": removed})


async def handle_command_flags_get(request: web.Request) -> web.Response:
    """Owner-only: the Mini App's "Керування функціями" screen reads this
    to show every command a regular user could otherwise reach (see bot.py's
    TOGGLEABLE_COMMANDS - owner-only commands like /scan or /restart are
    deliberately not in that list, they need no separate toggle) plus the
    direct-photo-to-chat recognition flow, each with its current on/off
    state (feature_flags.py). Non-owners get a fixed empty/unavailable
    shape (same convention as handle_autotoast_status) - defense in depth,
    not the primary access control. Unavailable in dev_server.py's
    dev_mode too, where `_get_toggleable_commands_fn` stays None since
    there's no real bot.py command menu to control from there."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    if not ws._is_auto_toast_owner(tg_user.get("id")):
        return web.json_response({"available": False, "commands": [], "photoRecognition": True})
    if ws._get_toggleable_commands_fn is None:
        return web.json_response({"available": False, "commands": [], "photoRecognition": True})
    registry = ws._get_toggleable_commands_fn()
    flags = await feature_flags.get_all([cmd for cmd, _, _ in registry])
    by_command = {cmd: (label_key, desc_key) for cmd, label_key, desc_key in registry}
    lang_code = tg_user.get("language_code")
    commands = [
        {
            "command": cmd,
            "label": i18n.t(lang_code, by_command[cmd][0]),
            "description": i18n.t(lang_code, by_command[cmd][1]),
            "enabled": flags["commands"].get(cmd, True),
        }
        for cmd in flags["order"]
    ]
    return web.json_response({
        "available": True,
        "commands": commands,
        "photoRecognition": flags["photoRecognition"],
    })


async def handle_command_flags_set(request: web.Request) -> web.Response:
    """Owner-only: toggles one command (by name, must be in bot.py's
    TOGGLEABLE_COMMANDS) or the photo-recognition flow (`photoRecognition`
    instead of `command`) on/off for everyone except the owner themselves -
    see feature_flags.py and bot.py's _require_command_enabled/_is_owner.
    Takes effect on the very next message that command's handler
    processes; also re-applies the Telegram command-menu SUGGESTION list
    immediately (via `_refresh_command_menus_fn`, bot.py's own
    refresh_command_menus) for a `command` toggle, so a disabled command
    stops showing up in "/" autocomplete for other accounts right away
    instead of only after the bot's next restart - confirmed live
    confusing when this only updated the enforcement side."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    if not ws._is_auto_toast_owner(tg_user.get("id")):
        return ws._json_error("forbidden", 403)
    if ws._get_toggleable_commands_fn is None:
        return ws._json_error("not_available_in_dev_mode", 501)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        return ws._json_error("invalid_json")
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        return ws._json_error("invalid_enabled")
    if "photoRecognition" in body:
        await feature_flags.set_enabled(feature_flags.PHOTO_RECOGNITION_KEY, enabled)
        return web.json_response({"ok": True, "photoRecognition": enabled})
    command = body.get("command")
    valid_commands = {cmd for cmd, _, _ in ws._get_toggleable_commands_fn()}
    if not isinstance(command, str) or command not in valid_commands:
        return ws._json_error("unknown_command")
    await feature_flags.set_enabled(command, enabled)
    if ws._refresh_command_menus_fn is not None:
        await ws._refresh_command_menus_fn(ws._ptb_app)
    return web.json_response({"ok": True, "command": command, "enabled": enabled})


async def handle_command_flags_reorder(request: web.Request) -> web.Response:
    """Owner-only: persists a custom display order for the "Керування
    функціями" screen's command list (drag-to-reorder), applied to both
    that screen's own row order AND the real Telegram command menu (see
    feature_flags.py's set_order, bot.py's _apply_order) - refreshed
    immediately via `_refresh_command_menus_fn`, same as
    handle_command_flags_set. `order` doesn't need to list every
    toggleable command - get_all() appends any missing one at the end
    next time it's read, so a client can send just what it has without
    needing to know the full registry."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    if not ws._is_auto_toast_owner(tg_user.get("id")):
        return ws._json_error("forbidden", 403)
    if ws._get_toggleable_commands_fn is None:
        return ws._json_error("not_available_in_dev_mode", 501)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        return ws._json_error("invalid_json")
    order = body.get("order")
    valid_commands = {cmd for cmd, _, _ in ws._get_toggleable_commands_fn()}
    if not isinstance(order, list) or not order or not all(isinstance(c, str) and c in valid_commands for c in order):
        return ws._json_error("invalid_order")
    await feature_flags.set_order(order)
    if ws._refresh_command_menus_fn is not None:
        await ws._refresh_command_menus_fn(ws._ptb_app)
    return web.json_response({"ok": True, "order": order})
