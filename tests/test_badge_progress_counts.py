"""compute_progress counts each distinct style/country once (it took ~5 s on a 30k-beer history when it matched every
beer against every badge). These check the grouped counting equals the plain beer-by-beer definition."""

import random

import badge_stats as bs


def _naive(beers, badge):
    exact, substring = bs._split_style_matchers(badge.get("styles", []))
    fields = [("style", True), ("name", badge.get("matchName")), ("brewery", badge.get("matchBrewery")),
              ("breweryType", badge.get("matchBreweryType"))]
    return sum(
        1 for b in beers.values()
        if any(on and b.get(f) and bs._style_matches(b[f], exact, substring) for f, on in fields)
    )


def _history(n=3000, seed=1):
    rng = random.Random(seed)
    words = [s.lstrip("=") for badge in bs._style_badges for s in badge.get("styles", [])] or ["IPA - American"]
    countries = sorted({c for badge in bs._country_badges for c in badge.get("countries", [])}) + ["Nowhere", ""]
    return {
        str(i): {
            "style": rng.choice(words + ["", None, "Unheard Of"]),
            "name": rng.choice(words + ["Plain Beer", None]),
            "brewery": rng.choice(words + ["Some Brewery", None]),
            "breweryType": rng.choice(["Home Brewery", "Micro Brewery", None]),
            "country": rng.choice(countries),
        }
        for i in range(n)
    }


def test_grouped_counting_equals_the_beer_by_beer_definition():
    beers = _history()
    rows = {r["name"]: r for r in bs.compute_progress(beers, is_supporter=True)}
    for badge in bs._style_badges:
        assert rows[badge["badge"]]["current"] == _naive(beers, badge), badge["badge"]
    for badge in bs._country_badges:
        wanted = {c.lower() for c in badge.get("countries", [])}
        expected = sum(1 for b in beers.values() if (b.get("country") or "").lower() in wanted)
        assert rows[badge["badge"]]["current"] == expected, badge["badge"]
