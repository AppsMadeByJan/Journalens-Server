from datetime import date

import httpx

from app.services.weather import ARCHIVE_URL, fetch_weather, weather_icon_for_code


def test_weather_icon_for_code_covers_every_documented_wmo_code():
    # Every code Open-Meteo's `weathercode` can return, per their docs.
    documented_codes = [0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99]
    for code in documented_codes:
        icon = weather_icon_for_code(code)
        assert icon in {"clear", "partly-cloudy", "cloud", "fog", "drizzle", "rain", "snow", "thunderstorm"}


def test_weather_icon_for_code_specific_mappings():
    assert weather_icon_for_code(0) == "clear"
    assert weather_icon_for_code(3) == "cloud"
    assert weather_icon_for_code(61) == "rain"
    assert weather_icon_for_code(75) == "snow"
    assert weather_icon_for_code(95) == "thunderstorm"


def test_weather_icon_for_code_unknown_and_none():
    assert weather_icon_for_code(None) is None
    assert weather_icon_for_code(12345) is None


def test_fetch_weather_returns_code_and_temperature(respx_mock):
    respx_mock.get(ARCHIVE_URL).mock(
        return_value=httpx.Response(
            200, json={"daily": {"weathercode": [61], "temperature_2m_mean": [14.2]}}
        )
    )
    result = fetch_weather(52.0, 5.0, date(2026, 8, 22))
    assert result is not None
    assert result.code == 61
    assert result.temperature == 14.2


def test_fetch_weather_returns_none_on_missing_data(respx_mock):
    respx_mock.get(ARCHIVE_URL).mock(
        return_value=httpx.Response(200, json={"daily": {"weathercode": [], "temperature_2m_mean": []}})
    )
    assert fetch_weather(52.0, 5.0, date(2026, 8, 22)) is None


def test_fetch_weather_returns_none_on_http_error(respx_mock):
    respx_mock.get(ARCHIVE_URL).mock(return_value=httpx.Response(500))
    assert fetch_weather(52.0, 5.0, date(2026, 8, 22)) is None
