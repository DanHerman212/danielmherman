# content/views.py
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import DetailView, ListView, TemplateView

from .architecture_layers import (
    ARCHITECTURE_LAYERS,
    build_hub_payload,
    get_adjacent_layers,
    get_layer_by_slug,
)
from .forms import ContactForm
from .models import Article, Category, FunnelEvent, Project
from .sectioning import decorate_sections
from .telemetry import (
    client_ip,
    hash_client_ip,
    is_bot_request,
    is_ip_excluded,
    is_staff_excluded,
    normalize_path,
    passes_browser_header_check,
    record_funnel_event,
    sanitize_client_metadata,
)

# The blog taxonomy shown as filter chips on the Articles hub. These are the
# article categories; resume/projects/contact are separate site sections.
ARTICLE_CATEGORY_NAMES = ["tech", "music", "enlightenment"]

# Public contact-form throttle (S6-02): max valid submissions per client IP
# per hour. Behind the Cloud Run load balancer REMOTE_ADDR is the LB, so the
# client IP is read from X-Forwarded-For.
CONTACT_MAX_PER_HOUR = 5


def _client_ip(request) -> str:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


def _contact_rate_limited(request) -> bool:
    ip = _client_ip(request)
    key = f'contact-throttle:{ip}'
    count = cache.get(key, 0)
    if count >= CONTACT_MAX_PER_HOUR:
        return True
    cache.set(key, count + 1, 3600)
    return False


def _article_categories():
    return Category.objects.filter(
        name__in=ARTICLE_CATEGORY_NAMES, is_active=True).order_by("order")


FLAGSHIP_PROJECT_SLUG = "enterprise-clinical-copilot"


class HomeView(TemplateView):
    """Homepage View — Command Center entry point."""
    template_name = 'content/home.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['categories'] = Category.objects.filter(is_active=True)
        context['featured_articles'] = Article.objects.filter(is_published=True)[:3]

        flagship = Project.objects.filter(
            slug=FLAGSHIP_PROJECT_SLUG, is_active=True
        ).first()
        context['flagship_project'] = flagship
        if flagship and flagship.drilldown:
            context['flagship_sections'] = decorate_sections(flagship.content)
        else:
            context['flagship_sections'] = []

        return context
    
class CategoryView(ListView):
    """List articles for a specific category"""
    model = Article
    template_name = 'content/category.html'
    context_object_name = 'articles'
    paginate_by = 10

    def get_queryset(self):
        self.category = get_object_or_404(
            Category,
            name=self.kwargs['category'],
            is_active=True
        )
        return Article.objects.filter(
            category=self.category,
            is_published=True
        )
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['category'] = self.category
        context['article_categories'] = _article_categories()
        context['active'] = self.category.name
        return context


class ArticleListView(ListView):
    """All published articles — the consolidated Articles nav item.

    Filter chips on the page narrow to the existing per-category URLs, so the
    category pages stay the deep-link destination.
    """
    model = Article
    template_name = 'content/articles.html'
    context_object_name = 'articles'
    paginate_by = 10

    def get_queryset(self):
        return Article.objects.filter(
            is_published=True).order_by('-published_date')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['article_categories'] = _article_categories()
        context['active'] = None
        return context


class ArticleDetailView(DetailView):
    """Individual article view"""
    model = Article
    template_name = 'content/article_detail.html'
    context_object_name = 'article'

    def get_queryset(self):
        return Article.objects.filter(is_published=True)


@method_decorator(staff_member_required, name='dispatch')
class ArticlePreviewView(DetailView):
    """Staff-only preview of an article — draft or published.

    Renders the same detail template with no `is_published` filter, so a draft
    preview is exactly the production look-and-feel before it goes live.
    """
    model = Article
    template_name = 'content/article_detail.html'
    context_object_name = 'article'
    
    
