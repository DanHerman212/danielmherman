import json
from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Article, Category, ContactMessage, FunnelEvent, Project
from .sectioning import decorate_sections, split_sections
from .telemetry import hash_client_ip
from .templatetags.content_extras import first_sentence, sanitize

LONGFORM_CONTENT = """
<p>intro</p>
<h2>Project Overview</h2>
<p>overview body</p>
<h2>Architecture</h2>
<p>arch body</p>
<h2>Agent Evaluation</h2>
<p>eval intro</p>
<h3>Evaluation Methodology: LLM-as-a-Judge</h3>
<p>method body</p>
<h3>Scoring Rubric</h3>
<h4>Faithfulness</h4>
<p>faithfulness body</p>
<h4>Groundedness</h4>
<p>groundedness body</p>
<h3>Results</h3>
<p>results body</p>
"""


class SectioningTests(TestCase):
    """Option 1 (2026-08-18): h2 = section cards, h3+ = in-page TOC anchors.

    A long-form section (e.g. Agent Evaluation) must NOT turn its sub-headings
    into sibling cards. They stay inside the section body with id anchors and
    drive a per-section table of contents.
    """

    def test_only_h2_becomes_sections(self):
        titles = [s["title"] for s in split_sections(LONGFORM_CONTENT)]
        self.assertEqual(titles, ["Project Overview", "Architecture",
                                  "Agent Evaluation"])

    def test_subheadings_build_nested_toc(self):
        eval_sec = split_sections(LONGFORM_CONTENT)[2]
        top = [t["title"] for t in eval_sec["toc"]]
        self.assertEqual(top, ["Evaluation Methodology: LLM-as-a-Judge",
                               "Scoring Rubric", "Results"])
        rubric = eval_sec["toc"][1]
        self.assertEqual(
            [c["title"] for c in rubric["children"]],
            ["Faithfulness", "Groundedness"],
        )
        # a plain h3 has no children
        self.assertEqual(eval_sec["toc"][0]["children"], [])

    def test_subheadings_injected_with_stable_ids(self):
        body = split_sections(LONGFORM_CONTENT)[2]["body"]
        self.assertIn('id="evaluation-methodology-llm-as-a-judge"', body)
        self.assertIn('id="faithfulness"', body)
        self.assertIn('id="groundedness"', body)
        self.assertIn('id="results"', body)

    def test_subheading_html_stays_in_body(self):
        body = split_sections(LONGFORM_CONTENT)[2]["body"]
        self.assertIn("<h3", body)
        self.assertIn("<h4", body)

    def test_decorate_adds_icon_and_overview(self):
        dec = decorate_sections(LONGFORM_CONTENT)
        eval_sec = dec[2]
        self.assertEqual(eval_sec["icon"], "fa-cogs")  # 'agent' in title
        self.assertFalse(eval_sec["is_overview"])
        self.assertEqual(len(eval_sec["toc"]), 3)

    def test_existing_heading_id_is_respected(self):
        content = ('<h2>Agent Evaluation</h2>\n'
                   '<h3 id="my-custom-anchor">Method</h3>\n<p>x</p>')
        sec = split_sections(content)[0]
        self.assertEqual(sec["body"].count("id="), 1)
        self.assertEqual(sec["toc"], [{"slug": "my-custom-anchor",
                                       "title": "Method", "children": []}])

    def test_shallow_content_has_no_toc(self):
        content = "<h2>Overview</h2><p>body</p>"
        sec = split_sections(content)[0]
        self.assertEqual(sec["toc"], [])

    def test_preview_slug_is_reserved(self):
        # S6-08: a section titled "Preview" must not shadow the staff preview URL.
        from .sectioning import section_slug
        self.assertEqual(section_slug("Preview"), "preview-section")

    def test_pre_heading_content_becomes_overview_section(self):
        # S6-07: content before the first <h2> used to be silently dropped.
        content = "<p>intro para</p><h2>Architecture</h2><p>arch body</p>"
        secs = split_sections(content)
        self.assertEqual([s["title"] for s in secs], ["Overview", "Architecture"])
        self.assertIn("intro para", secs[0]["body"])

    def test_pre_heading_content_merges_into_existing_overview(self):
        content = "<p>intro para</p><h2>Overview</h2><p>ov body</p>"
        secs = split_sections(content)
        self.assertEqual([s["title"] for s in secs], ["Overview"])
        self.assertIn("intro para", secs[0]["body"])
        self.assertIn("ov body", secs[0]["body"])


class SanitizeFilterTests(TestCase):
    """S6-01: the nh3 render-time sanitizer is the stored-XSS boundary."""

    def test_script_tags_are_stripped(self):
        out = sanitize('<p>hi</p><script>alert(1)</script>')
        self.assertNotIn('<script', out)
        self.assertIn('<p>hi</p>', out)

    def test_event_handlers_are_stripped(self):
        out = sanitize('<img src="/x.png" onerror="alert(1)">')
        self.assertNotIn('onerror', out)
        self.assertIn('src="/x.png"', out)

    def test_javascript_urls_are_stripped(self):
        out = sanitize('<a href="javascript:alert(1)">x</a>')
        self.assertNotIn('javascript:', out)

    def test_editor_output_survives(self):
        html = ('<h3 id="anchor" class="c" style="color:red">T</h3>'
                '<a href="https://example.com" target="_blank" rel="noopener">l</a>'
                '<figure><img src="/m.png" alt="a"></figure>')
        out = sanitize(html)
        for fragment in ('id="anchor"', 'class="c"', 'style="color:red"',
                         'href="https://example.com"', 'rel="noopener"',
                         '<figure>', 'alt="a"'):
            self.assertIn(fragment, out)

    def test_none_and_empty_are_safe(self):
        self.assertEqual(sanitize(None), "")
        self.assertEqual(sanitize(""), "")

    def test_first_sentence_output_is_not_marked_safe(self):
        # S6-11: no is_safe=True — autoescape must apply to the output.
        from django.utils.safestring import SafeString
        self.assertNotIsInstance(first_sentence("<b>x</b>. y"), SafeString)


class SectioningEscapingTests(TestCase):
    """S6-06: the sectioning round-trip must not un-escape stored entities."""

    def test_escaped_script_stays_escaped(self):
        content = ('<h2>Overview</h2>'
                   '<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>')
        body = split_sections(content)[0]["body"]
        self.assertNotIn('<script>', body)
        self.assertIn('&lt;script&gt;', body)

    def test_attribute_quotes_are_reescaped(self):
        content = ('<h2>Overview</h2>'
                   '<p><img src="/x.png" alt="a&quot;b"></p>')
        body = split_sections(content)[0]["body"]
        self.assertIn('alt="a&quot;b"', body)

    def test_titles_are_unescaped_plain_text(self):
        secs = split_sections('<h2>AT&amp;T Deal</h2><p>x</p>'
                              '<h2>Agent Evaluation</h2>'
                              '<h3>Q&amp;A Results</h3><p>y</p>')
        self.assertEqual(secs[0]["title"], "AT&T Deal")
        self.assertEqual(secs[1]["toc"][0]["title"], "Q&A Results")


