"""Who spends the MCP tokens: calls are counted per caller label and token fingerprint (never the token itself)."""

import pytest

import untappd_mcp


@pytest.fixture(autouse=True)
def clean_stats():
    untappd_mcp._call_times.clear()
    untappd_mcp._call_totals.clear()
    yield
    untappd_mcp._call_times.clear()
    untappd_mcp._call_totals.clear()


def test_calls_are_counted_under_the_label_of_the_caller():
    untappd_mcp._record_call("get_beer", "token-a")
    with untappd_mcp.caller("auto_toast"):
        untappd_mcp._record_call("get_my_friend_feed", "token-a")
        untappd_mcp._record_call("get_my_friend_feed", "token-a")
    stats = untappd_mcp.get_call_stats()
    by_label = {key.split(":")[0]: value for key, value in stats.items() if key != "_since"}
    assert by_label["other"]["lastHour"] == 1
    assert by_label["auto_toast"] == {"lastHour": 2, "total": 2}


def test_the_free_usage_read_is_not_counted_and_the_token_is_never_stored():
    untappd_mcp._record_call("get_untappd_api_usage", "secret-token-value")
    assert [k for k in untappd_mcp.get_call_stats() if k != "_since"] == []
    untappd_mcp._record_call("get_beer", "secret-token-value")
    keys = [k for k in untappd_mcp.get_call_stats() if k != "_since"]
    assert len(keys) == 1 and "secret" not in keys[0] and keys[0].startswith("other:")


def test_two_tokens_are_told_apart_and_old_calls_age_out():
    untappd_mcp._record_call("get_beer", "token-a")
    untappd_mcp._record_call("get_beer", "token-b")
    assert len([k for k in untappd_mcp.get_call_stats() if k != "_since"]) == 2
    for times in untappd_mcp._call_times.values():
        times[0] -= 7200                                   # two hours ago
    stats = untappd_mcp.get_call_stats()
    assert all(v["lastHour"] == 0 and v["total"] == 1 for k, v in stats.items() if k != "_since")


async def test_call_tool_records_each_real_call(monkeypatch):
    class Client:
        async def post(self, *a, **k):
            raise untappd_mcp.httpx.ConnectError("no network in tests")

    monkeypatch.setenv("UNTAPPD_MCP_URL", "https://mcp.invalid/")
    monkeypatch.setattr(untappd_mcp, "_get_client", lambda: Client())
    with untappd_mcp.caller("comment_watch"):
        with pytest.raises(untappd_mcp.UntappdMCPError):
            await untappd_mcp._call_tool("get_user_checkins", {"username": "x"}, "tok")
    stats = untappd_mcp.get_call_stats()
    assert any(k.startswith("comment_watch:") and v["total"] == 1 for k, v in stats.items() if k != "_since")
