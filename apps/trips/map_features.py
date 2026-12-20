"""The trip map's GeoJSON (provider-neutral; ``views.trip_map_data`` returns it, ``static core/map.js`` draws it).

Four layers come from here: the days' cities (``cities``), the stays (``stays``) and the transport legs (``legs``);
the Ideas shelf and the open choices add their own pins (``ideas.map_features``, ``options.map_features``).
Names, places and dates only: never a confirmation number, rate or note, and never part of the public view.
"""

from django.urls import reverse

from .models import counts_q


def trip_stops(trip):
    """(stops, others, legs) for the trip map.

    stops: the days' cities in date order, consecutive repeats merged, as dicts
    {city, first, last, days} (Day.city is where you spend the day). legs: transport legs with
    both a from and a to city, in departure order. others: the trip's other cities and
    the legs' cities that aren't a stop, by name."""
    stops = []
    for day in trip.days.filter(city__isnull=False).select_related("city__country").order_by("date"):
        if stops and stops[-1]["city"].pk == day.city_id:
            stops[-1]["last"] = day
            stops[-1]["days"] += 1
        else:
            stops.append({"city": day.city, "first": day, "last": day, "days": 1})
    legs = list(
        trip.transport.filter(counts_q(), origin_city__isnull=False, destination_city__isnull=False).select_related(
            "origin_city__country", "destination_city__country"
        )
    )  # Meta order: date, then time
    shown = {s["city"].pk for s in stops}
    others = {}
    for city in trip.cities.select_related("country"):
        others.setdefault(city.pk, city)
    for leg in legs:
        for city in (leg.origin_city, leg.destination_city):
            others.setdefault(city.pk, city)
    others = sorted((c for pk, c in others.items() if pk not in shown), key=lambda c: c.name)
    return stops, others, legs


def _point(longitude, latitude):
    return {"type": "Point", "coordinates": [float(longitude), float(latitude)]}


def _city_feature(city, **props):
    return {
        "type": "Feature",
        "geometry": _point(city.longitude, city.latitude),
        "properties": {"name": city.name, "url": reverse("locations:city_detail", args=[city.slug]), **props},
    }


def _stop_dates(stop):
    first, last = stop["first"].date, stop["last"].date
    span = f"{first:%b} {first.day}" if first == last else f"{first:%b} {first.day} – {last:%b} {last.day}"
    return f"{span} · {stop['days']} day{'s' if stop['days'] != 1 else ''}, {stop['city'].country.name}"


def city_features(stops, others):
    """Numbered stops in day order, then the trip's other cities."""
    features = [
        _city_feature(s["city"], order=n, subtitle=_stop_dates(s), layer="cities") for n, s in enumerate(stops, 1)
    ]
    features += [_city_feature(c, subtitle=f"{c.country.name} · on this trip", layer="cities") for c in others]
    return features


def stay_features(trip):
    """Stays that count (P4) with a position: name, place and dates only."""
    features = []
    for stay in trip.lodging.filter(counts_q()).select_related("city").order_by("check_in"):
        position = stay.map_position
        if position is None:
            continue
        nights = stay.nights
        dates = f"{stay.check_in:%b} {stay.check_in.day} – {stay.check_out:%b} {stay.check_out.day}"
        features.append(
            {
                "type": "Feature",
                "geometry": _point(position[1], position[0]),
                "properties": {
                    "layer": "stays",
                    "marker": "stay",
                    "name": stay.name,
                    "subtitle": " · ".join(
                        p
                        for p in (
                            f"{dates} ({nights} night{'s' if nights != 1 else ''})",
                            stay.city.name if stay.city_id else "",
                            "" if stay.latitude is not None else "pin on the city centre",
                        )
                        if p
                    ),
                },
            }
        )
    return features


def leg_features(legs):
    """One line per leg between its two cities. Times go through the leg's own local-time helpers (never ``|date`` on
    a converted time)."""
    features = []
    for leg in legs:
        what = " ".join(p for p in (leg.operator, leg.service_number) if p)
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        _point(leg.origin_city.longitude, leg.origin_city.latitude)["coordinates"],
                        _point(leg.destination_city.longitude, leg.destination_city.latitude)["coordinates"],
                    ],
                },
                "properties": {
                    "layer": "legs",
                    "mode": leg.mode,
                    "planned": leg.is_planned,
                    "name": f"{leg.get_mode_display()}: {leg.origin_city.name} → {leg.destination_city.name}",
                    "subtitle": " · ".join(
                        p
                        for p in (
                            what,
                            (
                                f"{leg.date:%a, %b} {leg.date.day} · planned, no times yet"
                                if leg.is_planned and leg.date
                                else "planned, no times yet"
                                if leg.is_planned
                                else f"{leg.departure_local_date} {leg.departure_local_str}"
                            ),
                            leg.notes[:80] if leg.is_planned else "",
                        )
                        if p
                    ),
                },
            }
        )
    return features


def trip_features(trip):
    """Every feature of the trip map, layer by layer."""
    from . import ideas, options

    stops, others, legs = trip_stops(trip)
    return (
        city_features(stops, others)
        + stay_features(trip)
        + leg_features(legs)
        + ideas.map_features(trip)  # the Ideas layer (P6): faint pins, off by default
        + options.map_features(trip)  # the Choices layer (typed-choices T3): faint pins, off by default
    )
