"""The one location template filter: a country's flag-icons CSS class."""

from django import template

register = template.Library()


@register.filter
def country_flag_icon(country):
    """
    Returns CSS class for flag-icons library (https://flagicons.lipis.dev/)
    Works with all browsers/systems - returns crisp SVG flags

    Usage:
    {% load location_tags %}
    <span class="{{ country|country_flag_icon }}"></span>

    Requires flag-icons CSS in base.html:
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/flag-icons@7.2.3/css/flag-icons.min.css" integrity="sha384-aQuvIWWIbpu/mSqULLDiUveyYiPoJzPKAWjUmGJ+Elm+N/LJhzfZqsutsfw870JS" crossorigin="anonymous">
    """
    if hasattr(country, "iso_code") and country.iso_code:
        iso_code = country.iso_code.lower()
        return f"fi fi-{iso_code}"
    return ""
