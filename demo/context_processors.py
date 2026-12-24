"""Template context processors for the demo app."""

from __future__ import annotations

from .models import DemoConfig


def demo_availability(request):
    """Expose runtime demo availability to templates without coupling content/ to demo/."""
    return {'demo_enabled': DemoConfig.is_demo_enabled()}
