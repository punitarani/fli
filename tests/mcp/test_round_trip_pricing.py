"""Round-trip pricing: the pinned return row carries the real pair fare."""

from datetime import datetime

from fli.cli.utils import serialize_flight_result
from fli.mcp.server import _serialize_flight_result
from fli.models import Airline, Airport, FlightLeg, FlightResult


def _flight(dep: Airport, arr: Airport, price: float | None, hour: int = 9) -> FlightResult:
    return FlightResult(
        legs=[
            FlightLeg(
                airline=Airline.DL,
                flight_number="100",
                departure_airport=dep,
                arrival_airport=arr,
                departure_datetime=datetime(2027, 2, 5, hour, 0),
                arrival_datetime=datetime(2027, 2, 5, hour + 3, 0),
                duration=180,
            )
        ],
        price=price,
        currency="USD",
        duration=180,
        stops=0,
    )


def test_mcp_round_trip_reports_return_row_price():
    outbound = _flight(Airport.XNA, Airport.SAN, 484.0)
    daytime_return = _flight(Airport.SAN, Airport.XNA, 743.0)

    result = _serialize_flight_result((outbound, daytime_return), is_round_trip=True)

    assert result["price"] == 743.0


def test_mcp_round_trip_falls_back_to_outbound_price_when_return_has_none():
    outbound = _flight(Airport.XNA, Airport.SAN, 484.0)
    return_flight = _flight(Airport.SAN, Airport.XNA, None)

    result = _serialize_flight_result((outbound, return_flight), is_round_trip=True)

    assert result["price"] == 484.0


def test_cli_json_round_trip_reports_return_row_price_with_fallback():
    outbound = _flight(Airport.XNA, Airport.SAN, 484.0)
    daytime_return = _flight(Airport.SAN, Airport.XNA, 743.0)
    unpriced_return = _flight(Airport.SAN, Airport.XNA, None)

    assert serialize_flight_result((outbound, daytime_return))["price"] == 743.0
    assert serialize_flight_result((outbound, unpriced_return))["price"] == 484.0
