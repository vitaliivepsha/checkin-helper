"""An Untappd list copied from its page into "Мій список": adding, syncing removals, and the route's checks."""

import shutil
import subprocess
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import webapp_server as ws
import wishlist_items

ROOT = Path(__file__).resolve().parent.parent
HAS_JSDOM = (ROOT / "node_modules" / "jsdom" / "package.json").exists()


def _beer(bid, name="b"):
    return {"beerId": bid, "name": name, "brewery": "B", "style": "IPA", "abv": 6, "labelUrl": "https://assets.untappd.com/x.jpg"}


async def _ids(user_id):
    return sorted(it["beerId"] for it in await wishlist_items.list_items(user_id))


async def test_sync_adds_and_removes_only_what_came_from_that_list(tmp_path):
    wishlist_items.init(str(tmp_path))
    await wishlist_items.add_item(7, _beer(1))                                       # added by hand
    assert await wishlist_items.sync_list(7, 50, [_beer(1), _beer(2), _beer(3)], True) == {"added": 2, "removed": 0, "kept": 1, "full": 0}
    await wishlist_items.sync_list(7, 60, [_beer(4)], True)                          # another list
    assert await wishlist_items.sync_list(7, 50, [_beer(3)], True) == {"added": 0, "removed": 1, "kept": 1, "full": 0}
    assert await _ids(7) == [1, 3, 4]                                                # 2 left list 50; 1 and 4 stay
    assert (await wishlist_items.sync_list(7, 50, [_beer(5)], False))["removed"] == 0   # half a page removes nothing
    assert await _ids(7) == [1, 3, 4, 5]


async def test_the_route_needs_the_lens_token_and_a_sane_body(tmp_path, monkeypatch):
    wishlist_items.init(str(tmp_path))
    monkeypatch.setattr(ws, "LENS_API_TOKEN", "secret")
    monkeypatch.setattr(ws, "AUTO_TOAST_OWNER_ID", "7")
    app = web.Application()
    app.router.add_post("/api/lens/list", ws.handle_lens_list)
    good = {"listId": 50, "items": [_beer(1), {"beerId": "2"}], "complete": True}
    async with TestClient(TestServer(app)) as c:
        assert (await c.post("/api/lens/list", json=good)).status == 401
        headers = {"X-Lens-Token": "secret"}
        response = await c.post("/api/lens/list", json=good, headers=headers)
        assert response.status == 200 and (await response.json())["result"]["added"] == 1
        for bad in ({"listId": "50", "items": [_beer(1)]}, {"listId": 50, "items": []}, {"listId": 50, "items": [{"beerId": -1}]},
                    {"listId": 50, "items": "x"}):
            assert (await c.post("/api/lens/list", json=bad, headers=headers)).status == 400
    assert await _ids(7) == [1]


@pytest.mark.skipif(shutil.which("node") is None or not HAS_JSDOM, reason="node or jsdom (npm install) is missing")
def test_the_extension_reads_the_list_page():
    result = subprocess.run(["node", str(ROOT / "tests" / "js" / "list_import.test.js")], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
