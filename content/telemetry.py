"""First-party server-side funnel telemetry helpers (Phase 5)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from urllib.parse import urlparse

from django.conf import settings
from django.utils import timezone

from .models import FunnelEvent

logger = logging.getLogger(__name__)

_BOT_UA_RE = re.compile(
    r"(googlehc|kube-probe|bot|crawler|spider|slurp|curl/|wget/|"
    r"python-requests|httpx|go-http-client|headlesschrome|lighthouse|"
    r"uptimerobot|pingdom|bingpreview|facebookexternalhit|linkedinbot|"
    r"twitterbot|slackbot|whatsapp|semrush|ahrefs|mj12bot|yandex|"
    r"baidu|duckduckbot|applebot|gptbot|claudebot|bytespider|dataprovider)",
    re.IGNORECASE,
)

_MOBILE_UA_RE = re.compile(
    r"(android|iphone|ipod|ipad|mobile|blackberry|iemobile|opera mini|webos|windows phone)",
    re.IGNORECASE,
)

_MODERN_FETCH_META_UA_RE = re.compile(r"(Chrome/\d{3}|Firefox/\d{3}|Edg/\d{3})")

_RESUME_PRINT_ALLOWED_KEYS = {
    "domain": frozenset({"complete", "ml_ai_swe", "sales_gtm"}),
    "source": frozenset({"button_click"}),
}


def detect_device_type(request) -> str:
    """Classify a request as 'mobile' or 'desktop' from Client Hints or User-Agent."""
    if request.META.get("HTTP_SEC_CH_UA_MOBILE", "").strip() == "?1":
        return "mobile"
    ua = request.META.get("HTTP_USER_AGENT", "")
    if ua and _MOBILE_UA_RE.search(ua):
        return "mobile"
    return "desktop"

CLIENT_ALLOWED_METADATA = {
    FunnelEvent.EVENT_RESUME_LENS_TOGGLE: (
        "domain",
        frozenset({"complete", "ml_ai_swe", "sales_gtm"}),
        True,
    ),
    FunnelEvent.EVENT_RESUME_PRINT: (
        "domain",
        frozenset({"complete", "ml_ai_swe", "sales_gtm"}),
        False,
    ),
    FunnelEvent.EVENT_VIDEO_PLAY: (
        "video",
        frozenset({"video_1", "video_2", "video_3", "video_4"}),
        True,
    ),
    FunnelEvent.EVENT_OUTBOUND_CLICK: (
        "target",
        frozenset({"linkedin", "github", "email", "hackernews"}),
        True,
    ),
}


def client_ip(request) -> str:
    """Return the visitor IP address, honoring X-Forwarded-For behind Cloud Run."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "").strip()


def hash_client_ip(ip: str, now=None) -> str:
    """Return a 16-char salted HMAC-SHA256 hash; raw IP addresses are never stored."""
    dt = now or timezone.now()
    window = getattr(settings, "TELEMETRY_IP_HASH_WINDOW", "monthly")
    bucket = dt.strftime("%Y-%m-%d") if window == "daily" else dt.strftime("%Y-%m")
    secret = settings.SECRET_KEY.encode("utf-8")
    msg = f"funnel:{bucket}:{ip}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:16]


def is_bot_request(request) -> bool:
    """Exclude Cloud Run health checks, blank user agents, and bots/crawlers."""
    ua = request.META.get("HTTP_USER_AGENT", "").strip()
    if not ua:
        return True
    return bool(_BOT_UA_RE.search(ua))


def has_browser_navigation_headers(request) -> bool:
    """Return True when a GET carries headers expected from a real browser navigation."""
    if not request.META.get("HTTP_ACCEPT_LANGUAGE", "").strip():
        return False
    sec_fetch_mode = request.META.get("HTTP_SEC_FETCH_MODE", "").strip().lower()
    if sec_fetch_mode and sec_fetch_mode != "navigate":
        return False
    sec_fetch_dest = request.META.get("HTTP_SEC_FETCH_DEST", "").strip().lower()
    if sec_fetch_dest and sec_fetch_dest not in ("document", "iframe", "embed", "object"):
        return False
    ua = request.META.get("HTTP_USER_AGENT", "")
    if not sec_fetch_mode and ua and _MODERN_FETCH_META_UA_RE.search(ua):
        return False
    return True


def passes_browser_header_check(request) -> bool:
    """Enforce browser header heuristics only when TELEMETRY_REQUIRE_BROWSER_HEADERS is on."""
    if not getattr(settings, "TELEMETRY_REQUIRE_BROWSER_HEADERS", False):
        return True
    return has_browser_navigation_headers(request)


def is_ip_excluded(request) -> bool:
    """Exclude owner/QA visitor hashes listed in TELEMETRY_EXCLUDED_IP_HASHES."""
    excluded = getattr(settings, "TELEMETRY_EXCLUDED_IP_HASHES", frozenset())
    if not excluded:
        return False
    return hash_client_ip(client_ip(request)) in excluded


