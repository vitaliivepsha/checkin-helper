"""Labels on beer lists: what an untried beer does for the viewer's badges."""

import datetime

import pytest

import badge_hints
import badge_stats as bs
import webapp_server as ws


def _badge(name, styles=None, countries=None, count=5, levels=100):
    out = {"badge": name, "count": count, "levels": levels}
    if styles is not None:
        out["styles"] = styles
    if countries is not None:
        out["countries"] = countries
    return out


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    monkeypatch.setattr(bs, "_style_badges", [_badge("Smoke", ["Smoked Beer"]), _badge("Sour", ["Sour - Gose"])])
    monkeypatch.setattr(bs, "_country_badges", [_badge("Belgium Trip", countries=["Belgium"])])
    monkeypatch.setattr(bs, "_special_badges", [])


def _history(style, n, brewery="Old Brewery", country="Poland"):
    return {f"{style}-{i}": {"style": style, "brewery": brewery, "country": country, "name": f"b{i}"} for i in range(n)}


def test_labels_from_five_beers_before_a_level(monkeypatch):
    new_level = badge_hints.Hints(_history("Smoked Beer", 9), {}).for_beer("Smoked Beer", "X", "Y")
    assert new_level == {"level": {"badge": "Smoke", "level": 2, "left": 1}}
    near = badge_hints.Hints(_history("Smoked Beer", 8), {}).for_beer("Smoked Beer", "X", "Y")
    assert near["level"]["left"] == 2
    for drunk, left in ((7, 3), (6, 4), (5, 5)):
        assert badge_hints.Hints(_history("Smoked Beer", drunk), {}).for_beer("Smoked Beer", "X", "Y")["level"]["left"] == left
    monkeypatch.setattr(bs, "_style_badges", [_badge("Smoke", ["Smoked Beer"], count=10)])
    assert badge_hints.Hints(_history("Smoked Beer", 4), {}).for_beer("Smoked Beer", "X", "Y") == {}    # 6 to go: no label


def test_a_badge_whose_computed_level_differs_from_the_real_one_is_not_promised():
    history = _history("Smoked Beer", 9)                                   # computed: level 1, one to go
    for earned, shown in (
        ({"Smoke": {"level": 1}}, True),                                    # agrees
        ({"Smoke": {"level": 3}}, False),                                   # Untappd counted more: unknown how far
        ({"Other": {"level": 2}}, False),                                   # never earned it, yet computed level 1
    ):
        assert bool(badge_hints.Hints(history, earned).for_beer("Smoked Beer", "X", "Y")) is shown, earned
    first = badge_hints.Hints(_history("Smoked Beer", 4), {"Other": {"level": 2}})   # level 0 and never earned: consistent
    assert first.for_beer("Smoked Beer", "X", "Y")["level"] == {"badge": "Smoke", "level": 1, "left": 1}


def test_the_country_comes_from_the_brewerys_beers_in_the_history():
    history = _history("Lager", 4, brewery="Abbey", country="Belgium")
    hints = badge_hints.Hints(history, {})
    assert hints.for_beer("Lager", "abbey", "New One")["level"]["badge"] == "Belgium Trip"
    assert hints.for_beer("Lager", "Unknown Brewery", "New One") == {}


def test_a_running_special_badge_is_mentioned_with_its_days_left(monkeypatch):
    monkeypatch.setattr(bs, "_special_badges", [
        {"badge": "Week 5", "kind": "style", "styles": ["Porter"], "activeFrom": "2026-12-01", "activeUntil": "2026-12-06"},
        {"badge": "At One Pub", "kind": "style", "styles": ["Porter"], "venueChain": "X",
         "activeFrom": "2026-12-01", "activeUntil": "2026-12-06"},
    ])
    hint = badge_hints.Hints({}, {}, today=datetime.date(2026, 12, 4)).for_beer("Porter - Baltic", "X", "Y")
    assert hint == {"special": {"badge": "Week 5", "daysRemaining": 2}}
    assert badge_hints.Hints({}, {}, today=datetime.date(2026, 12, 7)).for_beer("Porter - Baltic", "X", "Y") == {}


async def test_only_beers_not_in_the_history_are_labelled(monkeypatch):
    history = _history("Smoked Beer", 9)
    history["100"] = {"style": "Smoked Beer", "brewery": "B", "name": "had"}   # one of the nine is beer 100 of the list
    del history["Smoked Beer-0"]

    async def all_beers(user_id):
        return history

    async def earned(user_id):
        return {}

    async def profile(user_id):
        return None

    monkeypatch.setattr(ws.had_it_index, "get_all_beers", all_beers)
    monkeypatch.setattr(ws.badge_index, "get_all", earned)
    monkeypatch.setattr(ws.user_tokens, "get_profile", profile)
    ws._badge_hints_cache.clear()
    beers = [{"beerId": 100, "style": "Smoked Beer"}, {"beerId": 200, "style": "Smoked Beer"}]
    await ws._annotate_badge_hints(beers, 7)
    assert "badgeHint" not in beers[0] and beers[1]["badgeHint"]["level"]["left"] == 1


async def test_a_failure_leaves_the_list_as_it_was(monkeypatch):
    async def broken(user_id):
        raise RuntimeError("disk")

    monkeypatch.setattr(ws.had_it_index, "get_all_beers", broken)
    beers = [{"beerId": 1}]
    await ws._annotate_badge_hints(beers, 7)
    assert beers == [{"beerId": 1}]


def test_the_badges_filter_uses_the_same_rule_as_the_labels():
    history = _history("Smoked Beer", 9)
    rows = bs.compute_progress(history) + [{"name": "Venue", "kind": "venue", "done": False, "current": 4, "nextThreshold": 5}]
    assert badge_hints.near_levels(rows, {}) == {"Smoke": 1, "Sour": 5, "Belgium Trip": 5}   # not the venue one: nothing to drink
    assert "Smoke" not in badge_hints.near_levels(rows, {"Smoke": {"level": 3}})     # real level differs: not promised
