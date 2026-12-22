# content/admin.py
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .funnel_summary import (
    ADMIN_DISPLAY_TZ,
    apply_funnel_range,
    build_funnel_summary,
    resolve_funnel_range,
)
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
            qs = apply_funnel_range(qs, resolved)
        return qs

    def changelist_view(self, request, extra_context=None):
        orig_get = request.GET
        resolved = resolve_funnel_range(orig_get)
        include_bots = orig_get.get('bots', '').strip().lower() == 'include'
        request._funnel_range = resolved
        extra = dict(extra_context or {})
        summary = build_funnel_summary(resolved, include_bots=include_bots)

        toggle_get = orig_get.copy()
        if include_bots:
            toggle_get.pop('bots', None)
        else:
            toggle_get['bots'] = 'include'
        toggle_qs = toggle_get.urlencode()
        summary['bots_toggle_url'] = f'?{toggle_qs}' if toggle_qs else '?'
        custom_keys = ('window', 'start', 'end', 'bots')
        top_params = orig_get.copy()
        for key in list(top_params.keys()):
            if key not in custom_keys:
                top_params.pop(key, None)

        for sess in summary['recent_sessions']:
            sess_params = top_params.copy()
            sess_params['q'] = sess['ip_hash']
            sess['events_url'] = f'?{sess_params.urlencode()}#changelist'

        for opt in summary['window_options']:
            opt['url'] = (
                f"?window={opt['key']}&bots=include" if include_bots else f"?window={opt['key']}"
            )
        summary['reset_url'] = '?window=today&bots=include' if include_bots else '?window=today'

        extra['telemetry_summary'] = summary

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
