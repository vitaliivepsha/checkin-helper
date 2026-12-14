"""The large stores are written with one json.dumps and one write: json.dump streaming into a file made the same
8 MB had_it_index save take 1.7 s instead of 0.4 s, all of it blocking the event loop (measured, audit R6)."""

import json
from pathlib import Path

import pytest

import had_it_index
import lens_log

ROOT = Path(__file__).resolve().parent.parent
LARGE_STORES = ["badge_index", "had_it_index", "lens_confirmations", "lens_log", "lens_rejections", "lens_review", "venue_index"]


@pytest.mark.parametrize("module", LARGE_STORES)
def test_large_stores_do_not_stream_json_dump_into_the_file(module):
    source = (ROOT / f"{module}.py").read_text(encoding="utf-8")
    assert "json.dump(" not in source, f"{module}.py streams json.dump into a file; use f.write(json.dumps(...))"


async def test_the_written_file_is_the_same_compact_json_as_before(tmp_path):
    lens_log.init(str(tmp_path))
    await lens_log.record([{"name": "Hazy", "brewery": "B"}], [{"matched": False, "candidates": []}])
    text = (tmp_path / "lens_log.json").read_text(encoding="utf-8")
    assert text == json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))   # compact, no trailing newline
    lens_log.init(str(tmp_path))                                                             # and it loads back
    assert len((await lens_log.report())["unmatched"]) == 1
