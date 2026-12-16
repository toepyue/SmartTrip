"""LIVE 适配器测试（P1）。

全部通过 ``httpx.MockTransport`` 注入假 HTTP 响应，**不触发真实 API、不消耗免费额度**。
覆盖：认证正确性（含 Hotelbeds SHA256 签名）、统一模型映射、API 错误/空结果处理，
以及 travel_adapter 的 MOCK/LIVE 切换与 fallback。
"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import httpx
import pytest

from app.adapters import travel_adapter
from app.adapters.base import AdapterError, envelope, format_utc, live_clock, load_fixture
from app.adapters.live.destination_codes import resolve_destination_code
from app.adapters.live.fx_live_adapter import LiveFxAdapter
from app.adapters.live.hotelbeds_adapter import HotelbedsAdapter
from app.adapters.live.ignav_adapter import IgnavAdapter, resolve_airport
from app.agent.deterministic_planner import DeterministicPlanner
from app.agent.state import BudgetDefaults, ConfirmedInput, DemoOptions, Fx, Lodging, Transport


def _client(handler, base_url="https://example.test"):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url=base_url)


# ---- Ignav ----

IGNAV_ONE_WAY = {
    "origin": "PVG",
    "destination": "TYO",
    "departure_date": "2026-12-20",
    "observed_at": "2026-12-14T10:00:00Z",
    "itineraries": [
        {
            "ignav_id": "igv-1",
            "price": {"amount": 320.5, "currency": "USD", "status": "available"},
            "cabin_class": "economy",
            "has_mixed_carriers": False,
            "outbound": {
                "carrier": "MU",
                "duration_minutes": 200,
                "segments": [
                    {
                        "marketing_carrier_code": "MU",
                        "flight_number": "MU123",
                        "operating_carrier_name": "China Eastern",
                        "departure_airport": "PVG",
                        "arrival_airport": "TYO",
                        "departure_time_utc": "2026-12-20T01:00:00Z",
                        "arrival_time_utc": "2026-12-20T04:20:00Z",
                        "duration_minutes": 200,
                    }
                ],
            },
        }
    ],
}


def test_resolve_airport_maps_city_names():
    assert resolve_airport("Shanghai") == "PVG"
    assert resolve_airport("tokyo") == "TYO"
    assert resolve_airport("PVG") == "PVG"  # 已是机场码则原样透传


def test_ignav_one_way_maps_to_transport():
    captured = {}

    def handler(request):
        captured["path"] = request.url.path
        captured["key"] = request.headers.get("X-Api-Key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=IGNAV_ONE_WAY)

    result = IgnavAdapter(api_key="k", client=_client(handler)).search_one_way(
        "Shanghai", "Tokyo", "2026-12-20"
    )
    assert captured["path"] == "/fares/one-way"
    assert captured["key"] == "k"
    assert captured["body"]["origin"] == "PVG"
    assert captured["body"]["destination"] == "TYO"

    t = result[0]
    assert t.source_id == "igv-1"
    assert t.mode == "LIVE"
    assert t.price == "320.50"
    assert t.currency == "USD"
    assert t.depart_utc == "2026-12-20T01:00:00Z"
    assert t.arrive_utc == "2026-12-20T04:20:00Z"
    assert t.airline == "China Eastern"
    assert t.flight_number == "MU123"
    assert t.stops == 0
    assert t.duration_minutes == 200
    assert t.raw["provider_observed_at"] == "2026-12-14T10:00:00Z"


def test_ignav_connecting_itinerary_flattens_segments():
    two_segments = {
        "itineraries": [
            {
                "ignav_id": "igv-2",
                "price": {"amount": "400.00", "currency": "USD"},
                "outbound": {
                    "segments": [
                        {
                            "operating_carrier_name": "AA",
                            "flight_number": "AA1",
                            "departure_time_utc": "2026-12-20T01:00:00Z",
                            "arrival_time_utc": "2026-12-20T03:00:00Z",
                            "duration_minutes": 120,
                        },
                        {
                            "operating_carrier_name": "AA",
                            "flight_number": "AA2",
                            "departure_time_utc": "2026-12-20T04:00:00Z",
                            "arrival_time_utc": "2026-12-20T06:00:00Z",
                            "duration_minutes": 120,
                        },
                    ]
                },
            }
        ]
    }

    def handler(request):
        return httpx.Response(200, json=two_segments)

    result = IgnavAdapter(api_key="k", client=_client(handler)).search_one_way(
        "Shanghai", "Tokyo", "2026-12-20"
    )
    t = result[0]
    assert t.stops == 1
    assert t.depart_utc == "2026-12-20T01:00:00Z"  # 首段起飞
    assert t.arrive_utc == "2026-12-20T06:00:00Z"  # 末段到达
    assert t.flight_number is None  # 连接行程不合并航班号


def test_ignav_booking_link_returns_first_url():
    def handler(request):
        return httpx.Response(
            200,
            json={"booking_options": [{"links": [{"url": "https://ota.example/buy"}]}]},
        )

    adapter = IgnavAdapter(api_key="k", client=_client(handler))
    assert adapter.booking_link("igv-1") == "https://ota.example/buy"


def test_ignav_http_error_raises_adapter_error():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    adapter = IgnavAdapter(api_key="k", client=_client(handler))
    with pytest.raises(AdapterError):
        adapter.search_one_way("Shanghai", "Tokyo", "2026-12-20")


def test_ignav_empty_result_returns_empty_list():
    def handler(request):
        return httpx.Response(200, json={"itineraries": []})

    result = IgnavAdapter(api_key="k", client=_client(handler)).search_one_way(
        "Shanghai", "Tokyo", "2026-12-20"
    )
    assert result == []


# ---- Hotelbeds ----

HOTELBEDS_RESPONSE = {
    "hotels": {
        "hotels": [
            {
                "code": 12345,
                "name": "Test Hotel Tokyo",
                "currency": "JPY",
                "minRate": "100.00",
                "maxRate": "150.00",
                "rooms": [
                    {
                        "code": "DBL.ST",
                        "name": "Double Standard",
                        "rates": [
                            {
                                "rateKey": "RK|1",
                                "rateClass": "NOR",
                                "rateType": "BOOKABLE",
                                "net": "120.00",
                                "boardCode": "BB",
                                "paymentType": "AT_WEB",
                            }
                        ],
                    }
                ],
            }
        ],
        "total": 1,
    }
}


def test_hotelbeds_signature_and_mapping(monkeypatch):
    monkeypatch.setattr("app.adapters.live.hotelbeds_adapter.time.time", lambda: 1234567890)
    captured = {}

    def handler(request):
        captured["api_key"] = request.headers.get("Api-key")
        captured["signature"] = request.headers.get("X-Signature")
        captured["path"] = request.url.path
        captured["method"] = request.method
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=HOTELBEDS_RESPONSE)

    adapter = HotelbedsAdapter(api_key="k", api_secret="s", client=_client(handler))
    result = adapter.search_hotels("NRT", "2026-12-20", "2026-12-22")

    assert captured["path"] == "/hotel-api/1.0/hotels"
    assert captured["method"] == "POST"
    assert captured["api_key"] == "k"
    assert captured["signature"] == hashlib.sha256(b"ks1234567890").hexdigest()
    assert captured["body"]["stay"] == {"checkIn": "2026-12-20", "checkOut": "2026-12-22"}
    assert captured["body"]["occupancies"] == [{"rooms": 1, "adults": 1, "children": 0}]
    assert captured["body"]["destination"] == {"code": "NRT"}

    lodging = result[0]
    assert lodging.mode == "LIVE"
    assert lodging.name == "Test Hotel Tokyo"
    assert lodging.hotel_code == "12345"
    assert lodging.room_type == "Double Standard"
    assert lodging.price_per_night == "120.00"
    assert lodging.nights == 2
    assert lodging.total == "240.00"
    assert lodging.currency == "JPY"
    assert lodging.commute_to_office_min is None
    assert lodging.local_transport_total is None


def test_hotelbeds_empty_result_returns_empty_list():
    def handler(request):
        return httpx.Response(200, json={"hotels": {"hotels": []}})

    adapter = HotelbedsAdapter(api_key="k", api_secret="s", client=_client(handler))
    assert adapter.search_hotels("NRT", "2026-12-20", "2026-12-22") == []


def test_hotelbeds_http_error_raises_adapter_error():
    def handler(request):
        return httpx.Response(401, json={"error": "unauthorized"})

    adapter = HotelbedsAdapter(api_key="k", api_secret="s", client=_client(handler))
    with pytest.raises(AdapterError):
        adapter.search_hotels("NRT", "2026-12-20", "2026-12-22")


def test_hotelbeds_resolve_cert_path_supports_backend_relative(tmp_path, monkeypatch):
    from app.adapters.live import hotelbeds_adapter

    backend_dir = tmp_path / "backend"
    cert = backend_dir / "secrets" / "client.crt"
    cert.parent.mkdir(parents=True)
    cert.write_text("dummy")

    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    monkeypatch.setattr(hotelbeds_adapter, "_BACKEND_DIR", backend_dir)

    assert hotelbeds_adapter._resolve_cert_path("secrets/client.crt") == str(cert)
    assert hotelbeds_adapter._resolve_cert_path(str(cert)) == str(cert)
    assert hotelbeds_adapter._resolve_cert_path("") == ""


# ---- Hotelbeds 目的地码映射 ----

def test_destination_code_resolution():
    assert resolve_destination_code("Tokyo") == "NRT"
    assert resolve_destination_code("tokyo") == "NRT"
    assert resolve_destination_code("  TOKYO  ") == "NRT"
    assert resolve_destination_code("东京") == "NRT"
    assert resolve_destination_code("東京") == "NRT"
    assert resolve_destination_code("Shanghai") == "PVG"
    assert resolve_destination_code("上海") == "PVG"
    assert resolve_destination_code("北京") == "PEK"
    assert resolve_destination_code("Osaka") == "ITM"
    assert resolve_destination_code("大阪") == "ITM"
    assert resolve_destination_code("京都") == "KIX"
    assert resolve_destination_code("Singapore") == "SIN"
    assert resolve_destination_code("新加坡") == "SIN"
    assert resolve_destination_code("巴黎") == "PAR"
    assert resolve_destination_code("首尔") == "ICN"
    assert resolve_destination_code("London") == "LON"
    assert resolve_destination_code("伦敦") == "LON"
    assert resolve_destination_code("New York") == "NYC"
    assert resolve_destination_code("纽约") == "NYC"


def test_destination_code_unknown_returns_none():
    assert resolve_destination_code("Atlantis") is None
    assert resolve_destination_code("") is None


# ---- Live FX ----

FX_RESPONSE = {
    "amount": 1.0,
    "base": "CNY",
    "date": "2026-12-13",
    "rates": {"JPY": 21.0, "USD": 0.14, "EUR": 0.12},
}


def test_fx_live_maps_inverted_rates_to_cny():
    def handler(request):
        return httpx.Response(200, json=FX_RESPONSE)

    rates = LiveFxAdapter(client=_client(handler)).rates()
    by_id = {fx.source_id: fx for fx in rates}
    assert list(by_id) == ["FX-BASE", "FX-JPY-CNY", "FX-USD-CNY", "FX-EUR-CNY"]
    assert by_id["FX-BASE"].rate == "1"
    assert by_id["FX-BASE"].from_ == "CNY"
    assert by_id["FX-JPY-CNY"].rate == "0.047619"  # 1/21
    assert by_id["FX-USD-CNY"].rate == "7.142857"  # 1/0.14
    assert all(fx.mode == "LIVE" for fx in rates)


# ---- travel_adapter MOCK/LIVE 切换 ----

def test_live_ready_is_false_by_default(monkeypatch):
    # 默认 SMARTTRIP_LIVE 未开启 → 走 MOCK。
    monkeypatch.delenv("SMARTTRIP_LIVE", raising=False)
    assert travel_adapter._live_ready() is False


def test_live_ready_requires_switch_and_all_credentials(monkeypatch):
    monkeypatch.setenv("SMARTTRIP_LIVE", "1")
    monkeypatch.setenv("IGNAV_API_KEY", "k")
    monkeypatch.setenv("HOTELBEDS_API_KEY", "k")
    monkeypatch.setenv("HOTELBEDS_API_SECRET", "s")
    monkeypatch.setenv("HOTELBEDS_CLIENT_CERT_PATH", "/tmp/cert.pem")
    monkeypatch.setenv("HOTELBEDS_CLIENT_KEY_PATH", "/tmp/key.pem")
    assert travel_adapter._live_ready() is True


def test_live_evidence_not_flagged_as_future_with_real_now():
    # LIVE 适配器用真实时钟打 observed_at；校验器用 now=None（真实时钟）时，
    # 不应再误报“观测时间在未来”（回归：曾统一用 demo_clock 做 now）。
    observed = live_clock()
    transport = Transport.model_validate({
        **envelope("igv-1", "transport", observed, mode="LIVE"),
        "price": "320.50", "currency": "USD",
        "depart_utc": "2026-12-20T01:00:00Z", "arrive_utc": "2026-12-20T04:20:00Z",
    })
    lodging = Lodging.model_validate({
        **envelope("H-LIVE", "lodging", observed, mode="LIVE"),
        "price_per_night": "96.80", "nights": 2, "total": "193.60", "currency": "EUR",
    })
    fx = [
        Fx.model_validate({**envelope("FX-BASE", "fx", observed, mode="LIVE"),
                           "from_": "CNY", "to": "CNY", "rate": "1"}),
        Fx.model_validate({**envelope("FX-USD-CNY", "fx", observed, mode="LIVE"),
                           "from_": "USD", "to": "CNY", "rate": "6.698372"}),
        Fx.model_validate({**envelope("FX-EUR-CNY", "fx", observed, mode="LIVE"),
                           "from_": "EUR", "to": "CNY", "rate": "7.189589"}),
    ]
    options = DemoOptions(
        transport=[transport], lodging=[lodging], routes=[], fx_rates=fx,
        budget_defaults=BudgetDefaults(
            meals={"amount": "600.00", "currency": "CNY"},
            contingency={"amount": "300.00", "currency": "CNY"},
        ),
    )
    confirmed = ConfirmedInput(
        trip_id="t", input_version_id="v", version_num=1, status="confirmed",
        origin="Shanghai", destination="Tokyo",
        start_date="2026-12-20", end_date="2026-12-22", timezone="Asia/Tokyo",
        budget_amount="5000", currency="CNY", fixed_events=[], preferences=[],
    )
    outcome = DeterministicPlanner().plan(confirmed, options, now=None)
    reasons = outcome.draft.validation.reasons
    assert not any("observed after the current time" in r for r in reasons), reasons


def test_live_ready_requires_mtls_cert(monkeypatch):
    monkeypatch.setenv("SMARTTRIP_LIVE", "1")
    monkeypatch.setenv("IGNAV_API_KEY", "k")
    monkeypatch.setenv("HOTELBEDS_API_KEY", "k")
    monkeypatch.setenv("HOTELBEDS_API_SECRET", "s")
    monkeypatch.delenv("HOTELBEDS_CLIENT_CERT_PATH", raising=False)
    monkeypatch.delenv("HOTELBEDS_CLIENT_KEY_PATH", raising=False)
    assert travel_adapter._live_ready() is False


def test_load_demo_options_falls_back_to_mock_on_live_error(monkeypatch):
    monkeypatch.setattr(travel_adapter, "_live_ready", lambda: True)
    monkeypatch.setattr(
        travel_adapter,
        "_load_live_options",
        lambda *a, **k: (_ for _ in ()).throw(AdapterError("provider down")),
    )
    options = travel_adapter.load_demo_options(
        "Shanghai", "Tokyo", "2026-11-16", "2026-11-18", "Asia/Tokyo"
    )
    assert all(item.mode == "MOCK" for item in options.transport)
    assert options.transport  # 回退到东京 MOCK 夹具


def test_load_demo_options_returns_live_options_when_ready(monkeypatch):
    live_transport = Transport.model_validate(
        {
            **envelope("T-LIVE", "transport", live_clock(), mode="LIVE"),
            "price": "320.50",
            "currency": "USD",
            "arrive_utc": "2026-12-20T04:20:00Z",
        }
    )
    bd = BudgetDefaults.model_validate(load_fixture()["budget_defaults"])
    live = DemoOptions(transport=[live_transport], budget_defaults=bd)

    monkeypatch.setattr(travel_adapter, "_live_ready", lambda: True)
    monkeypatch.setattr(travel_adapter, "_load_live_options", lambda *a, **k: live)

    options = travel_adapter.load_demo_options(
        "Shanghai", "Tokyo", "2026-12-20", "2026-12-22", "Asia/Tokyo"
    )
    assert options is live
    assert options.transport[0].mode == "LIVE"


def test_unified_city_resolution_codes_and_hubs():
    from app.adapters.live.cities import infer_timezone

    assert resolve_destination_code("LON") == "LON"
    assert resolve_destination_code("LHR") == "LON"
    assert resolve_destination_code("San Francisco") == "SFO"
    assert resolve_destination_code("London, UK") == "LON"
    assert resolve_airport("London") == "LON"
    assert resolve_airport("LHR") == "LHR"
    assert resolve_airport("Singapore") == "SIN"
    assert resolve_airport("San Francisco") == "SFO"
    assert infer_timezone("London") == "Europe/London"
    assert infer_timezone("NYC") == "America/New_York"


def test_fx_live_supports_gbp_and_custom_base_currency():
    def handler(request):
        assert request.url.params["from"] == "USD"
        assert "to" not in request.url.params
        return httpx.Response(
            200,
            json={"amount": 1.0, "base": "USD", "rates": {"GBP": 0.8, "CNY": 7.2, "EUR": 0.9}},
        )

    rates = LiveFxAdapter(client=_client(handler)).rates(base_currency="USD")
    by_id = {fx.source_id: fx for fx in rates}
    assert by_id["FX-BASE"].from_ == "USD"
    assert by_id["FX-GBP-USD"].rate == "1.250000"
    assert by_id["FX-CNY-USD"].from_ == "CNY"


def test_load_demo_options_raises_clear_error_for_non_mock_city_on_live_failure(monkeypatch):
    monkeypatch.setattr(travel_adapter, "_live_ready", lambda: True)
    monkeypatch.setattr(
        travel_adapter,
        "_load_live_options",
        lambda *a, **k: (_ for _ in ()).throw(AdapterError("Ignav timeout")),
    )
    with pytest.raises(AdapterError, match="Ignav timeout"):
        travel_adapter.load_demo_options(
            "Shanghai", "London", "2026-12-20", "2026-12-22", "Europe/London"
        )


def test_system_mode_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    monkeypatch.delenv("SMARTTRIP_LIVE", raising=False)
    resp = TestClient(app).get("/api/v1/system/mode")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data_mode"] == "MOCK"
    assert "GBP" in body["supported_currencies"]
    assert "USD" in body["supported_currencies"]
