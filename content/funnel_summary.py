"""Aggregation helpers for the Django Admin Funnel Summary dashboard."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.apps import apps
from django.conf import settings
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone

from .models import FunnelEvent

_FUNNEL_WINDOWS = {
    'today': ('Today', 0),
    '7d': ('Last 7 Days', 7),
    '30d': ('Last 30 Days', 30),
    'all': ('All Time', None),
}
ADMIN_DISPLAY_TZ = ZoneInfo('America/New_York')


def parse_range_bound(raw: str, is_end: bool):
    """Parse ISO date or datetime-local string as a New York timezone-aware datetime."""
    cleaned = raw.strip()
    if not cleaned:
        return None, None
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        bound_name = 'End' if is_end else 'Start'
        return None, f'{bound_name} timestamp could not be parsed. Use the date/time picker.'

    if len(cleaned) == 10 and is_end:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    elif len(cleaned) == 16 and is_end:
        dt = dt.replace(second=59, microsecond=999999)

    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, ADMIN_DISPLAY_TZ)
    else:
        dt = dt.astimezone(ADMIN_DISPLAY_TZ)
    return dt, None


def resolve_funnel_range(params) -> dict:
    """Resolve preset (?window=) or custom (?start=&end=) bounds in New York time."""
    raw_start = params.get('start', '').strip()
    raw_end = params.get('end', '').strip()
    window_key = params.get('window', 'today').strip()

    if raw_start or raw_end:
        start_dt, start_err = parse_range_bound(raw_start, is_end=False)
        end_dt, end_err = parse_range_bound(raw_end, is_end=True)
        range_error = start_err or end_err or ''
        if not range_error and start_dt and end_dt and start_dt > end_dt:
            range_error = 'Start time must be before or equal to End time.'

        if not range_error:
            if start_dt and end_dt:
                label = (
                    f"{start_dt.astimezone(ADMIN_DISPLAY_TZ).strftime('%Y-%m-%d %H:%M %Z')} to "
                    f"{end_dt.astimezone(ADMIN_DISPLAY_TZ).strftime('%Y-%m-%d %H:%M %Z')}"
                )
            elif start_dt:
                label = f"From {start_dt.astimezone(ADMIN_DISPLAY_TZ).strftime('%Y-%m-%d %H:%M %Z')}"
            else:
                label = f"Up to {end_dt.astimezone(ADMIN_DISPLAY_TZ).strftime('%Y-%m-%d %H:%M %Z')}"
            return {
                'window': 'custom',
                'label': label,
                'start_dt': start_dt,
                'end_dt': end_dt,
                'start_input': raw_start,
                'end_input': raw_end,
                'is_custom': True,
                'range_error': '',
            }
    else:
        range_error = ''

    if window_key not in _FUNNEL_WINDOWS:
        window_key = 'today'
    if window_key == 'today':
        now_ny = timezone.now().astimezone(ADMIN_DISPLAY_TZ)
        start_dt = datetime.combine(now_ny.date(), time.min, tzinfo=ADMIN_DISPLAY_TZ)
        end_dt = now_ny.replace(second=59, microsecond=999999)
        label = (
            f"{start_dt.strftime('%Y-%m-%d %H:%M %Z')} to "
            f"{now_ny.strftime('%Y-%m-%d %H:%M %Z')}"
        )
        return {
            'window': 'today',
            'label': label,
            'start_dt': start_dt,
            'end_dt': end_dt,
            'start_input': raw_start if range_error else start_dt.strftime('%Y-%m-%dT%H:%M'),
            'end_input': raw_end if range_error else now_ny.strftime('%Y-%m-%dT%H:%M'),
            'is_custom': False,
            'range_error': range_error,
        }
    label, days = _FUNNEL_WINDOWS[window_key]
    start_dt = timezone.now() - timedelta(days=days) if days is not None else None
    return {
        'window': window_key,
        'label': label,
        'start_dt': start_dt,
        'end_dt': None,
        'start_input': raw_start if range_error else '',
        'end_input': raw_end if range_error else '',
        'is_custom': False,
        'range_error': range_error,
    }


def apply_funnel_range(qs, resolved_range: dict, field_name: str = 'created_at'):
    """Filter a queryset to the resolved [start_dt, end_dt] bounds on `field_name`."""
    if resolved_range['start_dt'] is not None:
        qs = qs.filter(**{f'{field_name}__gte': resolved_range['start_dt']})
    if resolved_range['end_dt'] is not None:
        qs = qs.filter(**{f'{field_name}__lte': resolved_range['end_dt']})
    return qs


def _pct(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100, 1)


def _bar_pct(numerator: int, denominator: int) -> int:
    if numerator <= 0 or denominator <= 0:
        return 0
    return max(3, min(100, round((numerator / denominator) * 100)))


def _is_engaged_q() -> Q:
    return ~Q(event_type=FunnelEvent.EVENT_PAGE_VIEW, path='/')


def _normalize_referrer_source(host: str) -> tuple[str, str]:
    clean = host.strip().lower()
    if clean in ('linkedin.com', 'lnkd.in'):
        return 'LinkedIn', 'linkedin.com'
    if clean == 'github.com':
        return 'GitHub', 'github.com'
    if clean == 'google.com':
        return 'Google', 'google.com'
    if clean == 'bing.com':
        return 'Bing', 'bing.com'
    if clean == 'duckduckgo.com':
        return 'DuckDuckGo', 'duckduckgo.com'
    if clean.endswith('.isolation.zscaler.com'):
        return 'Corporate (Zscaler)', clean
    return clean, clean


def _format_counter(counter: Counter) -> str:
    if not counter:
        return 'none'
    return ', '.join(f'{key} ({count})' for key, count in counter.most_common())


def _build_daily_trend(qs, resolved_range: dict) -> dict:
    """Build daily unique/engaged visitor series and pre-computed inline SVG geometry."""
    end_dt = resolved_range['end_dt'] or timezone.now()
    end_date = end_dt.astimezone(ADMIN_DISPLAY_TZ).date()
    min_start = end_date - timedelta(days=29)
    truncated = False

    if resolved_range['start_dt'] is not None:
        raw_start = resolved_range['start_dt'].astimezone(ADMIN_DISPLAY_TZ).date()
        if raw_start < min_start:
            start_date = min_start
            truncated = True
        else:
            start_date = raw_start
    else:
        earliest = qs.order_by('created_at').values_list('created_at', flat=True).first()
        if earliest is not None:
            earliest_date = earliest.astimezone(ADMIN_DISPLAY_TZ).date()
            if earliest_date < min_start:
                start_date = min_start
                truncated = True
            else:
                start_date = min(earliest_date, end_date)
        else:
            start_date = min_start

    if start_date > end_date:
        start_date = end_date

    span_start_dt = datetime.combine(start_date, time.min, tzinfo=ADMIN_DISPLAY_TZ)
    span_end_dt = datetime.combine(end_date, time.max, tzinfo=ADMIN_DISPLAY_TZ)

    buckets: dict = {}
    cursor = start_date
    while cursor <= end_date:
        buckets[cursor] = {'all': set(), 'engaged': set()}
        cursor += timedelta(days=1)

    rows = qs.filter(
        created_at__gte=span_start_dt,
        created_at__lte=span_end_dt,
    ).values_list('created_at', 'ip_hash', 'event_type', 'path')

    for created_at, ip_hash, event_type, path in rows:
        day = created_at.astimezone(ADMIN_DISPLAY_TZ).date()
        bucket = buckets.get(day)
        if bucket is None:
            continue
        bucket['all'].add(ip_hash)
        if not (event_type == FunnelEvent.EVENT_PAGE_VIEW and path == '/'):
            bucket['engaged'].add(ip_hash)

    ordered_dates = sorted(buckets)
    max_visitors = max((len(buckets[d]['all']) for d in ordered_dates), default=0)

    chart_x = 12.0
    chart_w = 576.0
    baseline_y = 96.0
    max_bar_h = 86.0
    n_days = max(len(ordered_dates), 1)
    slot_w = chart_w / n_days
    bar_w = round(max(4.0, min(28.0, slot_w * 0.68)), 1)

    days: list[dict] = []
    for idx, day in enumerate(ordered_dates):
        visitors = len(buckets[day]['all'])
        engaged = len(buckets[day]['engaged'])
        x = round(chart_x + idx * slot_w + (slot_w - bar_w) / 2, 1)

        if max_visitors > 0 and visitors > 0:
            total_h = round(max(2.0, (visitors / max_visitors) * max_bar_h), 1)
        else:
            total_h = 0.0
        total_y = round(baseline_y - total_h, 1)

        if max_visitors > 0 and engaged > 0:
            engaged_h = round(max(2.0, (engaged / max_visitors) * max_bar_h), 1)
        else:
            engaged_h = 0.0
        engaged_y = round(baseline_y - engaged_h, 1)

        days.append({
            'iso_date': day.isoformat(),
            'date_label': day.strftime('%b %d'),
            'visitors': visitors,
            'engaged': engaged,
            'x': x,
            'width': bar_w,
            'total_h': total_h,
            'total_y': total_y,
            'engaged_h': engaged_h,
            'engaged_y': engaged_y,
        })

    x_labels: list[dict] = []
    if days:
        x_labels.append({'x': 12, 'anchor': 'start', 'label': days[0]['date_label']})
        if len(days) >= 5:
            mid = days[len(days) // 2]
            x_labels.append({'x': 300, 'anchor': 'middle', 'label': mid['date_label']})
        if len(days) >= 2:
            x_labels.append({'x': 588, 'anchor': 'end', 'label': days[-1]['date_label']})

    span_label = (
        'Daily trend — last 30 days in window (New York ET)'
        if truncated
        else 'Daily trend (New York ET)'
    )
    return {
        'days': days,
        'x_labels': x_labels,
        'max_visitors': max_visitors,
        'has_data': max_visitors > 0,
        'span_label': span_label,
    }


def _build_traffic_sources(page_views_qs, unique_page_visitors: int) -> tuple[list[dict], int]:
    """Normalize external referrers and compute landing-visitor Direct count."""
    grouped: dict[str, dict] = {}
    all_referred_ips: set[str] = set()

    ext_rows = page_views_qs.exclude(referrer_host='').values_list('referrer_host', 'ip_hash')
    for raw_host, ip_hash in ext_rows:
        label, preferred_hint = _normalize_referrer_source(raw_host)
        entry = grouped.get(label)
        if entry is None:
            entry = {
                'label': label,
                'preferred_hint': preferred_hint,
                'hosts': Counter(),
                'visitors': set(),
                'views': 0,
            }
            grouped[label] = entry
        entry['hosts'][raw_host] += 1
        entry['visitors'].add(ip_hash)
        entry['views'] += 1
        all_referred_ips.add(ip_hash)

    sources: list[dict] = []
    for entry in grouped.values():
        visitor_count = len(entry['visitors'])
        top_host = entry['hosts'].most_common(1)[0][0]
        hint = entry['preferred_hint'] if entry['preferred_hint'] in entry['hosts'] else top_host
        sources.append({
            'label': entry['label'],
            'host_hint': hint,
            'visitors': visitor_count,
            'views': entry['views'],
            'pct': _pct(visitor_count, unique_page_visitors),
            'is_direct': False,
        })

    sources.sort(key=lambda row: (-row['visitors'], -row['views'], row['label']))
    top_sources = sources[:8]

    direct_views = page_views_qs.filter(referrer_host='').count()
    direct_visitors = max(unique_page_visitors - len(all_referred_ips), 0)
    top_sources.append({
        'label': 'Direct / Dark Social',
        'host_hint': '',
        'visitors': direct_visitors,
        'views': direct_views,
        'pct': _pct(direct_visitors, unique_page_visitors),
        'is_direct': True,
    })
    return top_sources, direct_views


def _load_demo_db_metrics(resolved_range: dict) -> dict:
    """Load non-staff OAuth account, quota, and conversation metrics via apps.get_model."""
    metrics = {
        'accounts_created': 0,
        'google_accounts': 0,
        'github_accounts': 0,
        'active_users': 0,
        'conversations_started': 0,
        'total_turns': 0,
    }
    try:
        SocialAccount = apps.get_model('demo', 'SocialAccount')
        DemoQuota = apps.get_model('demo', 'DemoQuota')
        Conversation = apps.get_model('demo', 'Conversation')
    except LookupError:
        return metrics

    social_qs = apply_funnel_range(
        SocialAccount.objects.filter(user__is_staff=False),
        resolved_range,
        field_name='created_at',
    )
    metrics['accounts_created'] = social_qs.values('user_id').distinct().count()
    metrics['google_accounts'] = (
        social_qs.filter(provider='google').values('user_id').distinct().count()
    )
    metrics['github_accounts'] = (
        social_qs.filter(provider='github').values('user_id').distinct().count()
    )

    conv_qs = apply_funnel_range(
        Conversation.objects.filter(user__is_staff=False),
        resolved_range,
        field_name='created_at',
    )
    metrics['conversations_started'] = conv_qs.count()
    metrics['total_turns'] = conv_qs.aggregate(total=Sum('turn_count'))['total'] or 0
    conv_user_ids = set(conv_qs.values_list('user_id', flat=True))

    quota_qs = apply_funnel_range(
        DemoQuota.objects.filter(user__is_staff=False, used__gt=0),
        resolved_range,
        field_name='updated_at',
    )
    quota_user_ids = set(quota_qs.values_list('user_id', flat=True))
    metrics['active_users'] = len(conv_user_ids | quota_user_ids)
    return metrics


def _build_demo_funnel(qs, page_views_qs, resolved_range: dict) -> dict:
    """Combine FunnelEvent demo stages with live demo account & conversation usage."""
    login_qs = page_views_qs.filter(path='/accounts/login/')
    login_page_visitors = login_qs.values('ip_hash').distinct().count()
    login_page_views = login_qs.count()

    oauth_qs = qs.filter(event_type=FunnelEvent.EVENT_OAUTH_START)
    oauth_start_visitors = oauth_qs.values('ip_hash').distinct().count()
    oauth_start_clicks = oauth_qs.count()

    console_qs = page_views_qs.filter(path='/demo/a2ui/')
    console_visitors = console_qs.values('ip_hash').distinct().count()
    console_views = console_qs.count()

    guide_qs = page_views_qs.filter(path__in=['/demo/guide/', '/demo/patients/'])
    guide_patients_visitors = guide_qs.values('ip_hash').distinct().count()
    guide_patients_views = guide_qs.count()

    db_metrics = _load_demo_db_metrics(resolved_range)
    base = max(login_page_visitors, db_metrics['accounts_created'], 1)

    step_specs = [
        (
            'Hit Login Page (/accounts/login/)',
            login_page_visitors,
            'visitors',
            f'{login_page_views} views',
        ),
        (
            'Clicked OAuth Sign-In',
            oauth_start_visitors,
            'visitors',
            f'{oauth_start_clicks} clicks',
        ),
        (
            'Account Created (OAuth)',
            db_metrics['accounts_created'],
            'users',
            f"{db_metrics['google_accounts']} Google · {db_metrics['github_accounts']} GitHub",
        ),
        (
            'Live Demo Console (/demo/a2ui/)',
            console_visitors,
            'visitors',
            f'{console_views} views · Guide & Patients: {guide_patients_visitors} ({guide_patients_views} views)',
        ),
        (
            'Ran ≥1 Conversation',
            db_metrics['active_users'],
            'users',
            f"{db_metrics['conversations_started']} chats · {db_metrics['total_turns']} turns",
        ),
    ]

    steps = [
        {
            'label': label,
            'count': count,
            'unit': unit,
            'pct': _pct(count, base),
            'bar_pct': _bar_pct(count, base),
            'detail': detail,
        }
        for label, count, unit, detail in step_specs
    ]

    return {
        'steps': steps,
        'login_page_visitors': login_page_visitors,
        'oauth_start_visitors': oauth_start_visitors,
        'console_visitors': console_visitors,
        'console_views': console_views,
        **db_metrics,
    }


def _short_step_label(event_type: str, path: str, meta: dict) -> str:
    if event_type == FunnelEvent.EVENT_PAGE_VIEW:
        if path == '/projects/enterprise-clinical-copilot/':
            return '/projects/ecc/'
        return path
    if event_type == FunnelEvent.EVENT_VIDEO_PLAY:
        return str(meta.get('video') or 'video')
    if event_type == FunnelEvent.EVENT_OUTBOUND_CLICK:
        return f"click:{meta.get('target') or 'link'}"
    if event_type == FunnelEvent.EVENT_RESUME_PRINT:
        return 'resume_pdf'
    if event_type == FunnelEvent.EVENT_RESUME_LENS_TOGGLE:
        return f"lens:{meta.get('domain') or 'tab'}"
    if event_type == FunnelEvent.EVENT_OAUTH_START:
        return f"oauth:{meta.get('provider') or 'start'}"
    return event_type


def _build_recent_sessions(qs, limit: int = 20) -> list[dict]:
    """Summarize recent non-bounce visitor journeys for quick human-session inspection."""
    engaged_hashes = list(
        qs.filter(_is_engaged_q())
        .values('ip_hash')
        .annotate(last_at=Max('created_at'))
        .order_by('-last_at')
        .values_list('ip_hash', flat=True)[:limit]
    )
    if not engaged_hashes:
        return []

    grouped: dict[str, list[dict]] = defaultdict(list)
    rows = (
        qs.filter(ip_hash__in=engaged_hashes)
        .order_by('created_at', 'id')
        .values(
            'created_at',
            'ip_hash',
            'event_type',
            'path',
            'referrer_host',
            'utm_source',
            'metadata',
            'is_authenticated',
        )
    )
    for row in rows:
        grouped[row['ip_hash']].append(row)

    sessions: list[dict] = []
    for ip_hash in engaged_hashes:
        events = grouped.get(ip_hash)
        if not events:
            continue

        source = ''
        device = ''
        is_auth = False
        steps: list[str] = []

        for ev in events:
            meta = ev['metadata'] if isinstance(ev['metadata'], dict) else {}
            if not source:
                if ev['referrer_host']:
                    source, _ = _normalize_referrer_source(ev['referrer_host'])
                elif ev['utm_source']:
                    source = f"utm:{ev['utm_source']}"
            if not device and meta.get('device'):
                device = str(meta['device']).capitalize()
            if ev['is_authenticated']:
                is_auth = True

            step = _short_step_label(ev['event_type'], ev['path'], meta)
            if not steps or steps[-1] != step:
                steps.append(step)

        last_at = events[-1]['created_at'].astimezone(ADMIN_DISPLAY_TZ)
        sessions.append({
            'ip_hash': ip_hash,
            'last_active_ny': last_at.strftime('%Y-%m-%d %I:%M %p %Z'),
            'source': source or 'Direct',
            'device': device or '-',
            'is_authenticated': is_auth,
            'event_count': len(events),
            'journey_steps': steps[:10],
            'more_count': max(0, len(steps) - 10),
        })
    return sessions


def _detect_burst_bot_hashes(
    qs,
    min_distinct_paths: int = 5,
    window_seconds: int = 60,
) -> set[str]:
    """Flag unauthenticated IPs hitting >=5 distinct paths in 60s without JS beacons."""
    candidate_hashes = set(
        qs.filter(is_authenticated=False)
        .values('ip_hash')
        .annotate(path_count=Count('path', distinct=True))
        .filter(path_count__gte=min_distinct_paths)
        .values_list('ip_hash', flat=True)
    )
    if not candidate_hashes:
        return set()

    human_hashes: set[str] = set()
    beacon_rows = qs.filter(
        ip_hash__in=candidate_hashes,
        event_type__in=[
            FunnelEvent.EVENT_VIDEO_PLAY,
            FunnelEvent.EVENT_OUTBOUND_CLICK,
            FunnelEvent.EVENT_RESUME_PRINT,
        ],
    ).values_list('ip_hash', 'event_type', 'metadata')
    for ip_hash, event_type, meta in beacon_rows:
        if event_type in (FunnelEvent.EVENT_VIDEO_PLAY, FunnelEvent.EVENT_OUTBOUND_CLICK):
            human_hashes.add(ip_hash)
        elif (
            event_type == FunnelEvent.EVENT_RESUME_PRINT
            and isinstance(meta, dict)
            and meta.get('source') == 'button_click'
        ):
            human_hashes.add(ip_hash)

    check_hashes = candidate_hashes - human_hashes
    if not check_hashes:
        return set()

    bot_hashes: set[str] = set()
    rows = (
        qs.filter(ip_hash__in=check_hashes)
        .order_by('ip_hash', 'created_at', 'id')
        .values_list('ip_hash', 'created_at', 'path')
    )
    window_delta = timedelta(seconds=window_seconds)
    current_ip = None
    window_events: deque[tuple[datetime, str]] = deque()
    path_counts: Counter[str] = Counter()

    for ip_hash, created_at, path in rows:
        if ip_hash != current_ip:
            current_ip = ip_hash
            window_events.clear()
            path_counts.clear()
        if ip_hash in bot_hashes:
            continue
        window_events.append((created_at, path))
        path_counts[path] += 1
        while window_events and (created_at - window_events[0][0]) > window_delta:
            _, old_path = window_events.popleft()
            path_counts[old_path] -= 1
            if path_counts[old_path] <= 0:
                del path_counts[old_path]
        if len(path_counts) >= min_distinct_paths:
            bot_hashes.add(ip_hash)

    return bot_hashes


def build_funnel_summary(resolved_range: dict, *, include_bots: bool = False) -> dict:
    """Assemble all KPIs, trend SVG, portfolio/demo funnels, sources, and recent sessions."""
    window_key = resolved_range['window']
    base_qs = apply_funnel_range(FunnelEvent.objects.all(), resolved_range)
    excluded_hashes = getattr(settings, 'TELEMETRY_EXCLUDED_IP_HASHES', frozenset())
    if excluded_hashes:
        base_qs = base_qs.exclude(ip_hash__in=excluded_hashes)

    suspected_bot_hashes = _detect_burst_bot_hashes(base_qs)
    suspected_bot_events = (
        base_qs.filter(ip_hash__in=suspected_bot_hashes).count()
        if suspected_bot_hashes
        else 0
    )
    qs = (
        base_qs
        if include_bots or not suspected_bot_hashes
        else base_qs.exclude(ip_hash__in=suspected_bot_hashes)
    )

    page_views_qs = qs.filter(event_type=FunnelEvent.EVENT_PAGE_VIEW)
    demo_filter = (
        Q(event_type=FunnelEvent.EVENT_PAGE_VIEW, path__startswith='/demo/')
        | Q(event_type=FunnelEvent.EVENT_OAUTH_START)
    )

    video_counts: Counter = Counter()
    domain_counts: Counter = Counter()
    outbound_counts: Counter = Counter()
    engagement_rows = qs.filter(
        event_type__in=[
            FunnelEvent.EVENT_VIDEO_PLAY,
            FunnelEvent.EVENT_RESUME_LENS_TOGGLE,
            FunnelEvent.EVENT_OUTBOUND_CLICK,
        ]
    ).values_list('event_type', 'metadata')

    for evt_type, meta in engagement_rows:
        if not isinstance(meta, dict):
            continue
        if evt_type == FunnelEvent.EVENT_VIDEO_PLAY and meta.get('video'):
            video_counts[meta['video']] += 1
        elif evt_type == FunnelEvent.EVENT_RESUME_LENS_TOGGLE and meta.get('domain'):
            domain_counts[meta['domain']] += 1
        elif evt_type == FunnelEvent.EVENT_OUTBOUND_CLICK and meta.get('target'):
            outbound_counts[meta['target']] += 1

    unique_visitors = qs.values('ip_hash').distinct().count()
    page_views = page_views_qs.count()
    engaged_visitors = qs.filter(_is_engaged_q()).values('ip_hash').distinct().count()
    video_plays = qs.filter(event_type=FunnelEvent.EVENT_VIDEO_PLAY).count()
    video_visitors = (
        qs.filter(event_type=FunnelEvent.EVENT_VIDEO_PLAY).values('ip_hash').distinct().count()
    )

    home_qs = page_views_qs.filter(path='/')
    homepage_visitors = home_qs.values('ip_hash').distinct().count()
    homepage_views = home_qs.count()

    ecc_qs = page_views_qs.filter(path__startswith='/projects/')
    ecc_visitors = ecc_qs.values('ip_hash').distinct().count()
    ecc_views = ecc_qs.count()

    resume_qs = page_views_qs.filter(path='/resume/')
    resume_visitors = resume_qs.values('ip_hash').distinct().count()
    resume_print_rows = list(
        qs.filter(event_type=FunnelEvent.EVENT_RESUME_PRINT).values_list('ip_hash', 'metadata')
    )
    button_click_ips: set[str] = set()
    resume_button_clicks = 0
    for ip_hash, meta in resume_print_rows:
        if isinstance(meta, dict) and meta.get('source') == 'button_click':
            resume_button_clicks += 1
            button_click_ips.add(ip_hash)
    resume_direct_fetches = sum(
        1
        for ip_hash, meta in resume_print_rows
        if not (isinstance(meta, dict) and meta.get('source') == 'button_click')
        and ip_hash not in button_click_ips
    )
    resume_pdf_downloads = resume_button_clicks + resume_direct_fetches
    resume_actions = qs.filter(
        event_type__in=[
            FunnelEvent.EVENT_RESUME_LENS_TOGGLE,
            FunnelEvent.EVENT_RESUME_PRINT,
        ]
    ).count()

    outbound_clicks = qs.filter(event_type=FunnelEvent.EVENT_OUTBOUND_CLICK).count()
    outbound_visitors = (
        qs.filter(event_type=FunnelEvent.EVENT_OUTBOUND_CLICK).values('ip_hash').distinct().count()
    )

    demo_funnel = _build_demo_funnel(qs, page_views_qs, resolved_range)

    kpis = {
        'unique_visitors': unique_visitors,
        'page_views': page_views,
        'engaged_visitors': engaged_visitors,
        'engaged_rate_pct': _pct(engaged_visitors, unique_visitors),
        'video_plays': video_plays,
        'video_visitors': video_visitors,
        'ecc_visitors': ecc_visitors,
        'ecc_rate_pct': _pct(ecc_visitors, unique_visitors),
        'resume_visitors': resume_visitors,
        'resume_pdf_downloads': resume_pdf_downloads,
        'resume_button_clicks': resume_button_clicks,
        'resume_direct_fetches': resume_direct_fetches,
        'resume_actions': resume_actions,
        'outbound_clicks': outbound_clicks,
        'outbound_visitors': outbound_visitors,
        'github_clicks': outbound_counts.get('github', 0),
        'email_clicks': outbound_counts.get('email', 0),
        'demo_visitors': qs.filter(demo_filter).values('ip_hash').distinct().count(),
        'demo_accounts_created': demo_funnel['accounts_created'],
        'demo_active_users': demo_funnel['active_users'],
    }

    resume_detail = (
        f'{resume_button_clicks} button clicks · {resume_direct_fetches} direct PDF fetches'
        if (resume_button_clicks or resume_direct_fetches)
        else '0 PDF downloads'
    )
    portfolio_base = max(unique_visitors, homepage_visitors, 1)
    portfolio_specs = [
        ('Homepage (/)', homepage_visitors, f'{homepage_views} views'),
        ('Played ≥1 Video', video_visitors, _format_counter(video_counts)),
        ('ECC Architecture (/projects/...)', ecc_visitors, f'{ecc_views} views'),
        ('Resume (/resume/)', resume_visitors, resume_detail),
        ('Outbound Clicks', outbound_visitors, _format_counter(outbound_counts)),
    ]
    portfolio_funnel = [
        {
            'label': label,
            'visitors': visitors,
            'pct': _pct(visitors, portfolio_base),
            'bar_pct': _bar_pct(visitors, portfolio_base),
            'detail': detail,
        }
        for label, visitors, detail in portfolio_specs
    ]

    login_oauth_qs = qs.filter(
        Q(event_type=FunnelEvent.EVENT_PAGE_VIEW, path='/accounts/login/')
        | Q(event_type=FunnelEvent.EVENT_OAUTH_START)
    )
    stage_specs = [
        ('Homepage (/)', home_qs),
        ('ECC Architecture (/projects/...)', ecc_qs),
        ('Resume (/resume/)', resume_qs),
        ('Login / OAuth Start', login_oauth_qs),
        ('Live Demo Console (/demo/a2ui/)', page_views_qs.filter(path='/demo/a2ui/')),
        ('Demo Guide & Patients', page_views_qs.filter(path__in=['/demo/guide/', '/demo/patients/'])),
    ]
    funnel_stages = [
        {
            'label': stage_label,
            'unique_visitors': stage_qs.values('ip_hash').distinct().count(),
            'total_events': stage_qs.count(),
        }
        for stage_label, stage_qs in stage_specs
    ]

    top_pages = list(
        page_views_qs.values('path')
        .annotate(views=Count('id'), visitors=Count('ip_hash', distinct=True))
        .order_by('-views', 'path')[:8]
    )

    top_referrers = list(
        page_views_qs.exclude(referrer_host='')
        .values('referrer_host')
        .annotate(views=Count('id'), visitors=Count('ip_hash', distinct=True))
        .order_by('-views', 'referrer_host')[:8]
    )
    unique_page_visitors = page_views_qs.values('ip_hash').distinct().count()
    traffic_sources, direct_views = _build_traffic_sources(page_views_qs, unique_page_visitors)

    top_utms = list(
        page_views_qs.exclude(utm_source='')
        .values('utm_source')
        .annotate(views=Count('id'), visitors=Count('ip_hash', distinct=True))
        .order_by('-views', 'utm_source')[:8]
    )

    device_counts: Counter = Counter()
    for meta in page_views_qs.values_list('metadata', flat=True):
        if isinstance(meta, dict) and meta.get('device'):
            device_counts[meta['device']] += 1

    login_device_counts: Counter = Counter()
    for meta in login_oauth_qs.values_list('metadata', flat=True):
        if isinstance(meta, dict) and meta.get('device'):
            login_device_counts[meta['device']] += 1

    return {
        'window': window_key,
        'window_label': resolved_range['label'],
        'is_custom': resolved_range['is_custom'],
        'start_input': resolved_range['start_input'],
        'end_input': resolved_range['end_input'],
        'range_error': resolved_range['range_error'],
        'include_bots': include_bots,
        'suspected_bot_ips': len(suspected_bot_hashes),
        'suspected_bot_events': suspected_bot_events,
        'window_options': [
            {
                'key': key,
                'label': win_label,
                'active': not resolved_range['is_custom'] and key == window_key,
            }
            for key, (win_label, _) in _FUNNEL_WINDOWS.items()
        ],
        'kpis': kpis,
        'daily_trend': _build_daily_trend(qs, resolved_range),
        'portfolio_funnel': portfolio_funnel,
        'demo_funnel': demo_funnel,
        'traffic_sources': traffic_sources,
        'recent_sessions': _build_recent_sessions(qs),
        'funnel_stages': funnel_stages,
        'top_pages': top_pages,
        'top_referrers': top_referrers,
        'direct_views': direct_views,
        'top_utms': top_utms,
        'video_breakdown': video_counts.most_common(),
        'domain_breakdown': domain_counts.most_common(),
        'outbound_breakdown': outbound_counts.most_common(),
        'device_breakdown': device_counts.most_common(),
        'login_device_breakdown': login_device_counts.most_common(),
    }
