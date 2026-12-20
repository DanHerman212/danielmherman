"""Tests for Google and GitHub Social OAuth onboarding, provisioning, and rate limiting."""

from __future__ import annotations

import base64
import hashlib
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import FunnelEvent
from demo.models import DemoQuota, Profile, SocialAccount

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
    'OAUTH_START_MAX_PER_WINDOW': 10,
    'OAUTH_START_WINDOW_SECONDS': 900,
    'DEMO_MAX_ACCOUNTS': 100,
    'DEMO_CREDIT_LIMIT': 20,
}


def _mock_json_response(status_code: int, payload):
    resp = Mock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


@override_settings(**OAUTH_TEST_SETTINGS)
class SocialOAuthTests(TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        FunnelEvent.objects.all().delete()

    def test_login_page_renders_oauth_buttons_only(self):
        resp = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Continue with Google')
        self.assertContains(resp, 'Continue with GitHub')
        self.assertNotContains(resp, 'Continue with Microsoft')
        self.assertContains(resp, '20 request credits')
        self.assertNotContains(resp, 'name="username"')
        self.assertNotContains(resp, 'name="password"')

    def test_homepage_and_navbar_render_entry_ctas(self):
        resp = self.client.get(reverse('home'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content.decode('utf-8').count('Try Live Demo'), 2)
        self.assertContains(
            resp,
            'Try Enterprise Clinical Copilot live agent system, with 20 request credits',
        )
        self.assertContains(resp, reverse('demo:landing'))
        self.assertNotContains(resp, 'Continue with Google')

    def test_oauth_start_generates_pkce_state_and_logs_telemetry(self):
        resp = self.client.post(
            reverse('oauth_start', args=['google']),
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='203.0.113.55',
        )
        self.assertEqual(resp.status_code, 302)
        parsed = urlparse(resp['Location'])
        self.assertEqual(parsed.netloc, 'accounts.google.com')
        qs = parse_qs(parsed.query)

        pending = self.client.session.get('oauth_pending')
        self.assertIsNotNone(pending)
        self.assertEqual(pending['provider'], 'google')
        self.assertEqual(qs['state'][0], pending['state'])
        self.assertEqual(qs['code_challenge_method'][0], 'S256')
        expected_challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(pending['code_verifier'].encode('ascii')).digest()
            )
            .rstrip(b'=')
            .decode('ascii')
        )
        self.assertEqual(qs['code_challenge'][0], expected_challenge)

        ev = FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).first()
        self.assertIsNotNone(ev)
        self.assertEqual(ev.metadata, {'provider': 'google', 'device': 'desktop'})

    @patch('demo.oauth.requests.get')
    @patch('demo.oauth.requests.post')
    def test_google_new_user_provisioning_and_returning_login(self, mock_post, mock_get):
        start_resp = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
        state = parse_qs(urlparse(start_resp['Location']).query)['state'][0]

        mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-g-1'})
        mock_get.return_value = _mock_json_response(200, {
            'sub': 'google-sub-123',
            'email': 'Dr.Alice@example.org',
            'email_verified': True,
            'name': 'Alice Mercer',
        })

        cb_resp = self.client.get(
            reverse('oauth_callback', args=['google']),
            {'code': 'auth-code-1', 'state': state},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(cb_resp.status_code, 302)
        self.assertEqual(cb_resp['Location'], reverse('demo:a2ui_console'))

        social = SocialAccount.objects.get(provider='google', provider_uid='google-sub-123')
        user = social.user
        self.assertEqual(user.email, 'dr.alice@example.org')
        self.assertFalse(user.has_usable_password())
        self.assertEqual(Profile.for_user(user).display_name, 'Alice Mercer')
        self.assertEqual(Profile.for_user(user).avatar_url, '')
        self.assertEqual(DemoQuota.remaining(user), 20)

        # Spend 3 credits, log out, and sign back in: same user, quota preserved
        DemoQuota.consume(user)
        DemoQuota.consume(user)
        DemoQuota.consume(user)
        self.client.logout()

        # Returning OAuth user still succeeds even when DEMO_MAX_ACCOUNTS cap is reached
        with override_settings(DEMO_MAX_ACCOUNTS=1):
            start2 = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
            state2 = parse_qs(urlparse(start2['Location']).query)['state'][0]
            mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-g-2'})
            mock_get.return_value = _mock_json_response(200, {
                'sub': 'google-sub-123',
                'email': 'dr.alice@example.org',
                'email_verified': True,
                'name': 'Alice Mercer, MD',
            })
            cb2 = self.client.get(
                reverse('oauth_callback', args=['google']),
                {'code': 'auth-code-2', 'state': state2},
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertEqual(cb2.status_code, 302)
            self.assertEqual(cb2['Location'], reverse('demo:a2ui_console'))

        self.assertEqual(SocialAccount.objects.count(), 1)
        self.assertEqual(DemoQuota.remaining(user), 17)
        user.refresh_from_db()
        self.assertEqual(Profile.for_user(user).display_name, 'Alice Mercer, MD')

    @patch('demo.oauth.requests.get')
    @patch('demo.oauth.requests.post')
    def test_global_account_cap_blocks_new_social_signup(self, mock_post, mock_get):
        User.objects.create_user('existing_non_staff', password='x')

        with override_settings(DEMO_MAX_ACCOUNTS=1):
            start_resp = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
            state = parse_qs(urlparse(start_resp['Location']).query)['state'][0]
            mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-cap'})
            mock_get.return_value = _mock_json_response(200, {
                'sub': 'google-new-blocked',
                'email': 'newbie@example.org',
                'email_verified': True,
                'name': 'Blocked User',
            })
            cb_resp = self.client.get(
                reverse('oauth_callback', args=['google']),
                {'code': 'cap-code', 'state': state},
                HTTP_USER_AGENT=HUMAN_UA,
                follow=True,
            )

        self.assertEqual(cb_resp.status_code, 200)
        self.assertContains(cb_resp, 'Self-service demo capacity has been reached.')
        self.assertFalse(SocialAccount.objects.filter(provider_uid='google-new-blocked').exists())
        self.assertEqual(User.objects.count(), 1)

    @patch('demo.oauth.requests.get')
    @patch('demo.oauth.requests.post')
    def test_state_mismatch_provider_error_and_unverified_google_email_rejected(self, mock_post, mock_get):
        start_resp = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
        state = parse_qs(urlparse(start_resp['Location']).query)['state'][0]

        # Bad state
        bad_state = self.client.get(
            reverse('oauth_callback', args=['google']),
            {'code': 'c1', 'state': 'wrong-state'},
            follow=True,
        )
        self.assertContains(bad_state, 'session expired or did not match')
        self.assertEqual(SocialAccount.objects.count(), 0)

        # Provider decline
        start2 = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
        declined = self.client.get(
            reverse('oauth_callback', args=['google']),
            {'error': 'access_denied', 'state': parse_qs(urlparse(start2['Location']).query)['state'][0]},
            follow=True,
        )
        self.assertContains(declined, 'sign-in was cancelled')
        self.assertEqual(SocialAccount.objects.count(), 0)

        # Unverified Google email
        start3 = self.client.post(reverse('oauth_start', args=['google']), HTTP_USER_AGENT=HUMAN_UA)
        state3 = parse_qs(urlparse(start3['Location']).query)['state'][0]
        mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-unverified'})
        mock_get.return_value = _mock_json_response(200, {
            'sub': 'unverified-1',
            'email': 'unverified@example.org',
            'email_verified': False,
        })
        unver = self.client.get(
            reverse('oauth_callback', args=['google']),
            {'code': 'c3', 'state': state3},
            follow=True,
        )
        self.assertContains(unver, 'verified Google email')
        self.assertEqual(SocialAccount.objects.count(), 0)
        self.assertNotEqual(state, '')

    def test_oauth_start_ip_throttling_and_unconfigured_provider(self):
        self.assertEqual(
            self.client.post(reverse('oauth_start', args=['microsoft'])).status_code,
            404,
        )

        with override_settings(OAUTH_START_MAX_PER_WINDOW=3):
            for _ in range(3):
                r = self.client.post(
                    reverse('oauth_start', args=['github']),
                    HTTP_X_FORWARDED_FOR='198.51.100.77',
                )
                self.assertEqual(r.status_code, 302)
            r_limited = self.client.post(
                reverse('oauth_start', args=['github']),
                HTTP_X_FORWARDED_FOR='198.51.100.77',
            )
            self.assertEqual(r_limited.status_code, 429)
            self.assertContains(r_limited, 'Too many sign-in attempts', status_code=429)

        with override_settings(OAUTH_GOOGLE_CLIENT_ID='', OAUTH_GOOGLE_CLIENT_SECRET=''):
            r_unconf = self.client.post(reverse('oauth_start', args=['google']), follow=True)
            self.assertEqual(r_unconf.status_code, 200)
            self.assertContains(r_unconf, 'Google sign-in is not configured in this environment yet.')

    def test_private_staff_password_login_works(self):
        User.objects.create_user('issued_user', password='strong-password-123')
        get_resp = self.client.get(reverse('staff_login'), HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'name="username"')
        self.assertNotContains(get_resp, 'Continue with Google')

        resp = self.client.post(
            reverse('staff_login'),
            {'username': 'issued_user', 'password': 'strong-password-123'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], reverse('demo:a2ui_console'))

    def test_github_oauth_start_pkce_state_and_no_oidc_prompt(self):
        resp = self.client.post(
            reverse('oauth_start', args=['github']),
            HTTP_USER_AGENT=HUMAN_UA,
            HTTP_X_FORWARDED_FOR='203.0.113.88',
        )
        self.assertEqual(resp.status_code, 302)
        parsed = urlparse(resp['Location'])
        self.assertEqual(parsed.netloc, 'github.com')
        qs = parse_qs(parsed.query)

        pending = self.client.session.get('oauth_pending')
        self.assertIsNotNone(pending)
        self.assertEqual(pending['provider'], 'github')
        self.assertEqual(qs['scope'], ['read:user user:email'])
        self.assertEqual(qs['code_challenge_method'], ['S256'])
        self.assertNotIn('prompt', qs)
        expected_challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(pending['code_verifier'].encode('ascii')).digest()
            )
            .rstrip(b'=')
            .decode('ascii')
        )
        self.assertEqual(qs['code_challenge'][0], expected_challenge)

        ev = FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).first()
        self.assertIsNotNone(ev)
        self.assertEqual(ev.metadata, {'provider': 'github', 'device': 'desktop'})

    @patch('demo.oauth.requests.get')
    @patch('demo.oauth.requests.post')
    def test_github_new_user_provisioning_private_email_fallback_and_returning_login(self, mock_post, mock_get):
        start_resp = self.client.post(reverse('oauth_start', args=['github']), HTTP_USER_AGENT=HUMAN_UA)
        state = parse_qs(urlparse(start_resp['Location']).query)['state'][0]

        mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-gh-1'})
        mock_get.side_effect = [
            _mock_json_response(200, {'id': 424242, 'login': 'octodoc', 'name': None, 'email': None}),
            _mock_json_response(200, [
                {'email': 'unverified@clinic.org', 'primary': False, 'verified': False},
                {'email': 'secondary@clinic.org', 'primary': False, 'verified': True},
                {'email': 'Primary@Clinic.org', 'primary': True, 'verified': True},
            ]),
        ]

        cb_resp = self.client.get(
            reverse('oauth_callback', args=['github']),
            {'code': 'gh-code-1', 'state': state},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(cb_resp.status_code, 302)
        self.assertEqual(cb_resp['Location'], reverse('demo:a2ui_console'))

        social = SocialAccount.objects.get(provider='github', provider_uid='424242')
        user = social.user
        self.assertEqual(social.email, 'primary@clinic.org')
        self.assertTrue(user.username.startswith('gh_'))
        self.assertEqual(Profile.for_user(user).display_name, 'octodoc')
        self.assertEqual(DemoQuota.remaining(user), 20)

        self.client.logout()
        with override_settings(DEMO_MAX_ACCOUNTS=1):
            start2 = self.client.post(reverse('oauth_start', args=['github']), HTTP_USER_AGENT=HUMAN_UA)
            state2 = parse_qs(urlparse(start2['Location']).query)['state'][0]
            mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-gh-2'})
            mock_get.side_effect = [
                _mock_json_response(200, {'id': 424242, 'login': 'octodoc', 'name': 'Octo Doc, MD', 'email': None}),
                _mock_json_response(200, [{'email': 'primary@clinic.org', 'primary': True, 'verified': True}]),
            ]
            cb2 = self.client.get(
                reverse('oauth_callback', args=['github']),
                {'code': 'gh-code-2', 'state': state2},
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertEqual(cb2.status_code, 302)
            self.assertEqual(cb2['Location'], reverse('demo:a2ui_console'))

        self.assertEqual(SocialAccount.objects.count(), 1)
        self.assertEqual(Profile.for_user(user).display_name, 'Octo Doc, MD')

    @patch('demo.oauth.requests.get')
    @patch('demo.oauth.requests.post')
    def test_github_unverified_email_rejected(self, mock_post, mock_get):
        start_resp = self.client.post(reverse('oauth_start', args=['github']), HTTP_USER_AGENT=HUMAN_UA)
        state = parse_qs(urlparse(start_resp['Location']).query)['state'][0]

        mock_post.return_value = _mock_json_response(200, {'access_token': 'tok-gh-unv'})
        mock_get.side_effect = [
            _mock_json_response(200, {'id': 989898, 'login': 'unvdoc', 'name': 'Unverified Doc'}),
            _mock_json_response(200, [{'email': 'unverified@clinic.org', 'primary': True, 'verified': False}]),
        ]

        resp = self.client.get(
            reverse('oauth_callback', args=['github']),
            {'code': 'gh-code-unv', 'state': state},
            HTTP_USER_AGENT=HUMAN_UA,
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'verified GitHub email')
        self.assertEqual(SocialAccount.objects.count(), 0)

    def test_github_button_hidden_when_unconfigured_outside_debug(self):
        with override_settings(DEBUG=False, OAUTH_GITHUB_CLIENT_ID='', OAUTH_GITHUB_CLIENT_SECRET=''):
            login_resp = self.client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
            self.assertEqual(login_resp.status_code, 200)
            self.assertNotContains(login_resp, 'Continue with GitHub')

            start_resp = self.client.post(reverse('oauth_start', args=['github']), follow=True)
            self.assertEqual(start_resp.status_code, 200)
            self.assertContains(start_resp, 'GitHub sign-in is not configured in this environment yet.')

    def test_mobile_oauth_device_and_desktop_only_gate_rendering(self):
        mobile_ua = (
            'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
            'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1'
        )
        start_resp = self.client.post(
            reverse('oauth_start', args=['google']),
            HTTP_USER_AGENT=mobile_ua,
        )
        self.assertEqual(start_resp.status_code, 302)
        ev = FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).first()
        self.assertIsNotNone(ev)
        self.assertEqual(ev.metadata, {'provider': 'google', 'device': 'mobile'})

        user = User.objects.create_user(username='gate_user', password='pw')
        for url, auth in ((reverse('login'), False), (reverse('demo:a2ui_console'), True)):
            if auth:
                self.client.force_login(user)
            else:
                self.client.logout()
            resp = self.client.get(url, HTTP_USER_AGENT=mobile_ua)
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode('utf-8')
            self.assertIn('id="cp-mobile-gate"', html)
            self.assertIn('Please use desktop for the live demo', html)
            self.assertIn('href="/#projects"', html)
            self.assertIn('href="/projects/enterprise-clinical-copilot/"', html)
            self.assertIn('id="cp-mobile-copy-link"', html)
            self.assertIn('mailto:', html)
            self.assertIn('id="cp-mobile-gate-continue"', html)
            self.assertIn('demo_mobile_gate', html)
            self.assertNotIn('onclick=', html)

    def test_oauth_start_rejects_get_enforces_csrf_and_updates_csp_form_action(self):
        from django.test import Client

        # GET requests (crawlers following <a href>) must return 405 and log 0 events.
        for provider in ('google', 'github'):
            get_resp = self.client.get(
                reverse('oauth_start', args=[provider]),
                HTTP_USER_AGENT=HUMAN_UA,
            )
            self.assertEqual(get_resp.status_code, 405)
        self.assertEqual(FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).count(), 0)

        # Login page renders CSRF-protected POST forms, no oauth hrefs, and CSP form-action allows providers.
        login_resp = self.client.get(f"{reverse('login')}?next=/demo/guide/", HTTP_USER_AGENT=HUMAN_UA)
        self.assertEqual(login_resp.status_code, 200)
        login_html = login_resp.content.decode('utf-8')
        self.assertIn('method="post"', login_html)
        self.assertIn('name="csrfmiddlewaretoken"', login_html)
        self.assertIn('name="next" value="/demo/guide/"', login_html)
        self.assertNotIn('href="/accounts/oauth/', login_html)
        csp = login_resp.headers.get('Content-Security-Policy', '')
        self.assertIn("form-action 'self' https://accounts.google.com https://github.com", csp)

        # POST without CSRF token returns 403 and logs 0 events.
        csrf_client = Client(enforce_csrf_checks=True)
        missing_csrf = csrf_client.post(
            reverse('oauth_start', args=['google']),
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(missing_csrf.status_code, 403)
        self.assertEqual(FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).count(), 0)

        # Valid CSRF-protected POST succeeds and preserves `next` in session.
        page_resp = csrf_client.get(reverse('login'), HTTP_USER_AGENT=HUMAN_UA)
        token = page_resp.cookies['csrftoken'].value
        valid_post = csrf_client.post(
            reverse('oauth_start', args=['google']),
            data={'csrfmiddlewaretoken': token, 'next': '/demo/guide/'},
            HTTP_USER_AGENT=HUMAN_UA,
        )
        self.assertEqual(valid_post.status_code, 302)
        self.assertEqual(urlparse(valid_post['Location']).netloc, 'accounts.google.com')
        self.assertEqual(csrf_client.session['oauth_pending']['next'], '/demo/guide/')
        self.assertEqual(FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).count(), 1)

    def test_oauth_start_skips_telemetry_for_excluded_owner_ip(self):
        from content.telemetry import hash_client_ip

        owner_ip = '203.0.113.200'
        owner_hash = hash_client_ip(owner_ip)
        with override_settings(TELEMETRY_EXCLUDED_IP_HASHES=frozenset({owner_hash})):
            resp = self.client.post(
                reverse('oauth_start', args=['google']),
                HTTP_USER_AGENT=HUMAN_UA,
                HTTP_X_FORWARDED_FOR=owner_ip,
            )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(urlparse(resp['Location']).netloc, 'accounts.google.com')
        self.assertEqual(FunnelEvent.objects.filter(event_type=FunnelEvent.EVENT_OAUTH_START).count(), 0)
