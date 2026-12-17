import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from itinerary import (
    current_place,
    parse_destination,
    parse_legs,
    places_today,
    resolve_place,
    spellings,
)

HOME = {"name": "Zurich", "lat": "47.37", "lon": "8.54", "timezone": "Europe/Zurich"}
CITIES = {
    "Zürich": ("Zurich", 47.36667, 8.55, "Europe/Zurich"),
    "Lisbon": ("Lisbon", 38.72, -9.13, "Europe/Lisbon"),
    "Tokyo": ("Tokyo", 35.69, 139.69, "Asia/Tokyo"),
    "Geneva": ("Geneva", 46.2, 6.15, "Europe/Zurich"),
}


def geocode(name):
    return CITIES.get(name)


def event(title, start, end, **extra):
    return {"summary": title, "start": {"dateTime": start}, "end": {"dateTime": end}, **extra}


def at(text):
    return datetime.fromisoformat(text)


# Out on the 3rd via Lisbon, back on the 10th in the afternoon. Gmail's
# duplicate of the first flight is included, as on a real calendar.
TRIP = [
    event("Flight XX 1 Zuerich to Lisbon", "2027-03-03T07:40:00+01:00", "2027-03-03T10:30:00+01:00"),
    event("Flight to Lisbon (XX 1)", "2027-03-03T07:40:00+01:00", "2027-03-03T10:30:00+01:00"),
    event("Flight XX 2 Lisbon to Tokyo", "2027-03-03T11:30:00+01:00", "2027-03-03T13:15:00+01:00"),
    event("Gym", "2027-03-05T10:00:00+01:00", "2027-03-05T11:00:00+01:00"),
    event("Flight XX 3 Tokyo to Lisbon", "2027-03-10T13:50:00+01:00", "2027-03-10T18:55:00+01:00"),
    event("Flight XX 4 Lisbon to Zuerich", "2027-03-10T20:05:00+01:00", "2027-03-10T20:55:00+01:00"),
]


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Flight XX 12 Lisbon to Tokyo", "Tokyo"),
        ("Flight to Frankfurt am Main (XX 34)", "Frankfurt am Main"),
        ("✈️ Flight to Oslo with Sam", "Oslo"),
        ("Train to Zurich", "Zurich"),
        ("Anna's flight to Oslo", None),
        ("Train to the airport", None),
        ("Training", None),
        ("Talk to Sam", None),
    ],
)
def test_parse_destination(title, expected):
    assert parse_destination(title) == expected


def test_parse_legs_merges_duplicates_and_ignores_other_events():
    assert [leg["destination"] for leg in parse_legs(TRIP)] == [
        "Lisbon", "Tokyo", "Lisbon", "Zuerich",
    ]


def test_parse_legs_skips_declined_invitations():
    declined = event(
        "Flight to Tokyo", "2027-03-03T07:40:00+01:00", "2027-03-03T10:30:00+01:00",
        attendees=[{"self": True, "responseStatus": "declined"}],
    )
    assert parse_legs([declined]) == []


@pytest.mark.parametrize(
    "now, expected",
    [
        ("2027-03-02T07:00:00+01:00", "Zurich"),  # before the trip
        ("2027-03-03T07:00:00+01:00", "Zurich"),  # departure morning
        ("2027-03-04T07:00:00+01:00", "Tokyo"),  # the original bug: no travel event today
        ("2027-03-07T07:00:00+01:00", "Tokyo"),
        ("2027-03-10T07:00:00+01:00", "Tokyo"),  # return morning
        ("2027-03-11T07:00:00+01:00", "Zurich"),
    ],
)
def test_current_place_through_a_trip(now, expected):
    assert current_place(parse_legs(TRIP), HOME, at(now), geocode)["name"] == expected


def test_departure_day_reports_both_places_without_the_connection():
    places = places_today(parse_legs(TRIP), HOME, at("2027-03-03T07:00:00+01:00"), geocode)
    assert [(p["name"], note) for p, note in places] == [
        ("Zurich", "until departure at 07:40"),
        ("Tokyo", "from 21:15 local time"),
    ]


def test_day_in_the_middle_of_a_trip_is_one_place():
    places = places_today(parse_legs(TRIP), HOME, at("2027-03-06T07:00:00+01:00"), geocode)
    assert [(p["name"], note) for p, note in places] == [("Tokyo", None)]


def test_day_trip_lists_destination_once():
    legs = parse_legs([
        event("Train to Geneva", "2027-03-03T08:00:00+01:00", "2027-03-03T10:45:00+01:00"),
        event("Train to Zuerich", "2027-03-03T18:00:00+01:00", "2027-03-03T20:45:00+01:00"),
    ])
    places = places_today(legs, HOME, at("2027-03-03T07:00:00+01:00"), geocode)
    assert [p["name"] for p, _ in places] == ["Zurich", "Geneva"]


def test_one_way_trip_expires_when_no_return_is_known():
    legs = parse_legs(TRIP[:3])
    assert current_place(legs, HOME, at("2027-03-05T07:00:00+01:00"), geocode)["name"] == "Tokyo"
    assert current_place(legs, HOME, at("2027-03-08T07:00:00+01:00"), geocode) == HOME


def test_resolve_place_unknown_city_is_home():
    assert resolve_place("Nowhereville", HOME, geocode) == HOME


def test_late_night_arrival_keeps_the_day_in_one_place():
    legs = parse_legs([
        event("Flight ZRH to Lisbon", "2027-03-03T21:40:00+01:00", "2027-03-03T23:50:00+01:00"),
    ])
    places = places_today(legs, HOME, at("2027-03-03T07:00:00+01:00"), geocode)
    assert [(p["name"], note) for p, note in places] == [("Zurich", None)]


def test_spellings_cover_codes_stations_and_umlauts():
    assert spellings("FRA")[0] == "Frankfurt am Main"
    assert "Zurich" in spellings("Zurich Hb")
    assert "Paris" in spellings("Paris CDG")
    assert "Zürich" in spellings("Zuerich")


def test_already_departed_reports_only_the_destination():
    places = places_today(parse_legs(TRIP), HOME, at("2027-03-03T08:00:00+01:00"), geocode)
    assert [(p["name"], note) for p, note in places] == [("Tokyo", "from 21:15 local time")]
