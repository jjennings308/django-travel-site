"""
Helper functions for user preferences and conversions
"""

from decimal import ROUND_HALF_UP, Decimal

_CENTS = Decimal("0.01")


def convert_elevation_by_preference(distance_m, user_preference="metric"):
    """
    Show an elevation in the user's unit system (metres stored).

    Returns None for no value, else a dict with value, unit and formatted string:
        >>> convert_elevation_by_preference(100, 'imperial')
        {'value': Decimal('328.08'), 'unit': 'ft', 'formatted': '328.08 ft'}
    """
    if distance_m is None:
        return None

    value = Decimal(str(distance_m))
    if user_preference == "imperial":
        value *= Decimal("3.28084")
        unit = "ft"
    else:
        unit = "m"
    value = value.quantize(_CENTS, rounding=ROUND_HALF_UP)

    return {"value": value, "unit": unit, "formatted": f"{value} {unit}"}
