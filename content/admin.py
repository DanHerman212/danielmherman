# content/admin.py
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib import admin
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import Article, Category, ContactMessage, FunnelEvent, Project


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'title', 'order', 'is_active']
    list_editable = ['order', 'is_active']

@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ['title', 'category', 'published_date', 'is_published', 'preview_link']
    list_filter = ['category', 'is_published', 'published_date']
    search_fields = ['title', 'content']
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ['preview_link']

    @admin.display(description='Preview')
    def preview_link(self, obj):
        """Staff-only link to the article preview (works for drafts)."""
        if not obj.pk:
            return '-'
        return format_html(
            '<a class="button" target="_blank" rel="noopener" href="{}">Preview</a>',
            reverse('article_preview', args=[obj.slug]),
        )

@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ['title', 'order', 'is_active', 'preview_link']
    list_editable = ['order', 'is_active']
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ['preview_link']

    @admin.display(description='Preview')
    def preview_link(self, obj):
        """Staff-only link to the project preview (works for inactive)."""
        if not obj.pk:
            return '-'
        return format_html(
            '<a class="button" target="_blank" rel="noopener" href="{}">Preview</a>',
            reverse('project_preview', args=[obj.slug]),
        )

@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ['name', 'email', 'subject', 'created_at', 'is_read']
    list_filter = ['is_read', 'created_at']
    readonly_fields = ['name', 'email', 'subject', 'message', 'created_at']


_FUNNEL_WINDOWS = {
    '7d': ('Last 7 Days', 7),
    '30d': ('Last 30 Days', 30),
    'all': ('All Time', None),
}
ADMIN_DISPLAY_TZ = ZoneInfo('America/New_York')


def _parse_range_bound(raw: str, is_end: bool):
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


def _resolve_funnel_range(params) -> dict:
    """Resolve preset (?window=) or custom (?start=&end=) bounds in New York time."""
    raw_start = params.get('start', '').strip()
    raw_end = params.get('end', '').strip()
    window_key = params.get('window', '30d').strip()

    if raw_start or raw_end:
        start_dt, start_err = _parse_range_bound(raw_start, is_end=False)
        end_dt, end_err = _parse_range_bound(raw_end, is_end=True)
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
        window_key = '30d'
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


def _apply_funnel_range(qs, resolved_range: dict):
    if resolved_range['start_dt'] is not None:
        qs = qs.filter(created_at__gte=resolved_range['start_dt'])
    if resolved_range['end_dt'] is not None:
        qs = qs.filter(created_at__lte=resolved_range['end_dt'])
    return qs


def _build_funnel_summary(resolved_range: dict) -> dict:
    window_key = resolved_range['window']
    qs = _apply_funnel_range(FunnelEvent.objects.all(), resolved_range)

    page_views_qs = qs.filter(event_type=FunnelEvent.EVENT_PAGE_VIEW)
    demo_filter = (
        Q(event_type=FunnelEvent.EVENT_PAGE_VIEW, path__startswith='/demo/')
        | Q(event_type=FunnelEvent.EVENT_OAUTH_START)
    )

    kpis = {
        'unique_visitors': qs.values('ip_hash').distinct().count(),
        'page_views': page_views_qs.count(),
        'video_plays': qs.filter(event_type=FunnelEvent.EVENT_VIDEO_PLAY).count(),
        'resume_actions': qs.filter(
            event_type__in=[
                FunnelEvent.EVENT_RESUME_LENS_TOGGLE,
                FunnelEvent.EVENT_RESUME_PRINT,
            ]
        ).count(),
        'outbound_clicks': qs.filter(event_type=FunnelEvent.EVENT_OUTBOUND_CLICK).count(),
        'demo_visitors': qs.filter(demo_filter).values('ip_hash').distinct().count(),
    }

    login_oauth_qs = qs.filter(
        Q(event_type=FunnelEvent.EVENT_PAGE_VIEW, path='/accounts/login/')
        | Q(event_type=FunnelEvent.EVENT_OAUTH_START)
    )

    stage_specs = [
        ('Homepage (/)', page_views_qs.filter(path='/')),
        ('ECC Architecture (/projects/...)', page_views_qs.filter(path__startswith='/projects/')),
        ('Resume (/resume/)', page_views_qs.filter(path='/resume/')),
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
    direct_views = page_views_qs.filter(referrer_host='').count()

    top_utms = list(
        page_views_qs.exclude(utm_source='')
        .values('utm_source')
        .annotate(views=Count('id'), visitors=Count('ip_hash', distinct=True))
        .order_by('-views', 'utm_source')[:8]
    )

    # Aggregate JSON metadata counters in Python for SQLite/PostgreSQL parity.
    video_counts = Counter()
    domain_counts = Counter()
    outbound_counts = Counter()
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

    device_counts = Counter()
    for meta in page_views_qs.values_list('metadata', flat=True):
        if isinstance(meta, dict) and meta.get('device'):
            device_counts[meta['device']] += 1

    login_device_counts = Counter()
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
        'window_options': [
            {
                'key': key,
                'label': win_label,
                'active': not resolved_range['is_custom'] and key == window_key,
            }
            for key, (win_label, _) in _FUNNEL_WINDOWS.items()
        ],
        'kpis': kpis,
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


@admin.register(FunnelEvent)
class FunnelEventAdmin(admin.ModelAdmin):
    change_list_template = 'admin/content/funnelevent/change_list.html'
    list_display = [
        'created_at_ny',
        'event_type',
        'path',
        'referrer_host',
        'utm_source',
        'metadata_summary',
        'ip_hash',
        'is_authenticated',
    ]
    list_filter = [
        'event_type',
        'is_authenticated',
        'referrer_host',
        'utm_source',
        'created_at',
    ]
    search_fields = [
        'path',
        'referrer_host',
        'referrer_url',
        'utm_source',
        'utm_campaign',
        'ip_hash',
    ]
    date_hierarchy = 'created_at'
    readonly_fields = [
        'event_type',
        'path',
        'referrer_host',
        'referrer_url',
        'utm_source',
        'utm_medium',
        'utm_campaign',
        'ip_hash',
        'is_authenticated',
        'metadata',
        'created_at',
    ]

    @admin.display(description='Time (NY)', ordering='created_at')
    def created_at_ny(self, obj):
        return obj.created_at.astimezone(ADMIN_DISPLAY_TZ).strftime('%Y-%m-%d %I:%M %p %Z')

    @admin.display(description='Detail')
    def metadata_summary(self, obj):
        if not obj.metadata:
            return '-'
        return ', '.join(f'{k}={v}' for k, v in obj.metadata.items())

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        resolved = getattr(request, '_funnel_range', None)
        if resolved is not None:
            qs = _apply_funnel_range(qs, resolved)
        return qs

    def changelist_view(self, request, extra_context=None):
        orig_get = request.GET
        resolved = _resolve_funnel_range(orig_get)
        request._funnel_range = resolved
        extra = dict(extra_context or {})
        extra['telemetry_summary'] = _build_funnel_summary(resolved)

        custom_keys = ('window', 'start', 'end')
        if any(k in orig_get for k in custom_keys):
            cleaned_get = orig_get.copy()
            for k in custom_keys:
                cleaned_get.pop(k, None)
            request.GET = cleaned_get
            try:
                return super().changelist_view(request, extra_context=extra)
            finally:
                request.GET = orig_get

        return super().changelist_view(request, extra_context=extra)