class CSPHeaderTests(TestCase):
    """S6-10 / S7-03: public pages carry the CSP; staff routes are exempt."""

    def test_public_page_has_csp_header(self):
        resp = self.client.get('/')
        policy = resp.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", policy)
        self.assertIn("media-src 'self' https://storage.googleapis.com", policy)
        self.assertIn("object-src 'none'", policy)

    def test_nonce_is_emitted_on_pages_with_inline_scripts(self):
        # resume.html tags its inline AOS init with {{ request.csp_nonce }},
        # which also makes django-csp add the nonce to the header.
        resp = self.client.get('/resume/')
        self.assertIn('nonce-', resp.headers.get('Content-Security-Policy', ''))
        self.assertIn(b'<script nonce="', resp.content)

    def test_admin_route_is_exempt(self):
        from django.conf import settings
        resp = self.client.get(f'/{settings.ADMIN_PATH}/login/')
        self.assertNotIn('Content-Security-Policy', resp.headers)


class ContactFormTests(TestCase):
    """S6-02/S6-03: the public contact form validates server-side, drops
    honeypot spam, and throttles per client IP."""

    def setUp(self):
        super().setUp()
        cache.clear()

    def _post(self, **overrides):
        data = {
            'name': 'Dan', 'email': 'dan@example.com',
            'subject': 'Hello', 'message': 'A short message.',
        }
        data.update(overrides)
        return self.client.post('/contact/', data)

    def test_valid_submission_creates_message_and_redirects(self):
        resp = self._post()
        self.assertRedirects(resp, '/contact/')
        self.assertTrue(ContactMessage.objects.filter(email='dan@example.com').exists())

    def test_missing_name_does_not_create(self):
        resp = self._post(name='')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_invalid_email_does_not_create(self):
        self._post(email='not-an-email')
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_oversized_message_is_rejected(self):
        self._post(message='x' * 5001)
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_honeypot_is_silently_dropped(self):
        resp = self._post(website='http://spam.example')
        self.assertRedirects(resp, '/contact/')
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_whitespace_only_name_is_rejected(self):
        # S6-12: a whitespace-only field must not pass validation.
        self._post(name='   ')
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_error_path_retains_submitted_values(self):
        # S6-12: the bound form re-renders the user's input on error.
        resp = self._post(name='Dan', email='bad-email')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'value="Dan"')
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_sixth_submission_within_window_is_dropped(self):
        for _ in range(5):
            self._post()
        self.assertEqual(ContactMessage.objects.count(), 5)
        self._post()  # 6th: silently dropped by the throttle
        self.assertEqual(ContactMessage.objects.count(), 5)


class SlugDedupTests(TestCase):
    """S6-04: same-title rows get unique slugs instead of 500ing the admin."""

    def test_duplicate_article_titles_get_unique_slugs(self):
        cat = Category.objects.create(name='tech', title='Tech')
        a1 = Article.objects.create(category=cat, title='Same Title', content='x')
        a2 = Article.objects.create(category=cat, title='Same Title', content='y')
        self.assertEqual(a1.slug, 'same-title')
        self.assertEqual(a2.slug, 'same-title-2')
        self.assertNotEqual(a1.slug, a2.slug)

    def test_duplicate_project_titles_get_unique_slugs(self):
        p1 = Project.objects.create(title='Same Project', content='x')
        p2 = Project.objects.create(title='Same Project', content='y')
        self.assertEqual(p1.slug, 'same-project')
        self.assertEqual(p2.slug, 'same-project-2')
        self.assertNotEqual(p1.slug, p2.slug)


class ContentSurfaceTests(TestCase):
    """S6-05: the public content surface (publishing filters + staff previews)."""

    def setUp(self):
        super().setUp()
        self.cat = Category.objects.create(name='tech', title='Tech')
        self.published = Article.objects.create(
            category=self.cat, title='Published', content='x', is_published=True)
        self.draft = Article.objects.create(
            category=self.cat, title='Draft', content='y', is_published=False)

    def test_article_list_excludes_drafts(self):
        resp = self.client.get('/articles/')
        self.assertContains(resp, 'Published')
        self.assertNotContains(resp, 'Draft')

    def test_category_page_filters_unpublished(self):
        resp = self.client.get('/category/tech/')
        self.assertContains(resp, 'Published')
        self.assertNotContains(resp, 'Draft')

    def test_draft_article_detail_404s(self):
        self.assertEqual(self.client.get(f'/article/{self.draft.slug}/').status_code, 404)

    def test_published_article_detail_200s(self):
        self.assertEqual(self.client.get(f'/article/{self.published.slug}/').status_code, 200)

    def test_article_preview_requires_staff(self):
        from django.conf import settings
        resp = self.client.get(f'/article/{self.draft.slug}/preview/')
        self.assertEqual(resp.status_code, 302)
        # staff_member_required redirects to the ADMIN login, not the public one.
        self.assertIn(f'/{settings.ADMIN_PATH}/login/', resp['Location'])


HUMAN_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
)


