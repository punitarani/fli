"""Airport search utilities for looking up airports by city or name."""

import heapq
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from fli.core.parsers import icao_to_iata
from fli.models import Airport, display_name
from fli.models.airport import AIRPORT_NAMES

# Curated mapping of city names and common abbreviations to IATA codes.
# Provides multi-airport groupings (e.g., "new york" -> JFK, LGA, EWR) and
# short aliases (e.g., "sf", "la", "nyc") that pure airport-name substring
# search would miss. Validated against the Airport enum at import time.
CITY_AIRPORTS: dict[str, list[str]] = {
    "new york": ["JFK", "LGA", "EWR"],
    "nyc": ["JFK", "LGA", "EWR"],
    "chicago": ["ORD", "MDW"],
    "washington": ["IAD", "DCA", "BWI"],
    "washington dc": ["IAD", "DCA", "BWI"],
    "london": ["LHR", "LGW", "STN", "LTN", "LCY"],
    "paris": ["CDG", "ORY"],
    "tokyo": ["NRT", "HND"],
    "osaka": ["KIX", "ITM"],
    "seoul": ["ICN", "GMP"],
    "beijing": ["PEK", "PKX"],
    "shanghai": ["PVG", "SHA"],
    "bangkok": ["BKK", "DMK"],
    "istanbul": ["IST", "SAW"],
    "moscow": ["SVO", "DME", "VKO"],
    "milan": ["MXP", "LIN"],
    "rome": ["FCO", "CIA"],
    "berlin": ["BER"],
    "mumbai": ["BOM"],
    "delhi": ["DEL"],
    "sao paulo": ["GRU", "CGH"],
    "rio": ["GIG", "SDU"],
    "rio de janeiro": ["GIG", "SDU"],
    "toronto": ["YYZ", "YTZ"],
    "montreal": ["YUL"],
    "mexico city": ["MEX"],
    "buenos aires": ["EZE", "AEP"],
    "dubai": ["DXB", "DWC"],
    "singapore": ["SIN"],
    "hong kong": ["HKG"],
    "taipei": ["TPE", "TSA"],
    "sydney": ["SYD"],
    "melbourne": ["MEL"],
    "san francisco": ["SFO", "OAK", "SJC"],
    "sf": ["SFO", "OAK", "SJC"],
    "bay area": ["SFO", "OAK", "SJC"],
    "los angeles": ["LAX", "BUR", "SNA", "ONT", "LGB"],
    "la": ["LAX", "BUR", "SNA", "ONT", "LGB"],
    "dallas": ["DFW", "DAL"],
    "houston": ["IAH", "HOU"],
    "atlanta": ["ATL"],
    "denver": ["DEN"],
    "seattle": ["SEA"],
    "boston": ["BOS"],
    "miami": ["MIA", "FLL"],
    "detroit": ["DTW"],
    "minneapolis": ["MSP"],
    "phoenix": ["PHX"],
    "orlando": ["MCO"],
    "las vegas": ["LAS"],
    "honolulu": ["HNL"],
}

for _city, _codes in CITY_AIRPORTS.items():
    for _code in _codes:
        if _code not in AIRPORT_NAMES:
            raise RuntimeError(f"CITY_AIRPORTS[{_city!r}] references unknown IATA code {_code!r}")

MatchType = Literal["iata_exact", "icao_exact", "iata_prefix", "city", "name"]


class AirportMatch(BaseModel):
    """A matched airport from a search query."""

    model_config = ConfigDict(frozen=True)

    code: Airport
    name: str
    match_type: MatchType
    score: float = Field(ge=0.0, le=100.0)


