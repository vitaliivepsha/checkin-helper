"""My year in beer: walking the check-ins back to 1 January, topping up, the numbers and the picture upload."""

import base64
import datetime
from email.utils import format_datetime

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import webapp_server as ws
import year_log
import year_routes


def _item(cid, when, rating=3.5, bid=None, style="IPA - American", brewery="B", country="Poland"):
    return {"checkin_id": cid, "created_at": format_datetime(when), "rating_score": rating,
            "beer": {"bid": bid or cid, "beer_name": f"beer {cid}", "beer_style": style},
            "brewery": {"brewery_name": brewery, "country_name": country}}


def _at(month, day, year=2026, hour=12):
    return datetime.datetime(year, month, day, hour, tzinfo=year_log.WARSAW)


@pytest.fixture(autouse=True)
def store(tmp_path):
    year_log.init(str(tmp_path))


def test_the_year_on_the_screen_is_the_finished_one_during_january():
    assert year_log.current_year(datetime.date(2026, 12, 25)) == 2026
    assert year_log.current_year(datetime.date(2027, 1, 20)) == 2026
    assert year_log.current_year(datetime.date(2027, 2, 1)) == 2027


async def test_the_walk_goes_back_to_the_first_of_january_and_then_tops_up():
    await year_log.request(7, 2026)
    assert (await year_log.next_job())[2:] == (None, "back")
    await year_log.record_page(7, 2026, [_item(30, _at(12, 1)), _item(20, _at(6, 1))], 20, "back")
    assert (await year_log.next_job())[2:] == (20, "back")
    await year_log.record_page(7, 2026, [_item(10, _at(1, 1, hour=0)), _item(5, _at(12, 31, year=2025))], 5, "back")
    view = await year_log.view(7, 2026)
    assert view["complete"] and view["stats"]["checkins"] == 3                    # last year's one is not counted
    assert await year_log.next_job() is None                                       # nothing to do for a while
    later = datetime.datetime.now().timestamp() + year_log.TOP_UP_SECONDS + 5
    assert (await year_log.next_job(later))[2:] == (None, "top")
    await year_log.record_page(7, 2026, [_item(40, _at(12, 20)), _item(30, _at(12, 1))], 30, "top")
    assert (await year_log.view(7, 2026))["stats"]["checkins"] == 4
    assert await year_log.next_job() is None                                       # reached a known one: done


async def test_a_new_year_starts_over():
    await year_log.request(7, 2026)
    await year_log.record_page(7, 2026, [_item(1, _at(5, 5))], None, "back")
    assert (await year_log.view(7, 2027))["stats"] == {"checkins": 0}


def test_the_numbers():
    items = [_item(1, _at(3, 1), 4.5, bid=100, style="Stout - Milk / Sweet", brewery="A"),
             _item(2, _at(3, 1), 4.0, bid=101, brewery="A", country="Belgium"),
             _item(3, _at(4, 2), 0, bid=100, brewery="B")]
    stats = year_log.summarize({str(i["checkin_id"]): year_log._record(i) for i in items})
    assert (stats["checkins"], stats["beers"], stats["breweries"], stats["styles"], stats["countries"]) == (3, 2, 2, 2, 2)
    assert stats["avgRating"] == 4.25                                              # unrated check-ins do not count
    assert stats["topBreweries"][0] == ["A", 2] and stats["topStyles"][0] == ["IPA - American", 2]
    assert [b["rating"] for b in stats["best"]] == [4.5, 4.0]                      # one line per beer
    assert stats["months"][2] == 2 and stats["months"][3] == 1
    assert stats["busiestDay"] == {"date": "2026-03-01", "count": 2} and stats["since"] == "2026-03-01"


async def test_the_picture_goes_only_to_the_viewers_own_chat_and_only_if_it_is_an_image(monkeypatch):
    sent = []

    class Bot:
        async def send_photo(self, chat_id, photo):
            sent.append((chat_id, photo[:3]))

    async def valid(request):
        return {"user": {"id": 7}}

    monkeypatch.setattr(ws, "_require_valid_init_data", valid)
    monkeypatch.setattr(ws, "_ptb_bot", Bot())
    app = web.Application()
    app.router.add_post("/send", year_routes.handle_year_send)
    jpeg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"0" * 100).decode()
    async with TestClient(TestServer(app)) as c:
        assert (await c.post("/send", json={"image": jpeg, "chat_id": 999})).status == 200
        assert sent == [(7, b"\xff\xd8\xff")]
        for bad in ("data:image/png;base64," + base64.b64encode(b"<html>").decode(), "https://x/y.png", "data:image/png;base64,!!",
                    "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"0" * 400_000).decode(), None):
            assert (await c.post("/send", json={"image": bad})).status == 400
        assert len(sent) == 1
