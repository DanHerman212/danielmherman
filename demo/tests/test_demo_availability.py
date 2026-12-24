"""Tests for the DB-backed DemoConfig toggle controlling live-demo availability."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import FunnelEvent, Project
from demo.models import DemoConfig, DemoQuota

User = get_user_model()

HUMAN_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
)

OAUTH_TEST_SETTINGS = {
    'OAUTH_GOOGLE_CLIENT_ID': 'google-client-id',
    'OAUTH_GOOGLE_CLIENT_SECRET': 'google-client-secret',
    'OAUTH_GITHUB_CLIENT_ID': 'github-client-id',
    'OAUTH_GITHUB_CLIENT_SECRET': 'github-client-secret',
}


@override_settings(**OAUTH_TEST_SETTINGS)
class DemoAvailabilityTests(TestCase):
    def setUp(self):
        super().setUp()
        self.project, _ = Project.objects.update_or_create(
            slug='enterprise-clinical-copilot',
            defaults={
                'title': 'Enterprise Clinical Copilot',
                'description': 'Clinical decision support system',
                'is_active': True,
                'drilldown': True,
                'content': '<h2>Overview</h2><p>Content.</p>',
            },
        )
        self.user = User.objects.create_user(
            username='demo_user',
            email='demo@example.com',
            password='secure-test-password-123',
        )
        self.staff = User.objects.create_superuser(
            username='staff_admin',
            email='staff@example.com',
            password='secure-staff-password-123',
        )

    def test_default_enabled_without_db_row(self):
        self.assertFalse(DemoConfig.objects.exists())
        self.assertTrue(DemoConfig.is_demo_enabled())

        home = self.client.get(reverse('home'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(home.status_code, 200)
        self.assertEqual(home.content.decode('utf-8').count('Try Live Demo'), 2)
        self.assertContains(home, 'cc-demo-cta-strip')
        self.assertContains(home, 'Live Demo')
        self.assertContains(home, 'Direct Contact &amp; Demo Access')

        arch = self.client.get(f'/projects/{self.project.slug}/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(arch.status_code, 200)
        self.assertContains(arch, 'href="/demo/"')

        login = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(login.status_code, 200)
        self.assertContains(login, 'Continue with Google')
        self.assertContains(login, 'Continue with GitHub')
        self.assertContains(login, 'cp-mobile-gate')

    def test_paused_hides_entrypoints_and_renders_paused_login_page(self):
        custom_msg = 'The demo is paused for the holidays. Check back in January.'
        DemoConfig.objects.create(pk=1, demo_enabled=False, paused_message=custom_msg)

        home = self.client.get(reverse('home'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(home.status_code, 200)
        self.assertNotContains(home, 'Try Live Demo')
        self.assertNotContains(home, 'cc-demo-cta-strip')
        self.assertNotContains(home, 'href="/demo/"')
        self.assertContains(home, 'Direct Contact')
        self.assertNotContains(home, 'Direct Contact &amp; Demo Access')
        self.assertNotIn('public', home.headers.get('Cache-Control', '').lower())

        arch = self.client.get(f'/projects/{self.project.slug}/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(arch.status_code, 200)
        self.assertNotContains(arch, 'href="/demo/"')
        self.assertNotContains(arch, 'Try Live Demo')
        self.assertNotContains(arch, 'cc-dropdown-item-demo')

        login = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(login.status_code, 200)
        self.assertNotIn('public', login.headers.get('Cache-Control', '').lower())
        self.assertNotContains(login, 'Continue with Google')
        self.assertNotContains(login, 'Continue with GitHub')
        self.assertNotContains(login, 'cp-mobile-gate')
        self.assertNotContains(login, 'demo_mobile_gate.js')
        self.assertContains(login, DemoConfig.DEFAULT_PAUSED_TITLE)
        self.assertContains(login, custom_msg)

    def test_paused_blocks_oauth_login_and_demo_routes(self):
        DemoConfig.objects.create(pk=1, demo_enabled=False)
        FunnelEvent.objects.all().delete()

        # POST /accounts/login/ refuses authentication while paused
        login_post = self.client.post(
            reverse('login'),
            {'username': 'demo_user', 'password': 'secure-test-password-123'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertRedirects(login_post, reverse('login'))
        self.assertNotIn('_auth_user_id', self.client.session)

        # OAuth start & callback redirect back to login without recording telemetry
        for provider in ('google', 'github'):
            start = self.client.post(
                reverse('oauth_start', args=[provider]),
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertRedirects(start, reverse('login'))

            callback = self.client.get(
                reverse('oauth_callback', args=[provider]),
                {'code': 'dummy-code', 'state': 'dummy-state'},
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertRedirects(callback, reverse('login'))
        self.assertEqual(
            FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).count(),
            0,
        )

        # Anonymous /demo/ redirects to login
        anon_landing = self.client.get(reverse('demo:landing'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertRedirects(anon_landing, reverse('login'))

        # Authenticated session cannot access demo pages or spend credits on ask
        self.client.force_login(self.user)
        for route in ('demo:landing', 'demo:a2ui_console', 'demo:guide', 'demo:patients'):
            resp = self.client.get(reverse(route), HTTP_USER_AGENT=HUMAN_UA)
            self.assertRedirects(resp, reverse('login'))

        starting_credits = DemoQuota.remaining(self.user)
        ask_resp = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'question': 'Hello', 'hadm_id': 90000001}),
            content_type='application/json',
        )
        self.assertEqual(ask_resp.status_code, 503)
        self.assertEqual(ask_resp.json(), {'error': 'The live demo is currently paused.'})
        self.assertEqual(DemoQuota.remaining(self.user), starting_credits)

    def test_staff_login_remains_available_when_paused(self):
        DemoConfig.objects.create(pk=1, demo_enabled=False)

        get_resp = self.client.get(reverse('staff_login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(get_resp.status_code, 200)

        post_resp = self.client.post(
            reverse('staff_login'),
            {'username': 'staff_admin', 'password': 'secure-staff-password-123'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)

    def test_admin_singleton_redirect_and_toggle_round_trip(self):
        self.client.force_login(self.staff)

        changelist_url = reverse('admin:demo_democonfig_changelist')
        resp = self.client.get(changelist_url)
        change_url = reverse('admin:demo_democonfig_change', args=[1])
        self.assertRedirects(resp, change_url)
        self.assertEqual(DemoConfig.objects.count(), 1)

        # Toggle off via admin form
        off_resp = self.client.post(
            change_url,
            {
                'paused_title': 'Holiday Maintenance',
                'paused_message': 'Back after the holidays.',
            },
        )
        self.assertEqual(off_resp.status_code, 302)
        cfg = DemoConfig.objects.get(pk=1)
        self.assertFalse(cfg.demo_enabled)

        home_off = self.client.get(reverse('home'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertNotContains(home_off, 'Try Live Demo')
        login_off = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertContains(login_off, 'Holiday Maintenance')
        self.assertContains(login_off, 'Back after the holidays.')

        # Toggle back on via admin form
        on_resp = self.client.post(
            change_url,
            {
                'demo_enabled': 'on',
                'paused_title': 'Holiday Maintenance',
                'paused_message': 'Back after the holidays.',
            },
        )
        self.assertEqual(on_resp.status_code, 302)
        cfg.refresh_from_db()
        self.assertTrue(cfg.demo_enabled)

        home_on = self.client.get(reverse('home'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(home_on.content.decode('utf-8').count('Try Live Demo'), 2)
        arch_on = self.client.get(f'/projects/{self.project.slug}/', HTTP_USER_AGENT=HUMAN_UA)
        self.assertContains(arch_on, 'href="/demo/"')
        login_on = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertContains(login_on, 'Continue with Google')
        self.assertContains(login_on, 'Continue with GitHub')
