"""Reminders about time-limited badges: at most "new" and "last call", never for an earned or dismissed one."""

import datetime

import pytest

import badge_stats as bs
import special_reminders as sr
import webapp_server as ws

BADGE = {"badge": "Week 5", "kind": "style", "styles": ["Porter", "Stout"], "activeFrom": "2026-11-30",
         "activeUntil": "2026-12-06", "sourceUrl": "https://untappd.com/blog/x"}
NOW = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=sr.WARSAW)


def _checkin(style, when):
    return {"created_at": when, "beer": {"beer_style": style}, "brewery": {"country_name": "Poland"}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    sr.init(str(tmp_path))
    state = {"checkins": [], "sent": [], "dismissed": set(), "quota": 90, "feed_calls": 0}
    monkeypatch.setattr(bs, "_special_badges", [BADGE])

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            state["sent"].append((chat_id, text, kw.get("reply_markup")))

    async def value(v):
        return v

    async def feed(token, username, limit=25, max_id=None, **kw):
        state["feed_calls"] += 1
        return {"checkins": {"items": state["checkins"]}, "pagination": {}}

    monkeypatch.setattr(ws, "_ptb_bot", Bot())
    monkeypatch.setattr(ws, "_public_base_url", "https://example.test")
    monkeypatch.setattr(sr.user_tokens, "get_token", lambda uid: value("tok"))
    monkeypatch.setattr(sr.user_tokens, "get_profile", lambda uid: value({"username": "me"}))
    monkeypatch.setattr(sr.user_tokens, "get_language", lambda uid: value("uk"))
    monkeypatch.setattr(sr.untappd_mcp, "get_untappd_api_usage",
                        lambda tok: value({"lastSeen": {"remaining": state["quota"], "ageSeconds": 1}}))
    monkeypatch.setattr(sr.untappd_mcp, "get_user_checkins", feed)
    monkeypatch.setattr(sr.special_badge_dismissals, "get_dismissed", lambda uid: value(state["dismissed"]))
    monkeypatch.setattr(sr.wishlist_items, "list_items", lambda uid: value([
        {"name": "Dark One", "brewery": "B", "style": "Porter - Baltic"}, {"name": "Hazy", "brewery": "B", "style": "IPA - Hazy"}]))
    monkeypatch.setattr(sr.festival_mode, "is_enabled", lambda uid: value(False))
    monkeypatch.setattr(sr.had_it_index, "get_all_beers", lambda uid: value({}))
    return state


async def test_a_new_badge_is_announced_once_with_what_counts_and_what_is_at_hand(world):
    assert await sr.run_once(7, NOW) == 1
    chat, text, markup = world["sent"][0]
    assert chat == 7 and "Week 5" in text and "06.12" in text and "Porter, Stout" in text
    assert "Dark One (B)" in text and "Hazy" not in text
    assert markup.inline_keyboard[0][0].web_app.url == "https://example.test/checkin"
    assert await sr.run_once(7, NOW) == 0 and len(world["sent"]) == 1


async def test_a_last_call_two_days_before_the_end_unless_it_was_earned_meanwhile(world):
    await sr.run_once(7, NOW)
    late = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=sr.WARSAW)
    assert await sr.run_once(7, late) == 1
    assert "Останній шанс" in world["sent"][-1][1]
    assert await sr.run_once(7, late) == 0


async def test_an_earned_badge_is_not_mentioned(world):
    world["checkins"] = [_checkin("Stout - Oatmeal", "Mon, 30 Nov 2026 18:00:00 +0000")]
    assert await sr.run_once(7, NOW) == 0 and world["sent"] == []
    calls = world["feed_calls"]
    assert await sr.run_once(7, NOW) == 0 and world["feed_calls"] == calls      # remembered: no more feed reads


async def test_dismissed_badges_and_night_hours_send_nothing(world):
    world["dismissed"] = {"Week 5"}
    assert await sr.run_once(7, NOW) == 0
    world["dismissed"] = set()
    assert await sr.run_once(7, NOW.replace(hour=3)) == 0 and world["feed_calls"] == 0


async def test_without_quota_it_waits_except_on_the_last_day(world):
    world["quota"] = 5
    assert await sr.run_once(7, NOW) == 0 and world["sent"] == []
    assert await sr.run_once(7, datetime.datetime(2026, 12, 6, 12, 0, tzinfo=sr.WARSAW)) == 1
    assert "сьогодні" in world["sent"][0][1]


def test_only_checkins_inside_the_window_and_of_the_style_count():
    items = [
        _checkin("Porter - Baltic", "Sun, 29 Nov 2026 12:00:00 +0000"),       # before
        _checkin("Porter - Baltic", "Sun, 29 Nov 2026 23:30:00 +0000"),       # already the 30th in Warsaw
        _checkin("IPA - American", "Tue, 01 Dec 2026 12:00:00 +0000"),        # wrong style
        _checkin("Stout - Imperial / Double", "Mon, 07 Dec 2026 12:00:00 +0000"),   # after
        _checkin("Stout - Milk / Sweet", "Sun, 06 Dec 2026 12:00:00 +0000"),
        {"created_at": "garbage"},
    ]
    assert sr.count_qualifying(BADGE, items) == 2
