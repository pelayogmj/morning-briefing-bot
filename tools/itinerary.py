"""Work out where the user is from the flights/trains in their calendar.

Looking only at *today's* events misses the days in the middle of a trip:
the outbound flight was days ago and the return is days away. This reads
every travel leg in a wide window instead, so "where am I now" is simply
"where did the last leg land".

Deliberately plain code, not an LLM call: the send-time gate runs it on
every poll (every 15 min), which has to stay free. And nothing here may be
stored or logged: this repo, its Actions logs and its briefing-state
branch are public. (Run times still hint at the current UTC offset; that
is unavoidable while the workflow runs in a public repo.)
"""
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from resolve_location import geocode

LOOKBACK_DAYS = 60
LOOKAHEAD_DAYS = 60
# A stop shorter than this before the next departure is a connection.
LAYOVER = timedelta(hours=5)
# With no onward/return leg in the calendar, assume the trip ended (or
# that the return simply wasn't added) after this long.
MAX_STAY_WITHOUT_ONWARD_LEG = timedelta(days=3)
# A destination this close to home counts as home (e.g. its airport).
HOME_RADIUS_KM = 50
# Arriving this late (local hour), that day's weather there is moot.
LATE_ARRIVAL_HOUR = 22

# Airport codes the geocoder gets wrong (checked live: FRA -> Franca,
# Brazil; DUB -> Dubai) or names after the airport rather than the city.
# Codes not listed here go to the geocoder, which knows most of them.
AIRPORT_CITIES = {
    "ARN": "Stockholm", "BGY": "Bergamo", "BUD": "Budapest", "CDG": "Paris",
    "CIA": "Rome", "DUB": "Dublin", "DUS": "Düsseldorf", "FCO": "Rome",
    "FRA": "Frankfurt am Main", "HAM": "Hamburg", "HND": "Tokyo",
    "JFK": "New York", "LCY": "London", "LGA": "New York", "LGW": "London",
    "LHR": "London", "LIN": "Milan", "LTN": "London", "MAN": "Manchester",
    "MEX": "Mexico City", "MXP": "Milan", "NRT": "Tokyo", "ORD": "Chicago",
    "ORY": "Paris", "SAW": "Istanbul", "SIN": "Singapore", "STN": "London",
    "STR": "Stuttgart",
}

# "Flight XX 12 Lisbon to Tokyo", "Flight to Tokyo (XX 12)",
# "Train to Zurich". Anchored at the start so someone else's trip
# ("Anna's flight to Oslo") doesn't count as the user's own.
LEG_PATTERN = re.compile(r"^\W*(?:flight|fly|train)\b.*\bto\s+(?P<destination>.+)$", re.IGNORECASE)
TRAILING_DETAIL = re.compile(r"\s*(?:[(\[,|@/]|\s[-–]\s|\b(?:with|via|at|for|on)\b).*$", re.IGNORECASE)
NOT_A_CITY = re.compile(r"\b(?:airport|station|work|office|gym)\b", re.IGNORECASE)


def parse_destination(title):
    """The city a travel event's title says it goes to, or None."""
    match = LEG_PATTERN.match(title.strip())
    if not match:
        return None
    destination = TRAILING_DETAIL.sub("", match.group("destination")).strip(" .!?")
    if not destination or NOT_A_CITY.search(destination):
        return None
    return destination


def parse_legs(items):
    """Travel legs from raw Calendar API items, in order of departure:
    [{"destination", "departs", "arrives"}], with tz-aware datetimes.

    All-day events are skipped (no departure/arrival time), as are
    declined invitations. Gmail adds its own copy of a booked flight next
    to a manually created one, so legs departing together are merged.
    """
    legs = {}
    for item in items:
        departs = item.get("start", {}).get("dateTime")
        arrives = item.get("end", {}).get("dateTime")
        destination = parse_destination(item.get("summary", ""))
        declined = any(
            a.get("self") and a.get("responseStatus") == "declined"
            for a in item.get("attendees", [])
        )
        if not departs or not arrives or not destination or declined:
            continue
        departs = datetime.fromisoformat(departs.replace("Z", "+00:00"))
        arrives = datetime.fromisoformat(arrives.replace("Z", "+00:00"))
        legs.setdefault(
            departs, {"destination": destination, "departs": departs, "arrives": arrives}
        )
    return [legs[departs] for departs in sorted(legs)]