def is_staff_excluded(request) -> bool:
    """Exclude authenticated staff browsing when configured."""
    if not getattr(settings, "TELEMETRY_EXCLUDE_STAFF", True):
        return False
    user = getattr(request, "user", None)
    return bool(user and getattr(user, "is_authenticated", False) and getattr(user, "is_staff", False))


def _excluded_path_prefixes() -> tuple[str, ...]:
    admin_prefix = f"/{settings.ADMIN_PATH.strip('/')}/"
    return (
        admin_prefix,
        "/static/",
        "/media/",
        "/ckeditor5/",
        "/videos/",
        "/telemetry/",
        "/demo/a2ui/ask/",
        "/demo/a2ui/patients/",
        "/demo/a2ui/conversations/",
        "/demo/a2ui/onboarding/",
        "/demo/api/",
        "/favicon.ico",
        "/robots.txt",
        "/sitemap.xml",
    )


def should_track_page_view(request, response) -> bool:
    """Determine whether a completed response warrants a server-side page_view row."""
    if request.method != "GET" or response.status_code != 200:
        return False

    content_type = response.get("Content-Type", "").lower()
    if "text/html" not in content_type:
        return False

    path = request.path or "/"
    if any(path.startswith(prefix) for prefix in _excluded_path_prefixes()):
        return False
    if path.endswith("/preview/"):
        return False

    if (
        is_bot_request(request)
        or is_staff_excluded(request)
        or is_ip_excluded(request)
        or not passes_browser_header_check(request)
    ):
        return False

    return True


def extract_referrer(request) -> tuple[str, str]:
    """Return external (host, url), ignoring same-host navigation and non-HTTP schemes."""
    raw_ref = request.META.get("HTTP_REFERER", "").strip()
    if not raw_ref:
        return "", ""

    parsed = urlparse(raw_ref)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "", ""

    ref_host = (parsed.hostname or "").lower().removeprefix("www.")
    if not ref_host:
        return "", ""

    try:
        current_host = request.get_host().split(":")[0].lower().removeprefix("www.")
    except Exception:
        current_host = ""

    if current_host and ref_host == current_host:
        return "", ""

    return ref_host[:255], raw_ref[:500]


def normalize_path(raw_path: str | None) -> str | None:
    """Validate and bound a URL path for telemetry storage."""
    if not raw_path or not isinstance(raw_path, str):
        return None
    cleaned = raw_path.strip().split("?", 1)[0].split("#", 1)[0]
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        return None
    return cleaned[:255]


def sanitize_client_metadata(event_type: str, raw_meta) -> dict | None:
    """Validate client beacon event_type + metadata against the strict allowlist."""
    if event_type == FunnelEvent.EVENT_RESUME_PRINT:
        if raw_meta is None:
            return {}
        if not isinstance(raw_meta, dict):
            return None
        cleaned: dict[str, str] = {}
        for key, val in raw_meta.items():
            allowed = _RESUME_PRINT_ALLOWED_KEYS.get(key)
            if allowed is None:
                return None
            if val is None:
                continue
            if not isinstance(val, str) or val not in allowed:
                return None
            cleaned[key] = val
        return cleaned

    spec = CLIENT_ALLOWED_METADATA.get(event_type)
    if spec is None:
        return None

    key, allowed_values, required = spec
    if raw_meta is None:
        raw_meta = {}
    if not isinstance(raw_meta, dict):
        return None

    val = raw_meta.get(key)
    if val is None:
        return None if required else {}
    if not isinstance(val, str) or val not in allowed_values:
        return None
    return {key: val}


def record_funnel_event(
    request,
    event_type: str,
    path: str | None = None,
    metadata: dict | None = None,
) -> FunnelEvent | None:
    """Fail-safe helper to persist one FunnelEvent row without risking view errors."""
    try:
        ip = client_ip(request)
        ip_hash = hash_client_ip(ip)
        ref_host, ref_url = extract_referrer(request)
        resolved_path = normalize_path(path) if path is not None else normalize_path(request.path)
        if resolved_path is None:
            resolved_path = "/"

        user = getattr(request, "user", None)
        is_auth = bool(user and getattr(user, "is_authenticated", False))

        merged_meta = dict(metadata) if isinstance(metadata, dict) else {}
        merged_meta.setdefault("device", detect_device_type(request))

        return FunnelEvent.objects.create(
            event_type=event_type,
            path=resolved_path,
            referrer_host=ref_host,
            referrer_url=ref_url,
            utm_source=request.GET.get("utm_source", "").strip()[:100],
            utm_medium=request.GET.get("utm_medium", "").strip()[:100],
            utm_campaign=request.GET.get("utm_campaign", "").strip()[:100],
            ip_hash=ip_hash,
            is_authenticated=is_auth,
            metadata=merged_meta,
        )
    except Exception as exc:
        logger.warning("funnel telemetry write failed (%s): %s", event_type, exc)
        return None