def search_airports(query: str, limit: int = 10) -> list[AirportMatch]:
    """Search airports by city name, airport name, or IATA code.

    Results are ranked by a 5-priority cascade, scored 0-100 (higher = better):

      1. iata_exact  (score 100) - query is an exact IATA code (e.g. "JFK")
      2. city        (score 90)  - query is an exact city/alias in CITY_AIRPORTS
      3. city        (score 80)  - query is a prefix of a city in CITY_AIRPORTS
      4. name        (score <=70) - query is a substring of an airport's name;
                                   earlier match position scores higher
      5. icao_exact  (score 65)  - query is a known 4-letter ICAO code (e.g. "KJFK")
      6. iata_prefix (score 60)  - query (<=3 chars) is a prefix of an IATA code

    An ICAO hit deliberately ranks below city and name matches: many ICAO codes
    are also ordinary word fragments ("sant" is Tucuman's SANT, "kind" is
    Indianapolis' KIND), and a partial "Santa..." search must not be hijacked.
    For genuine ICAO input nothing else matches, so it is still the top result.

    Within a single result list, each IATA code appears at most once: the
    highest-priority match wins.

    Args:
        query: Search string (e.g., "new york", "san fran", "JFK", "heathrow").
        limit: Maximum results to return. Values < 1 yield an empty list.

    Returns:
        List of matching airports sorted by relevance (best match first).

    """
    query_lower = query.strip().lower()
    if not query_lower or limit < 1:
        return []

    # Rank lightweight (-score, code, match_type) tuples and only build
    # AirportMatch models for the final top ``limit`` results.
    ranked: list[tuple[float, str, MatchType]] = []
    seen_codes: set[str] = set()

    def _add(code: str, match_type: MatchType, score: float) -> None:
        if code not in seen_codes:
            ranked.append((-score, code, match_type))
            seen_codes.add(code)

    # Priority 1: Exact IATA code match
    query_upper = query.strip().upper()
    if query_upper in Airport.__members__:
        _add(query_upper, "iata_exact", 100.0)

    # Priority 2: Exact city name lookup (handles "new york" -> JFK, LGA, EWR)
    if query_lower in CITY_AIRPORTS:
        for code in CITY_AIRPORTS[query_lower]:
            _add(code, "city", 90.0)

    # Priority 3: Partial city name match (handles "new yo" matching "new york")
    else:
        for city, codes in CITY_AIRPORTS.items():
            if city.startswith(query_lower):
                for code in codes:
                    _add(code, "city", 80.0)

    # Priority 4: Airport name substring match.
    # Match on the name users see, not the internal " (CODE)" uniqueness suffix.
    # The lowered display names are computed once and cached on the function.
    lowered_names = getattr(search_airports, "_lowered_names", None)
    if lowered_names is None:
        lowered_names = search_airports._lowered_names = {
            code: name.removesuffix(f" ({code})").lower() for code, name in AIRPORT_NAMES.items()
        }
    for code, name_lower in lowered_names.items():
        if code in seen_codes:
            continue
        pos = name_lower.find(query_lower)
        if pos >= 0:
            # 0.1-per-position weight keeps name matches (max ~70) below
            # city matches (80) regardless of where the substring lands.
            ranked.append((-(70.0 - (pos * 0.1)), code, "name"))
            seen_codes.add(code)

    # Priority 5: Exact ICAO code match (e.g. "KJFK" -> JFK), mirroring resolve_airport().
    # Scored below city/name matches on purpose - see the docstring.
    iata_from_icao = icao_to_iata(query_upper)
    if iata_from_icao in Airport.__members__:
        _add(iata_from_icao, "icao_exact", 65.0)

    # Priority 6: IATA code prefix match (handles "SF" matching "SFO").
    if len(query_upper) <= 3:
        for code in AIRPORT_NAMES:
            if code.startswith(query_upper):
                _add(code, "iata_prefix", 60.0)

    # Sort by score descending, then by IATA code alphabetically (codes are unique).
    return [
        AirportMatch(
            code=Airport[code], name=display_name(Airport[code]), match_type=match_type, score=-neg
        )
        for neg, code, match_type in heapq.nsmallest(limit, ranked)
    ]