class FunnelTelemetryTests(TestCase):
    """Phase 5: ad-blocker-proof server-side funnel telemetry and admin summary."""

    def setUp(self):
        super().setUp()
        cache.clear()
        FunnelEvent.objects.all().delete()

    @override_settings(ALLOWED_HOSTS=['danielmherman.com', 'testserver', 'localhost', '127.0.0.1'])
    def test_page_view_logs_utm_external_referrer_and_ignores_self_referrer(self):
        resp = self.client.get(
            '/?utm_source=linkedin&utm_medium=social&utm_campaign=ecc_launch',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_REFERER='https://www.linkedin.com/in/danherman/',
            HTTP_X_FORWARDED_FOR='203.0.113.10, 10.0.0.1',
            HTTP_HOST='danielmherman.com',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 1)

        ev = FunnelEvent.objects.first()
        self.assertEqual(ev.event_type, FunnelEvent.EVENT_PAGE_VIEW)
        self.assertEqual(ev.path, '/')
        self.assertEqual(ev.referrer_host, 'linkedin.com')
        self.assertEqual(ev.referrer_url, 'https://www.linkedin.com/in/danherman/')
        self.assertEqual(ev.utm_source, 'linkedin')
        self.assertEqual(ev.utm_medium, 'social')
        self.assertEqual(ev.utm_campaign, 'ecc_launch')
        self.assertNotIn('203.0.113.10', ev.ip_hash)
        self.assertEqual(len(ev.ip_hash), 16)
        self.assertFalse(ev.is_authenticated)

        # Same-host navigation must not record the site itself as referrer_host.
        resp2 = self.client.get(
            '/resume/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_REFERER='https://www.danielmherman.com/',
            HTTP_X_FORWARDED_FOR='203.0.113.10',
            HTTP_HOST='danielmherman.com',
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 2)
        ev2 = FunnelEvent.objects.first()
        self.assertEqual(ev2.path, '/resume/')
        self.assertEqual(ev2.referrer_host, '')
        self.assertEqual(ev2.ip_hash, ev.ip_hash)

    def test_ip_hash_monthly_and_daily_rotation(self):
        jan_early = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        jan_late = datetime(2026, 1, 25, 10, 0, tzinfo=UTC)
        feb_early = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)

        with override_settings(TELEMETRY_IP_HASH_WINDOW='monthly'):
            self.assertEqual(
                hash_client_ip('198.51.100.7', now=jan_early),
                hash_client_ip('198.51.100.7', now=jan_late),
            )
            self.assertNotEqual(
                hash_client_ip('198.51.100.7', now=jan_early),
                hash_client_ip('198.51.100.7', now=feb_early),
            )

        with override_settings(TELEMETRY_IP_HASH_WINDOW='daily'):
            self.assertNotEqual(
                hash_client_ip('198.51.100.7', now=jan_early),
                hash_client_ip('198.51.100.7', now=jan_late),
            )

    def test_bots_health_checks_and_blank_ua_are_ignored(self):
        for ua in ('', 'GoogleHC/1.0', 'Googlebot/2.1 (+http://www.google.com/bot.html)', 'curl/8.4.0'):
            resp = self.client.get('/', HTTP_USER_AGENT=ua)
            self.assertEqual(resp.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 0)

    def test_staff_users_and_excluded_paths_are_ignored(self):
        User = get_user_model()
        staff = User.objects.create_user(username='staffer', password='pw', is_staff=True)
        self.client.force_login(staff)

        self.client.get('/', HTTP_USER_AGENT=HUMAN_UA)
        self.client.get(f'/{settings.ADMIN_PATH}/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        self.client.logout()
        proj = Project.objects.create(title='Test ECC', content='<h2>Overview</h2><p>hi</p>', is_active=True)
        self.client.get(f'/projects/{proj.slug}/preview/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(FunnelEvent.objects.count(), 0)

    @override_settings(ALLOWED_HOSTS=['danielmherman.com', 'testserver', 'localhost', '127.0.0.1'])
    def test_telemetry_beacon_validation_security_and_throttle(self):
        # Valid engagement events
        valid_payloads = [
            {'event_type': 'resume_lens_toggle', 'path': '/resume/', 'metadata': {'domain': 'ml_ai_swe'}},
            {'event_type': 'resume_print', 'path': '/resume/', 'metadata': {'domain': 'complete'}},
            {'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_1'}},
            {'event_type': 'outbound_click', 'path': '/resume/', 'metadata': {'target': 'linkedin'}},
            {'event_type': 'outbound_click', 'path': '/', 'metadata': {'target': 'github'}},
            {'event_type': 'outbound_click', 'path': '/resume/', 'metadata': {'target': 'email'}},
        ]
        for body in valid_payloads:
            resp = self.client.post(
                '/telemetry/event/',
                data=json.dumps(body),
                content_type='application/json',
                HTTP_USER_AGENT=HUMAN_UA,
                HTTP_X_FORWARDED_FOR='203.0.113.42',
            )
            self.assertEqual(resp.status_code, 204)

        self.assertEqual(FunnelEvent.objects.count(), len(valid_payloads))

        # Disallowed event types and tampered metadata return 400
        for bad in (
            {'event_type': 'page_view', 'path': '/'},
            {'event_type': 'oauth_start', 'path': '/'},
            {'event_type': 'resume_lens_toggle', 'path': '/resume/', 'metadata': {'domain': 'evil'}},
            {'event_type': 'outbound_click', 'path': '/', 'metadata': {'target': 'arbitrary'}},
            {'event_type': 'video_play', 'path': '//evil.com', 'metadata': {'video': 'video_1'}},
        ):
            resp = self.client.post(
                '/telemetry/event/',
                data=json.dumps(bad),
                content_type='application/json',
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertEqual(resp.status_code, 400)

        # Oversized body (> 512 bytes) returns 400
        resp_big = self.client.post(
            '/telemetry/event/',
            data='x' * 600,
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_big.status_code, 400)

        # Cross-origin Origin header returns 403
        resp_xorigin = self.client.post(
            '/telemetry/event/',
            data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_1'}}),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_ORIGIN='https://evil.example',
            HTTP_HOST='danielmherman.com',
        )
        self.assertEqual(resp_xorigin.status_code, 403)

        # Per-IP rate limit (60/min) returns 429 on 61st event
        cache.clear()
        for idx in range(60):
            r = self.client.post(
                '/telemetry/event/',
                data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_2'}}),
                content_type='application/json',
                HTTP_USER_AGENT=HUMAN_UA,
                HTTP_X_FORWARDED_FOR='198.51.100.99',
            )
            self.assertEqual(r.status_code, 204, f'Unexpected status on request {idx}')
        r_over = self.client.post(
            '/telemetry/event/',
            data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_2'}}),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='198.51.100.99',
        )
        self.assertEqual(r_over.status_code, 429)

    def test_telemetry_db_failure_is_failsafe_on_public_pages(self):
        with patch('content.telemetry.FunnelEvent.objects.create', side_effect=RuntimeError('db down')):
            resp = self.client.get('/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(resp.status_code, 200)

    def test_telemetry_beacon_enforces_csrf_token(self):
        from django.test import Client

        csrf_client = Client(enforce_csrf_checks=True)
        resp_missing = csrf_client.post(
            '/telemetry/event/',
            data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_1'}}),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_missing.status_code, 403)

        page_resp = csrf_client.get('/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(page_resp.status_code, 200)
        csrf_token = page_resp.cookies['csrftoken'].value
        self.assertIn(b'<meta name="csrf-token"', page_resp.content)

        resp_valid = csrf_client.post(
            '/telemetry/event/',
            data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_1'}}),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(resp_valid.status_code, 204)

    def test_admin_funnel_dashboard_and_purge_command(self):
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/',
            referrer_host='linkedin.com',
            utm_source='linkedin',
            ip_hash='abc123def4560001',
        )
        old_ev = FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/resume/',
            ip_hash='abc123def4560002',
        )
        FunnelEvent.objects.filter(pk=old_ev.pk).update(
            created_at=timezone.now() - timedelta(days=45)
        )

        User = get_user_model()
        staff = User.objects.create_superuser(username='admin_user', email='a@b.com', password='pw')
        self.client.force_login(staff)

        for window in ('today', '7d', '30d', 'all'):
            resp = self.client.get(
                f'/{settings.ADMIN_PATH}/content/funnelevent/?window={window}',
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Funnel Summary')
            self.assertContains(resp, 'linkedin.com')

        out_dry = StringIO()
        call_command('purge_funnel_events', days=30, dry_run=True, stdout=out_dry)
        self.assertIn('dry-run: 1 funnel event(s)', out_dry.getvalue())
        self.assertEqual(FunnelEvent.objects.count(), 2)

        out_real = StringIO()
        call_command('purge_funnel_events', days=30, stdout=out_real)
        self.assertIn('deleted 1 funnel event(s)', out_real.getvalue())
        self.assertEqual(FunnelEvent.objects.count(), 1)

    def test_admin_funnel_custom_start_end_range(self):
        # 14:30 UTC in November = 09:30 AM EST in New York (UTC-5)
        t1 = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
        t2 = datetime(2026, 11, 15, 14, 30, tzinfo=UTC)
        t3 = datetime(2026, 11, 25, 18, 0, tzinfo=UTC)

        for created, path in ((t1, '/'), (t2, '/resume/'), (t3, '/demo/')):
            ev = FunnelEvent.objects.create(
                event_type=FunnelEvent.EVENT_PAGE_VIEW,
                path=path,
                ip_hash=f'hash-{path}',
            )
            FunnelEvent.objects.filter(pk=ev.pk).update(created_at=created)

        User = get_user_model()
        staff = User.objects.create_superuser(username='admin_rng', email='r@b.com', password='pw')
        self.client.force_login(staff)

        # Bounded New York datetime-local range (09:00..10:00 EST) captures t2 (14:30 UTC)
        resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15T09:00', 'end': '2026-11-15T10:00'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp.status_code, 200)
        summary = resp.context['telemetry_summary']
        self.assertTrue(summary['is_custom'])
        self.assertIn('EST', summary['window_label'])
        self.assertEqual(summary['kpis']['page_views'], 1)
        self.assertEqual(summary['top_pages'][0]['path'], '/resume/')
        self.assertEqual(resp.context['cl'].result_count, 1)
        self.assertContains(resp, '2026-11-15 09:30 AM EST')

        # 14:00..15:00 EST (= 19:00..20:00 UTC) must NOT match 14:30 UTC
        resp_utc_mistake = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15T14:00', 'end': '2026-11-15T15:00'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_utc_mistake.status_code, 200)
        self.assertEqual(resp_utc_mistake.context['telemetry_summary']['kpis']['page_views'], 0)
        self.assertEqual(resp_utc_mistake.context['cl'].result_count, 0)

        # Plain YYYY-MM-DD end date is inclusive through 23:59:59 NY time
        resp_day = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15', 'end': '2026-11-15'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_day.status_code, 200)
        self.assertEqual(resp_day.context['telemetry_summary']['kpis']['page_views'], 1)
        self.assertEqual(resp_day.context['cl'].result_count, 1)

        # Open-ended start-only bound (09:00 EST on Nov 15) captures t2 and t3
        resp_start_only = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15T09:00'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_start_only.status_code, 200)
        self.assertEqual(resp_start_only.context['telemetry_summary']['kpis']['page_views'], 2)
        self.assertEqual(resp_start_only.context['cl'].result_count, 2)

        # Reversed start > end shows inline error without crashing or redirecting
        resp_reversed = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-25T00:00', 'end': '2026-11-10T00:00'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_reversed.status_code, 200)
        self.assertContains(resp_reversed, 'Start time must be before or equal to End time.')

        # Unparseable timestamp shows inline error cleanly
        resp_bad = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': 'not-a-date'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_bad.status_code, 200)
        self.assertContains(resp_bad, 'Start timestamp could not be parsed.')

    def test_demo_console_page_view_tracked_with_device_while_api_subpaths_excluded(self):
        mobile_ua = (
            'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
            'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1'
        )
        user = get_user_model().objects.create_user(username='demo_visitor', password='pw')
        self.client.force_login(user)

        desktop_resp = self.client.get('/demo/a2ui/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(desktop_resp.status_code, 200)

        mobile_resp = self.client.get('/demo/a2ui/', HTTP_USER_AGENT=mobile_ua)
        self.assertEqual(mobile_resp.status_code, 200)

        hint_resp = self.client.get(
            '/demo/a2ui/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_SEC_CH_UA_MOBILE='?1',
        )
        self.assertEqual(hint_resp.status_code, 200)

        # API subpaths under /demo/a2ui/ remain excluded
        self.assertEqual(self.client.get('/demo/a2ui/conversations/', HTTP_USER_AGENT=HUMAN_UA).status_code, 200)
        self.assertEqual(self.client.get('/demo/a2ui/patients/?q=bruce', HTTP_USER_AGENT=HUMAN_UA).status_code, 200)

        events = list(FunnelEvent.objects.order_by('created_at', 'id'))
        self.assertEqual(len(events), 3)
        self.assertTrue(all(ev.event_type == FunnelEvent.EVENT_PAGE_VIEW for ev in events))
        self.assertTrue(all(ev.path == '/demo/a2ui/' for ev in events))
        self.assertTrue(all(ev.is_authenticated for ev in events))
        self.assertEqual([ev.metadata.get('device') for ev in events], ['desktop', 'mobile', 'mobile'])

    def test_admin_funnel_summary_shows_demo_console_and_device_breakdowns(self):
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/demo/a2ui/',
            ip_hash='h1',
            metadata={'device': 'desktop'},
        )
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/accounts/login/',
            ip_hash='h2',
            metadata={'device': 'mobile'},
        )
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_OAUTH_START,
            path='/accounts/oauth/google/start/',
            ip_hash='h2',
            metadata={'provider': 'google', 'device': 'mobile'},
        )

        staff = get_user_model().objects.create_superuser(username='admin_dev', email='d@b.com', password='pw')
        self.client.force_login(staff)
        resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/?window=30d',
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Live Demo Console (/demo/a2ui/)')
        self.assertContains(resp, 'Devices (Views)')
        self.assertContains(resp, 'Login / OAuth Devices')

        summary = resp.context['telemetry_summary']
        self.assertEqual(dict(summary['device_breakdown']), {'desktop': 1, 'mobile': 1})
        self.assertEqual(dict(summary['login_device_breakdown']), {'mobile': 2})

    def test_robots_txt_disallows_auth_demo_telemetry_and_omits_admin_path(self):
        FunnelEvent.objects.all().delete()
        resp = self.client.get('/robots.txt', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/plain', resp['Content-Type'])
        body = resp.content.decode('utf-8')
        self.assertIn('User-agent: *', body)
        self.assertIn('Disallow: /accounts/', body)
        self.assertIn('Disallow: /demo/', body)
        self.assertIn('Disallow: /telemetry/', body)
        self.assertNotIn(settings.ADMIN_PATH, body)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        head_resp = self.client.head('/robots.txt', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(head_resp.status_code, 200)

    def test_admin_funnel_daily_trend_normalized_sources_and_recent_sessions(self):
        # Day 1 (Nov 15 NY): bounce visitor on /, plus LinkedIn visitor who reads ECC & clicks GitHub.
        d1_bounce = datetime(2026, 11, 15, 15, 0, tzinfo=UTC)
        d1_li = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)
        # Day 2 (Nov 16 NY): lnkd.in visitor watches video_1.
        d2_lnkd = datetime(2026, 11, 16, 18, 0, tzinfo=UTC)

        rows = [
            (FunnelEvent.EVENT_PAGE_VIEW, '/', '', 'bounce_ip', {'device': 'mobile'}, d1_bounce),
            (FunnelEvent.EVENT_PAGE_VIEW, '/', 'linkedin.com', 'li_ip', {'device': 'desktop'}, d1_li),
            # Internal navigation has referrer_host=''; must NOT inflate Direct landing visitors.
            (FunnelEvent.EVENT_PAGE_VIEW, '/projects/enterprise-clinical-copilot/', '', 'li_ip', {'device': 'desktop'}, d1_li + timedelta(minutes=1)),
            (FunnelEvent.EVENT_OUTBOUND_CLICK, '/projects/enterprise-clinical-copilot/', '', 'li_ip', {'target': 'github', 'device': 'desktop'}, d1_li + timedelta(minutes=2)),
            (FunnelEvent.EVENT_PAGE_VIEW, '/', 'lnkd.in', 'lnkd_ip', {'device': 'mobile'}, d2_lnkd),
            (FunnelEvent.EVENT_VIDEO_PLAY, '/', '', 'lnkd_ip', {'video': 'video_1', 'device': 'mobile'}, d2_lnkd + timedelta(minutes=1)),
        ]
        for ev_type, path, ref_host, ip_h, meta, ts in rows:
            ev = FunnelEvent.objects.create(
                event_type=ev_type,
                path=path,
                referrer_host=ref_host,
                ip_hash=ip_h,
                metadata=meta,
            )
            FunnelEvent.objects.filter(pk=ev.pk).update(created_at=ts)

        staff = get_user_model().objects.create_superuser(username='admin_dash', email='dash@b.com', password='pw')
        self.client.force_login(staff)

        resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15', 'end': '2026-11-16'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '<svg viewBox="0 0 600 120"')
        self.assertContains(resp, 'Portfolio Funnel')
        self.assertContains(resp, 'End-to-End Live Demo Funnel')
        self.assertContains(resp, 'Recent Engaged Sessions')
        self.assertContains(resp, 'href="?start=2026-11-15&amp;end=2026-11-16&amp;q=li_ip#changelist"')
        self.assertContains(resp, 'href="?start=2026-11-15&amp;end=2026-11-16&amp;q=lnkd_ip#changelist"')
        self.assertNotContains(resp, 'q=bounce_ip')

        summary = resp.context['telemetry_summary']
        self.assertEqual(summary['kpis']['unique_visitors'], 3)
        self.assertEqual(summary['kpis']['engaged_visitors'], 2)

        # Daily trend has 2 NY days: Nov 15 (2 visitors, 1 engaged) and Nov 16 (1 visitor, 1 engaged).
        trend_days = summary['daily_trend']['days']
        self.assertEqual([(d['iso_date'], d['visitors'], d['engaged']) for d in trend_days], [
            ('2026-11-15', 2, 1),
            ('2026-11-16', 1, 1),
        ])

        # linkedin.com + lnkd.in merge into LinkedIn (2 visitors); Direct has only 1 landing visitor.
        sources = {row['label']: row for row in summary['traffic_sources']}
        self.assertEqual(sources['LinkedIn']['visitors'], 2)
        self.assertEqual(sources['LinkedIn']['views'], 2)
        self.assertEqual(sources['Direct / Dark Social']['visitors'], 1)

        # Recent sessions exclude bounce_ip and show li_ip & lnkd_ip journeys.
        sessions = {s['ip_hash']: s for s in summary['recent_sessions']}
        self.assertEqual(set(sessions.keys()), {'li_ip', 'lnkd_ip'})
        self.assertEqual(sessions['li_ip']['source'], 'LinkedIn')
        self.assertEqual(sessions['li_ip']['device'], 'Desktop')
        self.assertEqual(sessions['li_ip']['journey_steps'], ['/', '/projects/ecc/', 'click:github'])

        # Empty window renders cleanly without SVG errors.
        empty_resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-01-01', 'end': '2026-01-02'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(empty_resp.status_code, 200)
        self.assertContains(empty_resp, 'No visitor activity in selected window.')
        self.assertContains(empty_resp, 'No engaged sessions in selected window.')

    def test_admin_funnel_defaults_to_today_and_preserves_filters_to_changelist(self):
        from zoneinfo import ZoneInfo

        ny_tz = ZoneInfo('America/New_York')
        now_ny = timezone.now().astimezone(ny_tz)
        start_today_ny = now_ny.replace(hour=0, minute=0, second=0, microsecond=0)

        today_ev = FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/resume/',
            ip_hash='today_ip',
            metadata={'device': 'desktop'},
        )
        FunnelEvent.objects.filter(pk=today_ev.pk).update(created_at=start_today_ny)

        old_ev = FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/projects/enterprise-clinical-copilot/',
            ip_hash='older_ip',
            metadata={'device': 'mobile'},
        )
        FunnelEvent.objects.filter(pk=old_ev.pk).update(
            created_at=now_ny - timedelta(days=3)
        )

        staff = get_user_model().objects.create_superuser(username='admin_today', email='t@b.com', password='pw')
        self.client.force_login(staff)

        before_ny = timezone.now().astimezone(ny_tz)
        resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            HTTP_USER_AGENT=HUMAN_UA,
        )
        after_ny = timezone.now().astimezone(ny_tz)

        self.assertEqual(resp.status_code, 200)
        summary = resp.context['telemetry_summary']
        self.assertEqual(summary['window'], 'today')
        self.assertFalse(summary['is_custom'])
        self.assertTrue(summary['start_input'].endswith('T00:00'))
        self.assertIn(
            summary['end_input'],
            {before_ny.strftime('%Y-%m-%dT%H:%M'), after_ny.strftime('%Y-%m-%dT%H:%M')},
        )
        self.assertEqual(summary['kpis']['page_views'], 1)
        self.assertEqual(resp.context['cl'].result_count, 1)

        resp_preserved = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'window': '7d', 'bots': 'include'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp_preserved.status_code, 200)
        preserved_summary = resp_preserved.context['telemetry_summary']
        sessions = {s['ip_hash']: s for s in preserved_summary['recent_sessions']}
        self.assertIn('today_ip', sessions)
        self.assertEqual(
            sessions['today_ip']['events_url'],
            '?window=7d&bots=include&q=today_ip#changelist',
        )
        self.assertEqual(preserved_summary['reset_url'], '?window=today&bots=include')
        self.assertContains(resp_preserved, "var topKeys = ['window', 'start', 'end', 'bots'];")
        self.assertContains(resp_preserved, "document.getElementById('changelist-search')")
        self.assertContains(resp_preserved, 'scroll-margin-top: 12px;')

    def test_admin_demo_funnel_combines_oauth_quota_and_conversations_excluding_staff(self):
        from django.apps import apps

        SocialAccount = apps.get_model('demo', 'SocialAccount')
        DemoQuota = apps.get_model('demo', 'DemoQuota')
        Conversation = apps.get_model('demo', 'Conversation')
        DemoPatient = apps.get_model('demo', 'DemoPatient')

        User = get_user_model()
        patient = DemoPatient.objects.create(
            hadm_id=90000001,
            display_name='Synthetic Patient',
            age=65,
            sex='M',
            summary='HF',
            split_name='test',
        )

        in_window = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)
        out_of_window = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

        # Non-staff user 1 (Google): has a Conversation with 3 turns.
        u1 = User.objects.create_user(username='g_user1', password='pw')
        sa1 = SocialAccount.objects.create(user=u1, provider='google', provider_uid='g-1')
        SocialAccount.objects.filter(pk=sa1.pk).update(created_at=in_window)
        q1 = DemoQuota.objects.create(user=u1, used=1)
        DemoQuota.objects.filter(pk=q1.pk).update(updated_at=in_window)
        Conversation.objects.create(user=u1, patient=patient, created_at=in_window, turn_count=3)

        # Non-staff user 2 (GitHub): conversation expired/absent, but DemoQuota.used=1 in window.
        u2 = User.objects.create_user(username='gh_user2', password='pw')
        sa2 = SocialAccount.objects.create(user=u2, provider='github', provider_uid='gh-2')
        SocialAccount.objects.filter(pk=sa2.pk).update(created_at=in_window)
        q2 = DemoQuota.objects.create(user=u2, used=1)
        DemoQuota.objects.filter(pk=q2.pk).update(updated_at=in_window)

        # Out-of-window non-staff user: must not be counted.
        u_old = User.objects.create_user(username='g_old', password='pw')
        sa_old = SocialAccount.objects.create(user=u_old, provider='google', provider_uid='g-old')
        SocialAccount.objects.filter(pk=sa_old.pk).update(created_at=out_of_window)
        q_old = DemoQuota.objects.create(user=u_old, used=1)
        DemoQuota.objects.filter(pk=q_old.pk).update(updated_at=out_of_window)

        # Staff user with heavy demo usage: must be excluded from visitor demo metrics.
        staff = User.objects.create_superuser(username='admin_demo', email='ad@b.com', password='pw')
        sa_staff = SocialAccount.objects.create(user=staff, provider='google', provider_uid='g-staff')
        SocialAccount.objects.filter(pk=sa_staff.pk).update(created_at=in_window)
        q_staff = DemoQuota.objects.create(user=staff, used=5)
        DemoQuota.objects.filter(pk=q_staff.pk).update(updated_at=in_window)
        Conversation.objects.create(user=staff, patient=patient, created_at=in_window, turn_count=12)

        for ev_type, path, ip_h in (
            (FunnelEvent.EVENT_PAGE_VIEW, '/accounts/login/', 'd_ip1'),
            (FunnelEvent.EVENT_OAUTH_START, '/accounts/oauth/google/start/', 'd_ip1'),
            (FunnelEvent.EVENT_PAGE_VIEW, '/demo/a2ui/', 'd_ip1'),
            (FunnelEvent.EVENT_PAGE_VIEW, '/accounts/login/', 'd_ip2'),
        ):
            ev = FunnelEvent.objects.create(event_type=ev_type, path=path, ip_hash=ip_h)
            FunnelEvent.objects.filter(pk=ev.pk).update(created_at=in_window)

        self.client.force_login(staff)
        resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15', 'end': '2026-11-15'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(resp.status_code, 200)
        demo_funnel = resp.context['telemetry_summary']['demo_funnel']
        self.assertEqual(demo_funnel['login_page_visitors'], 2)
        self.assertEqual(demo_funnel['oauth_start_visitors'], 1)
        self.assertEqual(demo_funnel['accounts_created'], 2)
        self.assertEqual(demo_funnel['google_accounts'], 1)
        self.assertEqual(demo_funnel['github_accounts'], 1)
        self.assertEqual(demo_funnel['console_visitors'], 1)
        self.assertEqual(demo_funnel['active_users'], 2)
        self.assertEqual(demo_funnel['conversations_started'], 1)
        self.assertEqual(demo_funnel['total_turns'], 3)

    @override_settings(TELEMETRY_REQUIRE_BROWSER_HEADERS=True)
    def test_browser_header_check_filters_ua_spoofers_without_blocking_content(self):
        # Missing Accept-Language and Sec-Fetch-* on a modern Chrome UA: served 200, not logged.
        spoof_home = self.client.get('/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(spoof_home.status_code, 200)
        spoof_pdf = self.client.get('/resume/pdf/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(spoof_pdf.status_code, 200)
        b''.join(spoof_pdf.streaming_content)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        # Missing Sec-Fetch-Mode on Chrome/126 even with Accept-Language: not logged.
        partial = self.client.get(
            '/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9',
        )
        self.assertEqual(partial.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        # Non-navigation Sec-Fetch-Mode (cors): not logged.
        cors_req = self.client.get(
            '/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9',
            HTTP_SEC_FETCH_MODE='cors',
            HTTP_SEC_FETCH_DEST='empty',
        )
        self.assertEqual(cors_req.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        # Full browser navigation headers: logged normally.
        real = self.client.get(
            '/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9',
            HTTP_SEC_FETCH_MODE='navigate',
            HTTP_SEC_FETCH_DEST='document',
        )
        self.assertEqual(real.status_code, 200)
        self.assertEqual(FunnelEvent.objects.count(), 1)

    def test_excluded_owner_ip_hashes_ignored_on_ingest_and_admin_summary(self):
        owner_ip = '203.0.113.77'
        owner_hash = hash_client_ip(owner_ip)

        # Seed a historical row from the owner's hash before enabling exclusion.
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/',
            ip_hash=owner_hash,
        )
        FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_PAGE_VIEW,
            path='/',
            ip_hash='external_visitor1',
        )

        with override_settings(TELEMETRY_EXCLUDED_IP_HASHES=frozenset({owner_hash})):
            # Live requests from owner IP return normally but create 0 new events.
            self.assertEqual(
                self.client.get('/', HTTP_USER_AGENT=HUMAN_UA, HTTP_X_FORWARDED_FOR=owner_ip).status_code,
                200,
            )
            pdf_resp = self.client.get(
                '/resume/pdf/',
                HTTP_USER_AGENT=HUMAN_UA,
                HTTP_X_FORWARDED_FOR=owner_ip,
            )
            self.assertEqual(pdf_resp.status_code, 200)
            b''.join(pdf_resp.streaming_content)
            beacon_resp = self.client.post(
                '/telemetry/event/',
                data=json.dumps({'event_type': 'video_play', 'path': '/', 'metadata': {'video': 'video_1'}}),
                content_type='application/json',
                HTTP_USER_AGENT=HUMAN_UA,
                HTTP_X_FORWARDED_FOR=owner_ip,
            )
            self.assertEqual(beacon_resp.status_code, 204)
            self.assertEqual(FunnelEvent.objects.count(), 2)

            # Admin summary also hides the historical row from owner_hash.
            staff = get_user_model().objects.create_superuser(username='admin_excl', email='e@b.com', password='pw')
            self.client.force_login(staff)
            resp = self.client.get(f'/{settings.ADMIN_PATH}/content/funnelevent/?window=30d', HTTP_USER_AGENT=HUMAN_UA)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context['telemetry_summary']['kpis']['unique_visitors'], 1)

    def test_resume_pdf_beacon_validation_and_deduped_summary_breakdown(self):
        # Valid button_click beacon succeeds; tampered source is rejected.
        ok_resp = self.client.post(
            '/telemetry/event/',
            data=json.dumps({
                'event_type': 'resume_print',
                'path': '/resume/',
                'metadata': {'source': 'button_click'},
            }),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='198.51.100.10',
        )
        self.assertEqual(ok_resp.status_code, 204)

        bad_resp = self.client.post(
            '/telemetry/event/',
            data=json.dumps({
                'event_type': 'resume_print',
                'path': '/resume/',
                'metadata': {'source': 'evil'},
            }),
            content_type='application/json',
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Same IP then hits GET /resume/pdf/ -> should NOT double-count as a direct fetch.
        pdf_resp = self.client.get(
            '/resume/pdf/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='198.51.100.10',
        )
        self.assertEqual(pdf_resp.status_code, 200)
        b''.join(pdf_resp.streaming_content)

        # Separate IP hits /resume/pdf/ directly -> counted as 1 direct fetch.
        pdf_direct = self.client.get(
            '/resume/pdf/',
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='198.51.100.20',
        )
        self.assertEqual(pdf_direct.status_code, 200)
        b''.join(pdf_direct.streaming_content)

        staff = get_user_model().objects.create_superuser(username='admin_pdf', email='p@b.com', password='pw')
        self.client.force_login(staff)
        resp = self.client.get(f'/{settings.ADMIN_PATH}/content/funnelevent/?window=30d', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(resp.status_code, 200)
        kpis = resp.context['telemetry_summary']['kpis']
        self.assertEqual(kpis['resume_button_clicks'], 1)
        self.assertEqual(kpis['resume_direct_fetches'], 1)
        self.assertEqual(kpis['resume_pdf_downloads'], 2)
        self.assertContains(resp, '1 button clicks · 1 direct PDF fetches')

    def test_burst_crawler_suppressed_by_default_with_include_toggle(self):
        base_ts = datetime(2026, 11, 15, 9, 57, tzinfo=UTC)

        # BFS crawler hits 6 distinct paths within 30 seconds without JS beacons.
        crawler_paths = ('/', '/privacy/', '/terms/', '/projects/enterprise-clinical-copilot/', '/resume/', '/accounts/login/')
        for idx, path in enumerate(crawler_paths):
            ev = FunnelEvent.objects.create(
                event_type=FunnelEvent.EVENT_PAGE_VIEW,
                path=path,
                ip_hash='bfs_crawler_ip01',
                metadata={'device': 'desktop'},
            )
            FunnelEvent.objects.filter(pk=ev.pk).update(created_at=base_ts + timedelta(seconds=idx * 5))

        # Fast human hits 5 paths in 25 seconds BUT emits a real JS video_play beacon -> kept!
        for idx, path in enumerate(('/', '/projects/enterprise-clinical-copilot/', '/resume/', '/privacy/', '/terms/')):
            ev = FunnelEvent.objects.create(
                event_type=FunnelEvent.EVENT_PAGE_VIEW,
                path=path,
                ip_hash='fast_human_ip002',
                metadata={'device': 'desktop'},
            )
            FunnelEvent.objects.filter(pk=ev.pk).update(created_at=base_ts + timedelta(seconds=idx * 5))
        vid = FunnelEvent.objects.create(
            event_type=FunnelEvent.EVENT_VIDEO_PLAY,
            path='/',
            ip_hash='fast_human_ip002',
            metadata={'video': 'video_1', 'device': 'desktop'},
        )
        FunnelEvent.objects.filter(pk=vid.pk).update(created_at=base_ts + timedelta(seconds=30))

        staff = get_user_model().objects.create_superuser(username='admin_bot', email='b@b.com', password='pw')
        self.client.force_login(staff)

        hidden_resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15', 'end': '2026-11-15'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(hidden_resp.status_code, 200)
        self.assertContains(hidden_resp, 'Show all')
        hidden_summary = hidden_resp.context['telemetry_summary']
        self.assertFalse(hidden_summary['include_bots'])
        self.assertEqual(hidden_summary['suspected_bot_ips'], 1)
        self.assertEqual(hidden_summary['suspected_bot_events'], 6)
        self.assertEqual(hidden_summary['kpis']['unique_visitors'], 1)
        self.assertIn('bots=include', hidden_summary['bots_toggle_url'])

        shown_resp = self.client.get(
            f'/{settings.ADMIN_PATH}/content/funnelevent/',
            data={'start': '2026-11-15', 'end': '2026-11-15', 'bots': 'include'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(shown_resp.status_code, 200)
        self.assertContains(shown_resp, 'Hide bots')
        shown_summary = shown_resp.context['telemetry_summary']
        self.assertTrue(shown_summary['include_bots'])
        self.assertEqual(shown_summary['kpis']['unique_visitors'], 2)
        self.assertNotIn('bots=include', shown_summary['bots_toggle_url'])


class ShowcaseVideoTests(TestCase):
    """Track 1A: showcase videos redirect to GCS in production and block unknown names."""

    @override_settings(IS_PRODUCTION=True, GS_BUCKET_NAME='danielmherman-media')
    def test_production_redirects_allowlisted_video_to_gcs(self):
        resp = self.client.get('/videos/video_1.mp4')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            resp['Location'],
            'https://storage.googleapis.com/danielmherman-media/videos/video_1.mp4',
        )

    @override_settings(IS_PRODUCTION=True, GS_BUCKET_NAME='danielmherman-media')
    def test_unknown_video_returns_404_even_in_production(self):
        resp = self.client.get('/videos/not_allowed.mp4')
        self.assertEqual(resp.status_code, 404)

    def test_homepage_video_uses_lazy_preload_none_poster_and_v2(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'preload="none"')
        self.assertContains(resp, 'video_1_poster')
        self.assertContains(resp, 'video_1.mp4?v=2')
        self.assertNotContains(resp, 'preload="auto"')


class LegalPagesTests(TestCase):
    """Track 1B: public /privacy/ and /terms/ pages and footer/login discovery links."""

    def test_privacy_and_terms_render_publicly(self):
        for route in ('/privacy/', '/terms/'):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'dan@danielmherman.com')
            self.assertContains(resp, 'synthetic', html=False)

    def test_homepage_and_login_link_to_privacy_and_terms(self):
        for route in ('/', '/accounts/login/'):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'href="/privacy/"')
            self.assertContains(resp, 'href="/terms/"')


class CdnCacheControlTests(TestCase):
    """Option B Cloud CDN safeguard: dynamic routes must never emit Cache-Control: public."""

    def test_dynamic_routes_never_emit_public_cache_control(self):
        for route in ('/', '/resume/', '/resume/pdf/', '/accounts/login/', '/privacy/', '/terms/'):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)
            cc = resp.headers.get('Cache-Control', '').lower()
            self.assertNotIn('public', cc, f'{route} unexpectedly emitted public Cache-Control')

        demo_landing = self.client.get('/demo/')
        self.assertEqual(demo_landing.status_code, 302)
        self.assertNotIn('public', demo_landing.headers.get('Cache-Control', '').lower())

        user = get_user_model().objects.create_user(username='cdn_check', password='pw')
        self.client.force_login(user)
        console_resp = self.client.get('/demo/a2ui/')
        self.assertEqual(console_resp.status_code, 200)
        self.assertNotIn('public', console_resp.headers.get('Cache-Control', '').lower())

        ask_resp = self.client.post(
            '/demo/a2ui/ask/',
            data=json.dumps({}),
            content_type='application/json',
        )
        self.assertNotIn('public', ask_resp.headers.get('Cache-Control', '').lower())


class ResumeDataIntegrityTests(TestCase):
    """Single-column engineering resume + static PDF parity, dates, POV, and telemetry."""

    def test_resume_data_schema_dates_pov_and_metrics(self):
        from pathlib import Path

        raw_text = (Path(__file__).resolve().parent / 'resume_data.json').read_text(
            encoding='utf-8'
        )
        self.assertNotIn('30.5', raw_text)
        self.assertNotIn('three calendar decades', raw_text.lower())
        self.assertNotIn('tier 2 bank launch', raw_text.lower())
        self.assertEqual(raw_text.lower().count('caregiving'), 1)
        for leak in (
            'his newborn', 'my newborn', 'dan designs', 'he enforces', '\u2014', '\u2013',
            'llc', 'consulting', '13 years', 'blind', 'solo architect', '12-layer',
        ):
            self.assertNotIn(leak, raw_text.lower())

        data = json.loads(raw_text)
        self.assertNotIn('domains', data)
        self.assertNotIn('education', data)
        self.assertNotIn('phone', data['header'])
        self.assertEqual(data['header']['title'], 'AI/ML Engineer')

        skills_by_cat = {row['category']: row['items'] for row in data['skills']}
        self.assertEqual(list(skills_by_cat), ['Languages', 'AI & ML', 'Google Cloud', 'Engineering'])
        self.assertEqual(skills_by_cat['Languages'], 'Python, SQL')
        for token in ('LangGraph', 'MCP (FastMCP)', 'Gemini', 'XGBoost', 'PyTorch', 'TensorFlow'):
            self.assertIn(token, skills_by_cat['AI & ML'])
        for token in ('Vertex AI', 'Pub/Sub', 'Dataflow', 'Bigtable', 'Firestore'):
            self.assertIn(token, skills_by_cat['Google Cloud'])
        for token in ('Terraform', 'GitHub Actions', 'SSE (Server-Sent Events)'):
            self.assertIn(token, skills_by_cat['Engineering'])

        exp_periods = [role.get('period') for role in data['experience']]
        prior_periods = [role.get('period') for role in data['prior_experience']]
        self.assertEqual(exp_periods, ['2023 - Present'])
        self.assertEqual(data['experience'][0]['project']['name'], 'Enterprise Clinical Copilot')
        self.assertEqual(data['experience'][0]['project']['period'], '2026')
        self.assertEqual(data['career_break']['period'], '2019 - 2022')
        self.assertEqual(prior_periods, ['2017 - 2019', '2013 - 2016', '2006 - 2012'])
        self.assertEqual(data['prior_experience_heading'], 'Enterprise Sales')
        self.assertEqual(len(data['training']), 4)

        all_bullets = [
            bullet
            for role in (*data['experience'], *data['prior_experience'])
            for bullet in role.get('bullets', [])
        ]
        joined = '\n'.join(all_bullets)
        for metric in ('$25M', '$4.5M', '$26M', '0.328', '29 of 30', '5.45s'):
            self.assertIn(metric, joined)

    def test_resume_page_is_flat_single_column_with_download_pdf_link(self):
        resp = self.client.get('/resume/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        res_section = html.split('<div class="res-page">', 1)[1]

        self.assertNotIn('style=', res_section)
        self.assertNotIn('role="tablist"', res_section)
        self.assertNotIn('res-domain-tab', res_section)
        self.assertNotIn('res-proof-btn', res_section)
        self.assertNotIn('Click any card to expand', res_section)
        self.assertNotIn('Career Snapshot', res_section)
        self.assertNotIn('Core Capabilities', res_section)
        self.assertNotIn('\u2014', res_section)
        self.assertNotIn('&mdash;', res_section)
        self.assertNotIn('resume.js', html)

        for expected in (
            'AI/ML Engineer',
            'Download PDF',
            'href="/resume/pdf/"',
            'Skills',
            'Python, SQL',
            'Engineering Experience',
            'Independent AI/ML Engineering',
            'Enterprise Clinical Copilot',
            'https://github.com/DanHerman212/enterprise_clinical_copilot',
            'Career Break',
            'Family caregiving',
            'Enterprise Sales',
            'Training &amp; Certifications',
            'CITI Program',
            'danielmherman.com',
            'linkedin.com/in/danherman',
            'github.com/DanHerman212',
        ):
            self.assertIn(expected, res_section)
        for removed in ('Data Science Consulting', 'Prior Enterprise GTM', 'Technical Skills'):
            self.assertNotIn(removed, res_section)

    def test_resume_pdf_endpoint_serves_valid_pdf_and_tracks_human_download(self):
        FunnelEvent.objects.all().delete()

        # Bot requests still receive the PDF without generating telemetry rows.
        bot_resp = self.client.get('/resume/pdf/', HTTP_USER_AGENT='curl/8.4.0')
        self.assertEqual(bot_resp.status_code, 200)
        self.assertEqual(bot_resp['Content-Type'], 'application/pdf')
        self.assertIn('Dan_Herman_Resume.pdf', bot_resp['Content-Disposition'])
        self.assertIn('no-store', bot_resp['Cache-Control'].lower())
        pdf_bytes = b''.join(bot_resp.streaming_content)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))
        self.assertGreater(len(pdf_bytes), 10_000)
        self.assertEqual(FunnelEvent.objects.count(), 0)

        # Human GET records EVENT_RESUME_PRINT without recording a page_view.
        human_resp = self.client.get('/resume/pdf/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(human_resp.status_code, 200)
        b''.join(human_resp.streaming_content)
        self.assertEqual(FunnelEvent.objects.count(), 1)
        ev = FunnelEvent.objects.first()
        self.assertEqual(ev.event_type, FunnelEvent.EVENT_RESUME_PRINT)
        self.assertEqual(ev.path, '/resume/pdf/')

        # HEAD succeeds cleanly.
        head_resp = self.client.head('/resume/pdf/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(head_resp.status_code, 200)
        self.assertEqual(head_resp['Content-Type'], 'application/pdf')


class ArchitectureHubOverhaulTests(TestCase):
    """Track 3B: hero backdrop and Deep Dives removed; TB trace map and beat console wired."""

    def test_flagship_project_renders_tb_trace_without_backdrop_or_deep_dives(self):
        Project.objects.create(
            title='Enterprise Clinical Copilot',
            slug='enterprise-clinical-copilot',
            description='ECC',
            content='<h2>Overview</h2><p>x</p>',
            drilldown=True,
            is_active=True,
        )

        resp = self.client.get('/projects/enterprise-clinical-copilot/')
        self.assertEqual(resp.status_code, 200)

        self.assertNotContains(resp, 'arch-hero-backdrop')
        self.assertNotContains(resp, 'ecc_hero_backdrop')
        self.assertNotContains(resp, 'id="deep-dives"')
        self.assertNotContains(resp, 'arch-dive-tile')

        self.assertContains(resp, 'viewBox="0 0 820 648"')
        self.assertContains(resp, 'arch-stage-grid')
        self.assertContains(resp, 'id="arch-hub-data"')
        self.assertContains(resp, 'id="arch-beat-title"')
        self.assertContains(resp, 'id="arch-trace-btn"')

        for layer_idx in range(1, 13):
            self.assertContains(resp, f'data-layer="{layer_idx:02d}"')

        for edge_id in (
            'edge-01-02',
            'edge-02-03',
            'edge-03-04',
            'edge-03-05',
            'edge-03-08',
            'edge-05-06',
            'edge-05-07',
        ):
            self.assertContains(resp, f'id="{edge_id}"')

        for tether_idx in range(9, 13):
            self.assertContains(resp, f'id="tether-{tether_idx:02d}"')

        self.assertNotIn('serving_layers', resp.context)
        self.assertNotIn('governance_layers', resp.context)
        hub_payload = resp.context['arch_hub_payload']
        self.assertEqual(len(hub_payload['layers']), 12)
        self.assertEqual(len(hub_payload['traceSteps']), 8)

    def test_flagship_project_renders_eval_matrix_and_rubric_results(self):
        Project.objects.create(
            title='Enterprise Clinical Copilot',
            slug='enterprise-clinical-copilot',
            description='ECC',
            content='<h2>Overview</h2><p>x</p>',
            drilldown=True,
            is_active=True,
        )

        resp = self.client.get('/projects/enterprise-clinical-copilot/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')

        self.assertIn('id="evaluation-results"', html)
        for token in (
            '95.7%',
            '67 / 70',
            '0 / 210',
            '2.99 / 3.00',
            '2.82 / 3.00',
            'D5 &middot; 14/14',
            'https://github.com/DanHerman212/enterprise_clinical_copilot/blob/main/docs/EVALUATION.md',
            'https://github.com/DanHerman212/enterprise_clinical_copilot/blob/main/evaluation/rubric.md',
        ):
            self.assertIn(token, html)

        eval_section = html.split('id="evaluation-results"', 1)[1].split('</section>', 1)[0]
        self.assertIn('rel="noopener"', eval_section)
        self.assertNotIn('style=', eval_section)

    def test_retired_architecture_deep_dive_urls_return_404(self):
        Project.objects.create(
            title='Enterprise Clinical Copilot',
            slug='enterprise-clinical-copilot',
            description='ECC',
            content='<h2>Overview</h2><p>x</p>',
            drilldown=True,
            is_active=True,
        )
        retired_slugs = (
            'client-and-bff',
            'edge-and-front-door',
            'orchestrator',
            'model-runtime-and-gateway',
            'tools-and-grounding',
            'custom-ml-models',
            'data-and-indexes',
            'memory-and-session-state',
            'evaluation',
            'observability',
            'security-and-identity',
            'delivery-ci-cd',
        )
        for slug in retired_slugs:
            resp = self.client.get(f'/projects/enterprise-clinical-copilot/{slug}/')
            self.assertEqual(resp.status_code, 404, f'Expected 404 for retired layer URL: {slug}')

    def test_hamburger_menu_omits_home_section_links(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        nav_block = html.split('id="nav-dropdown-menu"', 1)[1].split('</nav>', 1)[0]
        self.assertNotIn('#bio', nav_block)
        self.assertNotIn('#projects', nav_block)
        self.assertIn('/projects/enterprise-clinical-copilot/', nav_block)
        self.assertIn('Resume', nav_block)
        self.assertIn('Live Demo', nav_block)





