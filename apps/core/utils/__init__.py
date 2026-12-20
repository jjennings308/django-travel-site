"""
Core utility functions, one module per job. Import from the module you need:

    from apps.core.utils.currency import convert_currency
    from apps.core.utils.breadcrumbs import build_breadcrumbs, BreadcrumbPatterns
    from apps.core.utils.helpers import convert_elevation_by_preference

``generate_unique_slug`` and ``calculate_age`` are also available straight from ``apps.core.utils``.
"""

from .age import calculate_age
from .slug import generate_unique_slug

__all__ = ["generate_unique_slug", "calculate_age"]
