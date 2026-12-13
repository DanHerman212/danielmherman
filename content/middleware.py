"""Middleware for automatic ad-blocker-proof server-side page view tracking."""

from __future__ import annotations

from .models import FunnelEvent
from .telemetry import record_funnel_event, should_track_page_view


class FunnelTelemetryMiddleware:
    """Record first-party page_view events on successful human HTML GET responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if should_track_page_view(request, response):
            record_funnel_event(request, FunnelEvent.EVENT_PAGE_VIEW)
        return response
