"""
Template tags for unit and currency conversion.

Usage in templates:
{% load conversion_tags %}

{{ elevation_m|elevation:user_units }}
{{ price|convert_curr:'USD:EUR' }}
"""

from django import template

from apps.core.utils.currency import convert_currency, format_currency
from apps.core.utils.helpers import convert_elevation_by_preference

register = template.Library()


@register.filter
def elevation(m, unit_system="metric"):
    """
    Show an elevation (metres stored) in the user's unit system.

    Usage:
        {{ 100|elevation:'imperial' }}  # Returns "328.08 ft"
    """
    if m is None:
        return ""

    result = convert_elevation_by_preference(m, unit_system)
    return result["formatted"] if result else ""


@register.filter
def convert_curr(amount, conversion):
    """
    Convert currency from one to another.

    Usage:
        {{ price|convert_curr:'USD:EUR' }}
    """
    if amount is None or not conversion:
        return ""

    try:
        from_curr, to_curr = conversion.split(":")
        result = convert_currency(amount, from_curr.strip(), to_curr.strip())
        return format_currency(result, to_curr.strip()) if result else ""
    except (ValueError, AttributeError):
        return ""