_RESUME_DATA_PATH = Path(__file__).resolve().parent / "resume_data.json"
_RESUME_PDF_PATH = Path(__file__).resolve().parent / "static" / "resume" / "Dan_Herman_Resume.pdf"


@lru_cache(maxsize=1)
def _load_resume_data_cached() -> dict:
    return json.loads(_RESUME_DATA_PATH.read_text(encoding="utf-8"))


def _get_resume_data() -> dict:
    """Load resume JSON cleanly; read fresh in DEBUG so local edits reflect on refresh."""
    if settings.DEBUG:
        return json.loads(_RESUME_DATA_PATH.read_text(encoding="utf-8"))
    return _load_resume_data_cached()


class ResumeView(TemplateView):
    """Resume page — single-column engineering resume mirroring the downloadable PDF."""
    template_name = 'content/resume.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['resume'] = _get_resume_data()
        return context


@require_http_methods(["GET", "HEAD"])
def resume_pdf(request):
    """Serve the static resume PDF and record download telemetry."""
    if not _RESUME_PDF_PATH.is_file():
        raise Http404("Resume PDF not found.")

    if (
        request.method == "GET"
        and not is_bot_request(request)
        and not is_staff_excluded(request)
        and not is_ip_excluded(request)
        and passes_browser_header_check(request)
    ):
        record_funnel_event(
            request,
            FunnelEvent.EVENT_RESUME_PRINT,
            path="/resume/pdf/",
            metadata={"source": "direct_get"},
        )

    file_size = os.path.getsize(_RESUME_PDF_PATH)
    if request.method == "HEAD":
        resp = HttpResponse(status=200, content_type="application/pdf")
    else:
        resp = FileResponse(
            open(_RESUME_PDF_PATH, "rb"),
            content_type="application/pdf",
            as_attachment=False,
            filename="Dan_Herman_Resume.pdf",
        )
    resp["Content-Length"] = str(file_size)
    resp["Content-Disposition"] = 'inline; filename="Dan_Herman_Resume.pdf"'
    resp["Cache-Control"] = "private, no-store"
    return resp

class ProjectListView(ListView):
    """Projects page.

    Redirects directly to the flagship project detail page when active in the
    database so visitors bypass placeholder cards. Falls back to the standard
    list view when the flagship slug is absent (e.g., unit test fixtures).
    """
    model = Project
    template_name = 'content/project_list.html'
    context_object_name = 'projects'

    def get(self, request, *args, **kwargs):
        if Project.objects.filter(slug=FLAGSHIP_PROJECT_SLUG, is_active=True).exists():
            return redirect(f'/projects/{FLAGSHIP_PROJECT_SLUG}/')
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return Project.objects.filter(is_active=True)
    
