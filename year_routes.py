"""The "my year in beer" screen: its two routes and the loop that collects the year's check-ins (year_log.py)."""

import asyncio
import base64
import binascii
import json

from aiohttp import web

import festival_mode
import untappd_direct
import untappd_mcp
import user_tokens
import year_log
from web_shared import ws

YEAR_LOOP_INTERVAL_SECONDS = 60       # one page (25 check-ins) per turn
YEAR_LOOP_IDLE_SECONDS = 120
YEAR_LOOP_MIN_REMAINING = 35          # above every other loop's floor: this is the least urgent of them
MAX_IMAGE_BYTES = 360 * 1024
SENDS_PER_MIN = 3
_IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")

_task: asyncio.Task | None = None


async def handle_year_get(request: web.Request) -> web.Response:
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    tg_user = init_data.get("user") or {}
    if not await ws._resolve_token(tg_user):
        return ws._json_error("not_connected", 403)
    return web.json_response(await year_log.view(tg_user.get("id"), year_log.current_year()))


def _decode_image(data_url) -> bytes | None:
    if not isinstance(data_url, str) or not data_url.startswith("data:image/") or "," not in data_url:
        return None
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if len(raw) <= MAX_IMAGE_BYTES and raw.startswith(_IMAGE_MAGIC) else None


async def handle_year_send(request: web.Request) -> web.Response:
    """Sends the picture the Mini App drew to the viewer's own chat - never anywhere else."""
    init_data = await ws._require_valid_init_data(request)
    if not init_data:
        return ws._json_error("invalid_init_data", 401)
    user_id = (init_data.get("user") or {}).get("id")
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return ws._json_error("invalid_json")
    image = _decode_image(body.get("image"))
    if image is None:
        return ws._json_error("invalid_image")
    if ws._ptb_bot is None:
        return ws._json_error("unavailable", 503)
    if not ws._user_limiter.allow(f"year:{user_id}", SENDS_PER_MIN):
        return ws._json_error("rate_limited", 429)
    try:
        await ws._ptb_bot.send_photo(chat_id=user_id, photo=image)
    except Exception:
        ws.logger.exception("could not send the year picture to %s", user_id)
        return ws._json_error("send_failed", 502)
    return web.json_response({"ok": True})


async def step() -> bool:
    """Fetches and stores one page for whoever is next; False when nobody is waiting."""
    job = await year_log.next_job()
    if job is None:
        return False
    user_id, year, max_id, kind = job
    if await festival_mode.is_enabled(user_id):
        return True
    profile = await user_tokens.get_profile(user_id)
    if not profile or not profile.get("token") or not profile.get("username"):
        return True
    backend = await ws._pick_untappd_backend(user_id, profile["token"], YEAR_LOOP_MIN_REMAINING)
    if backend is None:
        return True
    client, token = backend
    page = await client.get_user_checkins(token, profile["username"], limit=25, max_id=max_id)
    items = (page.get("checkins") or {}).get("items", [])
    await year_log.record_page(user_id, year, items, (page.get("pagination") or {}).get("max_id"), kind)
    return True


async def _loop() -> None:
    untappd_direct.set_caller("year_log")
    untappd_mcp.set_caller("year_log")
    await asyncio.sleep(60)
    while True:
        busy = False
        try:
            busy = await step()
        except asyncio.CancelledError:
            raise
        except untappd_mcp.UntappdRateLimited:
            busy = True   # the next turn checks the quota again first
        except untappd_mcp.UntappdMCPError as e:
            ws.logger.warning("year log: could not read check-ins: %s", e)
        except Exception:
            ws.logger.exception("year log tick failed")
        await asyncio.sleep(YEAR_LOOP_INTERVAL_SECONDS if busy else YEAR_LOOP_IDLE_SECONDS)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())