def current_destination(legs, now):
    """The city name the last completed leg went to, or None for "home"."""
    landed = [leg for leg in legs if leg["arrives"] <= now]
    if not landed:
        return None
    last = landed[-1]
    has_onward_leg = any(leg["departs"] >= last["arrives"] for leg in legs)
    if not has_onward_leg and now - last["arrives"] > MAX_STAY_WITHOUT_ONWARD_LEG:
        return None
    return last["destination"]


def remaining_legs_today(legs, now, timezone_name):
    """Legs still to land today (the local day in `timezone_name`)."""
    tz = ZoneInfo(timezone_name)
    today = now.astimezone(tz).date()
    return [
        leg for leg in legs if leg["arrives"] > now and leg["arrives"].astimezone(tz).date() == today
    ]


def is_layover(leg, legs):
    return any(
        timedelta(0) <= other["departs"] - leg["arrives"] < LAYOVER for other in legs
    )


def distance_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (math.radians(float(v)) for v in (lat1, lon1, lat2, lon2))
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(a))


def spellings(name):
    """Ways to look `name` up, best first."""
    # "Zurich Hb" -> "Zurich", "Paris CDG" -> "Paris"
    city = re.sub(r"\s+(?:Hbf?|HB|HBF|[A-Z]{3})$", "", name)
    # Airlines write "Zuerich"; the geocoder only knows "Zürich".
    umlauts = city.replace("ue", "ü").replace("oe", "ö").replace("ae", "ä")
    return list(dict.fromkeys([AIRPORT_CITIES.get(name, name), city, umlauts]))


def resolve_place(name, home, geocode_fn=geocode):
    """Turn a city name into {"name", "lat", "lon", "timezone"}.

    Falls back to `home` (same shape) for no name, an unknown place, or
    anywhere within HOME_RADIUS_KM of home.
    """
    if not name or name.lower() == "home":
        return home
    found = next(filter(None, map(geocode_fn, spellings(name))), None)
    if not found:
        return home
    place_name, lat, lon, timezone_name = found
    if distance_km(lat, lon, home["lat"], home["lon"]) <= HOME_RADIUS_KM:
        return home
    return {
        "name": place_name,
        "lat": lat,
        "lon": lon,
        "timezone": timezone_name or home["timezone"],
    }


def current_place(legs, home, now, geocode_fn=geocode):
    """Where the user is right now."""
    return resolve_place(current_destination(legs, now), home, geocode_fn)


def places_today(legs, home, now, geocode_fn=geocode):
    """Every place the user spends part of today in, in order.

    Returns [(place, note)]: the current place first (unless the user has
    already left it), then today's destinations without mere connections
    or late-night arrivals. `note` is None on a day without travel.
    """
    here = current_place(legs, home, now, geocode_fn)
    remaining = remaining_legs_today(legs, now, here["timezone"])

    places = []
    for leg in remaining:
        if is_layover(leg, legs):
            continue
        place = resolve_place(leg["destination"], home, geocode_fn)
        if place["name"] == here["name"] or any(place["name"] == p["name"] for p, _ in places):
            continue
        arrival = leg["arrives"].astimezone(ZoneInfo(place["timezone"]))
        if arrival.hour >= LATE_ARRIVAL_HOUR:
            continue
        places.append((place, f"from {arrival:%H:%M} local time"))
    if not places:
        return [(here, None)]

    if remaining[0]["departs"] <= now:
        return places  # already under way
    departure = remaining[0]["departs"].astimezone(ZoneInfo(here["timezone"]))
    return [(here, f"until departure at {departure:%H:%M}"), *places]
