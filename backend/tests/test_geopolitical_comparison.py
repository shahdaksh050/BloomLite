"""Coverage, provenance and direction checks for the event-to-stock comparison."""

from datetime import UTC, datetime

import pytest

from app import main
from app.adapters.live_feeds import classify_event_tags
from app.impact_engine.knowledge_graph import score_event_impacts
from app.schemas.truth import DataStatus, FreshnessLabel, MarketQuote, SourceTier, VerifiedEvent
from app.services.hub import BloomLiteHub


def score(routes, tags, sectors=None):
    return score_event_impacts(
        event_id="test", chokepoints=routes, shock_tags=tags, affected_sectors=sectors or [],
        affected_symbols=[], shock_magnitude=0.9, max_results=49,
    )


def test_no_duplicate_channel_and_opposing_business_models():
    route = ["STRAIT_OF_HORMUZ"]
    bands = score(route, [])
    assert bands == score(route * 2, ["BRENT_CRUDE", "DEFENSE_SPEND", "BRENT_CRUDE"])
    assert len(bands) == len({b.symbol for b in bands}) > 12
    lookup = {b.symbol: b for b in bands}
    assert lookup["ONGC.NS"].p50_pct > lookup["RELIANCE.NS"].p50_pct > 0 > lookup["BPCL.NS"].p50_pct
    assert "marketing margins" in lookup["BPCL.NS"].plain_english_reason
    assert all(b.causal_path[0] == "Strait of Hormuz" for b in bands)
    assert score([], [], ["BANKING"]) == []
    assert all(b.market == "IN" for b in score([], ["USD_STRENGTH"]))


@pytest.mark.parametrize(("text", "routes"), [
    ("Tankers reroute in the Red Sea", ["RED_SEA_BAB_EL_MANDEB"]),
    ("OPEC meets to review crude production", []),
    ("TSMC and Nvidia launch new chips", []),
    ("Iran condemns an airstrike in Iraq", []),
    ("Taiwan Strait blockade affects chip supplies", ["TAIWAN_STRAIT"]),
])
def test_locations_require_route_context(text, routes):
    assert classify_event_tags(text)[0] == routes


def test_nonfinancial_terms_do_not_create_shocks():
    _, tags, sectors, *_ = classify_event_tags("West Bank raids amid a UN leadership crisis")
    assert not tags and "BANKING" not in sectors


async def test_route_and_macro_scenarios_are_isolated():
    hub = BloomLiteHub()
    for key, expected in [
        ("HORMUZ_CRISIS", ["STRAIT_OF_HORMUZ"]), ("RED_SEA_FREIGHT", ["RED_SEA_BAB_EL_MANDEB"]),
        ("TAIWAN_SEMI_SHOCK", ["TAIWAN_STRAIT"]), ("FED_HAWKISH_SURPRISE", []),
    ]:
        result = await hub.simulate_scenario(key)
        event = result["event"]
        assert event["chokepoints"] == expected
        assert event["provenance"]["freshness_label"] == "SYNTHETIC_FIXTURE"
        assert event["impacts"] and not hub.event_comparisons and not hub.events
        if key == "TAIWAN_SEMI_SHOCK":
            assert next(b for b in event["impacts"] if b["symbol"] == "DIXON.NS")["p50_pct"] < 0
        if key == "FED_HAWKISH_SURPRISE":
            assert "SEMI_SUPPLY" not in event["shock_tags"]
            assert next(b for b in event["impacts"] if b["symbol"] == "TITAN.NS")["p50_pct"] < 0


async def test_report_and_quote_gates_are_independent(monkeypatch):
    hub = BloomLiteHub()
    monkeypatch.setattr(main, "hub", hub)
    event = VerifiedEvent.model_validate((await hub.simulate_scenario("HORMUZ_CRISIS"))["event"])
    hub.event_comparisons[event.event_id] = event.impacts
    event.impacts = event.impacts[:12]
    hub.events = [event]
    assert not main.gods_eye(comparison=True)["events"][0]["impacts"]
    event.provenance = event.provenance.model_copy(update={"status": DataStatus.VERIFIED})

    event.provenance.source_tier = SourceTier.T3_CORROBORATED_WIRE
    event.provenance.freshness_label = FreshnessLabel.DELAYED_15M
    q = MarketQuote(
        symbol="XOM", name="Exxon", market="US", sector="ENERGY", currency="USD",
        price=101, prev_close=100, change_pct=1, provenance=event.provenance.model_copy(),
    )
    q.provenance.published_at_utc = datetime.now(UTC)
    hub.quotes = [q]
    assert len(main.gods_eye()["events"][0]["impacts"]) == 12
    view = main.gods_eye(comparison=True)
    assert len(view["events"][0]["impacts"]) > 12
    assert view["market_moves"]["XOM"]["change_pct"] == 1
    event.provenance.status = DataStatus.CORROBORATING
    event.provenance.source_tier = SourceTier.T4_UNVERIFIED
    q.provenance.status = DataStatus.STALE
    view = main.gods_eye(comparison=True)
    assert view["market_moves"]["XOM"]["change_pct"] is None
    assert not view["events"][0]["impacts"]
    assert all("p50_pct" not in row for row in view["events"][0]["exposures"])
    for status in [DataStatus.STALE, DataStatus.DEGRADED, DataStatus.CONFLICTING]:
        event.provenance.status = status
        blocked = main.gods_eye(comparison=True)["events"][0]
        assert not blocked["impacts"] and "exposures" not in blocked
