"""Tests for the first-visit User Guide onboarding callout on the demo console."""

from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from demo.models import Conversation, DemoPatient, Profile

STATIC_JS = Path(__file__).resolve().parents[2] / 'static' / 'js'


class GuideOnboardingCalloutTests(TestCase):
    """Visibility and persistence rules for the top-right menu onboarding callout."""

    def setUp(self):
        self.user = User.objects.create_user(username='clinician_new', password='pw')
        self.client.force_login(self.user)

    def test_new_user_with_zero_conversations_sees_callout(self):
        response = self.client.get(reverse('demo:a2ui_console'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="cp-guide-callout"')
        self.assertContains(response, 'id="cp-guide-callout-dismiss"')
        self.assertContains(response, 'id="cp-guide-callout-continue"')
        self.assertContains(response, f'href="{reverse("demo:guide")}"')
        self.assertContains(
            response,
            f'data-dismiss-url="{reverse("demo:dismiss_guide_onboarding")}"',
        )

    def test_user_with_existing_conversation_does_not_see_callout(self):
        patient = DemoPatient.objects.create(
            hadm_id=90009999,
            display_name='Patient Zero',
            age=64,
            sex=DemoPatient.Sex.FEMALE,
            summary='Synthetic test admission.',
            split_name='test',
        )
        Conversation.objects.create(user=self.user, patient=patient)

        response = self.client.get(reverse('demo:a2ui_console'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="cp-guide-callout"')

    def test_dismiss_endpoint_requires_login_and_post(self):
        url = reverse('demo:dismiss_guide_onboarding')

        self.client.logout()
        anon_resp = self.client.post(url)
        self.assertEqual(anon_resp.status_code, 302)

        self.client.force_login(self.user)
        get_resp = self.client.get(url)
        self.assertEqual(get_resp.status_code, 405)

    def test_dismiss_endpoint_persists_flag_and_hides_callout_on_next_visit(self):
        url = reverse('demo:dismiss_guide_onboarding')

        first = self.client.post(url)
        self.assertEqual(first.status_code, 204)
        self.assertTrue(Profile.for_user(self.user).guide_onboarding_dismissed)

        second = self.client.post(url)
        self.assertEqual(second.status_code, 204)

        console_resp = self.client.get(reverse('demo:a2ui_console'))
        self.assertEqual(console_resp.status_code, 200)
        self.assertNotContains(console_resp, 'id="cp-guide-callout"')

    def test_visiting_guide_directly_marks_onboarding_dismissed(self):
        guide_resp = self.client.get(reverse('demo:guide'))

        self.assertEqual(guide_resp.status_code, 200)
        self.assertTrue(Profile.for_user(self.user).guide_onboarding_dismissed)

        console_resp = self.client.get(reverse('demo:a2ui_console'))
        self.assertEqual(console_resp.status_code, 200)
        self.assertNotContains(console_resp, 'id="cp-guide-callout"')


class EmptyCanvasHintTests(TestCase):
    """Visibility and persistence rules for the empty-canvas quick-start hint."""

    def setUp(self):
        self.user = User.objects.create_user(username='clinician_hint', password='pw')
        self.client.force_login(self.user)

    def test_new_user_with_zero_conversations_sees_empty_canvas_hint(self):
        response = self.client.get(reverse('demo:a2ui_console'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="cp-empty-hint"')
        for token in ('>@<', '>/<', '/ehr', '/meds', '/labs', '/pubmed'):
            self.assertContains(response, token)
        self.assertNotContains(response, '/risk')

    def test_hint_persists_after_guide_callout_dismissal_until_first_conversation(self):
        dismiss_resp = self.client.post(reverse('demo:dismiss_guide_onboarding'))
        self.assertEqual(dismiss_resp.status_code, 204)

        response = self.client.get(reverse('demo:a2ui_console'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="cp-guide-callout"')
        self.assertContains(response, 'id="cp-empty-hint"')

    def test_user_with_existing_conversation_does_not_see_empty_canvas_hint(self):
        patient = DemoPatient.objects.create(
            hadm_id=90009998,
            display_name='Patient Hint',
            age=58,
            sex=DemoPatient.Sex.MALE,
            summary='Synthetic test admission.',
            split_name='test',
        )
        Conversation.objects.create(user=self.user, patient=patient)

        response = self.client.get(reverse('demo:a2ui_console'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="cp-empty-hint"')

    def test_canvas_script_hides_empty_hint_on_turn_creation(self):
        canvas_js = (STATIC_JS / 'copilot_canvas.js').read_text(encoding='utf-8')

        self.assertIn("getElementById('cp-empty-hint')", canvas_js)
        self.assertIn('function hideEmptyHint()', canvas_js)
        self.assertIn('hideEmptyHint();', canvas_js)