class ProjectDetailView(DetailView):
    """Project detail page.

    Drill-down projects (Project.drilldown) render the section card grid plus
    the first section as a hero, and each section lives on its own URL.
    Others keep the classic single-page linear layout.
    """
    model = Project
    template_name = 'content/project_detail.html'
    context_object_name = 'project'

    def get_queryset(self):
        # Inactive projects are not publicly served (S6-13): deactivating a
        # project in the admin retires its detail page too, not just the list.
        return Project.objects.filter(is_active=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.object
        context['is_drilldown'] = project.drilldown
        if project.drilldown:
            context['sections'] = decorate_sections(project.content)
            if project.slug == FLAGSHIP_PROJECT_SLUG:
                context['initial_layer'] = ARCHITECTURE_LAYERS[0]
                context['arch_hub_payload'] = build_hub_payload()
        return context


class ProjectSectionView(DetailView):
    """A single section or canonical architecture layer of a drill-down project."""
    model = Project
    template_name = 'content/project_section.html'
    context_object_name = 'project'

    def get_queryset(self):
        # Same gate as ProjectDetailView (S6-13): section pages of inactive
        # projects must not stay reachable by slug.
        return Project.objects.filter(is_active=True)

    def get_template_names(self):
        obj = getattr(self, 'object', None)
        if obj and obj.drilldown and obj.slug == FLAGSHIP_PROJECT_SLUG:
            if get_layer_by_slug(self.kwargs.get('section', '')) is not None:
                return ['content/project_layer.html']
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.object
        if not project.drilldown:
            raise Http404('This project does not use section pages.')
        slug = self.kwargs['section']
        if project.slug == FLAGSHIP_PROJECT_SLUG:
            layer = get_layer_by_slug(slug)
            if layer is not None:
                adjacent = get_adjacent_layers(slug)
                context['layer'] = layer
                context['prev_layer'] = adjacent[0] if adjacent else None
                context['next_layer'] = adjacent[1] if adjacent else None
                return context
        sections = decorate_sections(project.content)
        section = next(
            (s for s in sections if s['slug'] == slug), None)
        if section is None:
            raise Http404('No such section.')
        context['section'] = section
        context['sections'] = sections  # sibling nav
        return context


@method_decorator(staff_member_required, name='dispatch')
class ProjectPreviewView(DetailView):
    """Staff-only preview of a project — active or not.

    Renders the same detail template with no `is_active` filter.
    """
    model = Project
    template_name = 'content/project_detail.html'
    context_object_name = 'project'
        
    
class ContactView(TemplateView):
    """Contact page with form."""
    template_name = 'content/contact.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['form'] = ContactForm()
        return context

    def post(self, request):
        # Honeypot (S6-02): a bot filling the hidden field is silently dropped.
        if request.POST.get('website'):
            return redirect('contact')

        form = ContactForm(request.POST)
        if form.is_valid():
            # Per-IP throttle (S6-02): cap submissions, drop silently so the
            # sender gets no signal (behind the Cloud Run LB, X-Forwarded-For
            # carries the client IP).
            if _contact_rate_limited(request):
                return redirect('contact')
            form.save()
            messages.success(request, 'Thank you for your message! I will get back to you soon.')
            return redirect('contact')

        # S6-03: server-side validation — re-render with errors instead of
        # crashing on PostgreSQL length limits.
        messages.error(request, 'Please correct the errors below.')
        return render(request, self.template_name, {'form': form})


class PrivacyPolicyView(TemplateView):
    """Public privacy policy required for OAuth verification and transparency."""
    template_name = 'content/privacy.html'


class TermsOfServiceView(TemplateView):
    """Public terms of service for danielmherman.com and the clinical demo."""
    template_name = 'content/terms.html'


_ROBOTS_TXT = "\n".join([
    "User-agent: *",
    "Disallow: /accounts/",
    "Disallow: /demo/",
    "Disallow: /telemetry/",
    "",
])


@require_http_methods(["GET", "HEAD"])
def robots_txt(request):
    """Instruct compliant crawlers not to queue auth, demo, or beacon routes."""
    resp = HttpResponse(_ROBOTS_TXT, content_type="text/plain; charset=utf-8")
    resp["Cache-Control"] = "public, max-age=3600"
    return resp


SHOWCASE_VIDEO_FILES = frozenset({
    'video_1.mp4',
    'video_2.mp4',
    'video_3.mp4',
    'video_4.mp4',
})
_RANGE_RE = re.compile(r'^bytes=(\d*)-(\d*)$')
_VIDEO_CHUNK_BYTES = 64 * 1024


def _iter_file_range(path: Path, start: int, length: int):
    with open(path, 'rb') as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fh.read(min(_VIDEO_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def showcase_video(request, filename: str):
    """Serve allowlisted showcase MP4 clips locally or redirect to GCS in production."""
    if filename not in SHOWCASE_VIDEO_FILES:
        raise Http404('Video not found.')

    if settings.IS_PRODUCTION and getattr(settings, 'GS_BUCKET_NAME', ''):
        return redirect(
            f'https://storage.googleapis.com/{settings.GS_BUCKET_NAME}/videos/{filename}'
        )

    found = finders.find(f'videos/{filename}')
    video_path = Path(found) if found else Path(settings.STATIC_ROOT) / 'videos' / filename
    if not video_path.is_file():
        raise Http404('Video not found.')

    file_size = os.path.getsize(video_path)
    range_header = request.META.get('HTTP_RANGE', '').strip()

    if range_header:
        match = _RANGE_RE.match(range_header)
        if not match or (not match.group(1) and not match.group(2)):
            resp = HttpResponse(status=416)
            resp['Content-Range'] = f'bytes */{file_size}'
            resp['Accept-Ranges'] = 'bytes'
            return resp

        start_str, end_str = match.group(1), match.group(2)
        if start_str:
            start = int(start_str)
            end = int(end_str) if end_str else file_size - 1
        else:
            suffix = int(end_str)
            start = max(0, file_size - suffix)
            end = file_size - 1

        if start >= file_size or end < start:
            resp = HttpResponse(status=416)
            resp['Content-Range'] = f'bytes */{file_size}'
            resp['Accept-Ranges'] = 'bytes'
            return resp

        end = min(end, file_size - 1)
        length = end - start + 1

        if request.method == 'HEAD':
            resp = HttpResponse(status=206, content_type='video/mp4')
        else:
            resp = StreamingHttpResponse(
                _iter_file_range(video_path, start, length),
                status=206,
                content_type='video/mp4',
            )
        resp['Content-Range'] = f'bytes {start}-{end}/{file_size}'
        resp['Content-Length'] = str(length)
        resp['Accept-Ranges'] = 'bytes'
        resp['Cache-Control'] = 'public, max-age=3600'
        return resp

    if request.method == 'HEAD':
        resp = HttpResponse(status=200, content_type='video/mp4')
    else:
        resp = FileResponse(open(video_path, 'rb'), content_type='video/mp4')
    resp['Content-Length'] = str(file_size)
    resp['Accept-Ranges'] = 'bytes'
    resp['Cache-Control'] = 'public, max-age=3600'
    return resp


TELEMETRY_BEACON_MAX_BYTES = 512
TELEMETRY_BEACON_PER_MINUTE = 60


@require_POST
def telemetry_event(request):
    """First-party engagement beacon for CSP-safe funnel telemetry (Phase 5)."""
    origin = request.META.get('HTTP_ORIGIN', '').strip()
    if origin:
        origin_host = urlparse(origin).netloc.lower()
        try:
            expected_host = request.get_host().lower()
        except Exception:
            expected_host = ''
        if not origin_host or not expected_host or origin_host != expected_host:
            return HttpResponse(status=403)

    if is_bot_request(request) or is_staff_excluded(request) or is_ip_excluded(request):
        return HttpResponse(status=204)

    if len(request.body or b'') > TELEMETRY_BEACON_MAX_BYTES:
        return HttpResponse(status=400)

    ip_hash = hash_client_ip(client_ip(request))
    rate_key = f'telemetry-beacon:{ip_hash}'
    count = cache.get(rate_key, 0)
    if count >= TELEMETRY_BEACON_PER_MINUTE:
        return HttpResponse(status=429)
    cache.set(rate_key, count + 1, 60)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponse(status=400)

    if not isinstance(payload, dict):
        return HttpResponse(status=400)

    event_type = payload.get('event_type')
    if not isinstance(event_type, str):
        return HttpResponse(status=400)

    clean_meta = sanitize_client_metadata(event_type, payload.get('metadata'))
    if clean_meta is None:
        return HttpResponse(status=400)

    raw_path = payload.get('path')
    if raw_path is None:
        clean_path = '/'
    else:
        clean_path = normalize_path(raw_path)
        if clean_path is None:
            return HttpResponse(status=400)

    record_funnel_event(request, event_type, path=clean_path, metadata=clean_meta)
    return HttpResponse(status=204)
