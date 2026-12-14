"""Tests for the demo BFF: auth, quota, and the agent proxy.

The agent itself is mocked throughout. Its behaviour is already covered by the
harness Tier 1 suite against the real deployed service; what needs proving here
is that Django refuses to call it when it should, and accounts correctly when
it does.
"""

import json
import os
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from demo.agent_client import AgentError, AgentRefused
from demo.conversations import MAX_REPLAYED_TURNS, replay_turns, turn_payloads
from demo.fixtures import AGENT_IMPORTABLE, AGENT_MISSING, SLASH_COMMANDS
from demo.models import Conversation, DemoPatient, DemoQuota, Turn
from demo.provisioning import (
    active_demo_account_count,
    can_provision_new_account,
    provision_demo_quota,
)

# A live agent reply shaped like the real /ask response: the agent composes
# the full presentation contract (a2ui, sources) and
# Django is a pass-through. The mock carries a minimal-but-real envelope so
# the view proves it forwards rather than recomposes.
A2UI_AGENT_REPLY = {
    'question': 'Assess the 30-day readmission risk for admission 90000015.',
    'answer': ('Estimated 30-day unplanned readmission risk is 0.1540 (15.4%), '
               'above the 0.12 operating threshold.^[1]'),
    'tool_calls': [
        {'name': 'predict_readmission',
         'args': {'hadm_id': 90000015},
         'response': {
             'hadm_id': 90000015, 'probability': 0.154016, 'threshold': 0.12,
             'decision': 1, 'model_version': 'readmission-final-x',
             'feature_source': 'synthetic',
             'top_factors': [
                 {'feature': 'oncology_flag', 'contribution': 0.2,
                  'direction': 'increases'}]}},
        {'name': 'rag_search',
         'args': {'hadm_id': 90000015, 'query': 'medications', 'top_k': 5},
         'response': {'hadm_id': 90000015, 'query': 'medications', 'returned': 1,
                      'passages': [
                          {'id': 'x_1', 'section': 'discharge_medications',
                           'text': 'Discharge Medications:\nwarfarin 4 mg QD',
                           'score': 0.2}]}},
    ],
    'a2ui': {
        'surface_id': 'risk-canvas',
        'audience': ['user'],
        'messages': [
            {'version': 'v0.9', 'createSurface': {
                'surfaceId': 'risk-canvas',
                'catalogId': 'https://example.com/catalogs/readmission-risk-v1.json'}},
            {'version': 'v0.9', 'updateComponents': {
                'surfaceId': 'risk-canvas',
                'components': [
                    {'id': 'root', 'component': 'Column',
                     'children': ['narrative', 'risk']},
                    {'id': 'narrative', 'component': 'CitedNarrative',
                     'text': ('Estimated 30-day unplanned readmission risk is '
                              '0.1540 (15.4%), above the 0.12 operating '
                              'threshold.^[1]'),
                     'citations': [
                         {'index': 1, 'source': 'Discharge note',
                          'title': 'Discharge medications',
                          'excerpt': 'warfarin 4 mg QD'}]},
                    {'id': 'risk', 'component': 'RiskInfluencers',
                     'decision': 1, 'probability': 0.154016, 'threshold': 0.12,
                     'factors': [
                         {'label': 'Oncology Flag', 'contribution': 0.2,
                          'direction': 'increases'}]},
                ]}},
        ],
        'renders_prose': True,
        'fallback_text': 'Admission 90000015: 15.4% 30-day readmission probability.',
    },
    'sources': [{'cite': 1, 'section': 'discharge_medications',
                 'text': 'warfarin 4 mg QD', 'query': 'medications'}],
}


class DemoAuthTests(TestCase):
    def test_guide_requires_login(self):
        response = self.client.get(reverse('demo:guide'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])

    def test_guide_renders_journeys_for_logged_in_user(self):
        user = User.objects.create_user(username='dr', password='x')
        DemoPatient.objects.create(
            hadm_id=90000005, display_name='Alan Marchetti', age=62, sex='M',
            summary='62M · elective admission · 3-day stay · discharged to home',
            split_name='test',
        )
        self.client.force_login(user)
        # Plain storage: rendering console-derived templates needs no
        # collected-manifest entry (the site uses CompressedManifest storage).
        with override_settings(STORAGES={
            **settings.STORAGES,
            'staticfiles': {
                'BACKEND': 'django.contrib.staticfiles.storage.'
                           'StaticFilesStorage'},
        }):
            response = self.client.get(reverse('demo:guide'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for heading in (
            'Inside the Clinician Canvas',
            'Evaluating High-Stakes Clinical Outputs',
            'How Request Credits Work',
            'Synthetic Cohort',
        ):
            self.assertIn(heading, body)
        self.assertIn(reverse('demo:patients'), body)
        self.assertIn(f'action="{reverse("logout")}"', body)
        for img in (
            'images/guide/clinician_canvas.jpg',
            'images/guide/carousel_slide1_risk.jpg',
            'images/guide/carousel_slide2_dual_rag.jpg',
            'images/guide/carousel_slide3_labs.jpg',
        ):
            self.assertIn(img, body)

    def test_patient_directory_requires_login(self):
        response = self.client.get(reverse('demo:patients'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])

    def test_patient_directory_lists_starters_and_cohort_for_logged_in_user(self):
        user = User.objects.create_user(username='dr', password='x')
        DemoPatient.objects.create(
            hadm_id=90000005, display_name='Alan Marchetti', age=62, sex='M',
            summary='62M · elective admission · 3-day stay · discharged to home',
            split_name='test',
        )
        DemoPatient.objects.create(
            hadm_id=90000011, display_name='Brittany Sokolov', age=26, sex='F',
            summary='26F · elective admission · 3-day stay · discharged to home',
            split_name='test',
        )
        self.client.force_login(user)
        with override_settings(STORAGES={
            **settings.STORAGES,
            'staticfiles': {
                'BACKEND': 'django.contrib.staticfiles.storage.'
                           'StaticFilesStorage'},
        }):
            response = self.client.get(reverse('demo:patients'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('Alan Marchetti', body)
        self.assertIn('Brittany Sokolov', body)
        self.assertIn('?patient=90000005', body)
        self.assertIn('?patient=90000011', body)
        self.assertIn('<th class="dir-col-id">ID</th>', body)
        self.assertNotIn('Open in Copilot', body)

    def test_no_signup_route_exists(self):
        """Accounts are issued. A signup URL would quietly undo that."""
        from django.urls import NoReverseMatch
        with self.assertRaises(NoReverseMatch):
            reverse('signup')


class QuotaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')

    def test_consume_stops_at_the_limit(self):
        DemoQuota.objects.create(user=self.user, daily_limit=3)
        self.assertEqual([DemoQuota.consume(self.user) for _ in range(4)],
                         [True, True, True, False])
        self.assertEqual(DemoQuota.remaining(self.user), 0)

    def test_counter_does_not_reset_on_a_new_day(self):
        quota = DemoQuota.objects.create(user=self.user, daily_limit=2, used=2)
        quota.period_start = timezone.localdate() - timedelta(days=1)
        quota.save(update_fields=['period_start'])

        self.assertFalse(DemoQuota.consume(self.user))
        quota.refresh_from_db()
        self.assertEqual(quota.used, 2)
        self.assertEqual(DemoQuota.remaining(self.user), 0)

    def test_remaining_does_not_reset_on_a_new_day(self):
        quota = DemoQuota.objects.create(user=self.user, daily_limit=5, used=5)
        quota.period_start = timezone.localdate() - timedelta(days=1)
        quota.save(update_fields=['period_start'])
        self.assertEqual(DemoQuota.remaining(self.user), 0)

    def test_refund_returns_a_credit(self):
        DemoQuota.objects.create(user=self.user, daily_limit=2)
        claimed = DemoQuota.consume(self.user)
        DemoQuota.refund(self.user, claimed)
        self.assertEqual(DemoQuota.remaining(self.user), 2)

    def test_refund_cannot_go_negative(self):
        DemoQuota.objects.create(user=self.user, daily_limit=2)
        DemoQuota.refund(self.user, True)
        DemoQuota.refund(self.user, True)
        self.assertEqual(DemoQuota.objects.get(user=self.user).used, 0)

    def test_refund_is_noop_when_not_claimed(self):
        """A follow-up turn never spent a credit, so refund(claimed=False) is a no-op."""
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        DemoQuota.consume(self.user)  # used=1
        DemoQuota.refund(self.user, False)
        self.assertEqual(DemoQuota.objects.get(user=self.user).used, 1)

    @override_settings(DEMO_REFUND_CAP=2)
    def test_billed_refunds_are_capped(self):
        """Refunds for failures that still bought model spend stop at the cap,
        or a request engineered to always fail downstream loops the quota
        into unmetered spend (S1-09)."""
        DemoQuota.objects.create(user=self.user, daily_limit=10)
        for _ in range(3):
            claimed = DemoQuota.consume(self.user)
            DemoQuota.refund(self.user, claimed)  # spent=True default
        self.assertEqual(DemoQuota.objects.get(user=self.user).used, 1)
        self.assertEqual(DemoQuota.remaining(self.user), 9)

    @override_settings(DEMO_REFUND_CAP=0)
    def test_zero_spend_refunds_bypass_the_cap(self):
        """Pre-dispatch failures (connection refused, busy) provably billed
        nothing and refund freely."""
        DemoQuota.objects.create(user=self.user, daily_limit=10)
        claimed = DemoQuota.consume(self.user)
        DemoQuota.refund(self.user, claimed, spent=False)
        self.assertEqual(DemoQuota.remaining(self.user), 10)

    def test_consume_creates_a_quota_on_first_use_with_default_20(self):
        self.assertTrue(DemoQuota.consume(self.user))
        quota = DemoQuota.objects.get(user=self.user)
        self.assertEqual(quota.daily_limit, 20)
        self.assertEqual(DemoQuota.remaining(self.user), 19)

    def test_provision_demo_quota_initializes_default_20_credits(self):
        quota = provision_demo_quota(self.user)
        self.assertEqual(quota.daily_limit, 20)
        self.assertEqual(quota.used, 0)
        self.assertEqual(DemoQuota.remaining(self.user), 20)

    @override_settings(DEMO_MAX_ACCOUNTS=2)
    def test_can_provision_new_account_enforces_account_cap_ignoring_staff(self):
        User.objects.create_user('staff_user', password='x', is_staff=True)
        self.assertEqual(active_demo_account_count(), 1)  # only self.user
        self.assertTrue(can_provision_new_account())
        User.objects.create_user('demo2', password='x')
        self.assertEqual(active_demo_account_count(), 2)
        self.assertFalse(can_provision_new_account())


@override_settings(DEMO_FIXTURE_MODE=True)
class A2uiFixtureContractTests(TestCase):
    """Fixture mode must emit the agent's full presentation contract.

    The canvas/citation unit tests moved to the agent repo
    (tests/agent/test_a2ui.py, test_citations.py) with the logic itself; what
    needs proving HERE is only that fixture mode returns the same contract the
    live agent returns, so the browser cannot tell the difference.
    """

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)

    @skipUnless(AGENT_IMPORTABLE, AGENT_MISSING)
    def test_a2ui_ask_returns_the_full_contract_from_fixture(self):
        """`/ehr` is the fixture turn that carries a canvas: summary sections, the
        estimate, and the entries the console draws them from. It is also the only
        remaining command that requests `predict_readmission`, which is why the surface
        assertions below look the way they did when `/risk` was one of the chips."""
        response = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'hadm_id': 90000015, 'chip': 'summarize'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        # The canvas comes pre-composed by the agent's own composer.
        self.assertEqual(
            body['a2ui']['messages'][0]['createSurface']['surfaceId'],
            'risk-canvas')
        comps = body['a2ui']['messages'][1]['updateComponents']['components']
        types = {c['component'] for c in comps}
        self.assertIn('RiskInfluencers', types)
        # The prose and its citations travel inside the surface now, and the card that
        # restated the same evidence is retired (UX ruling 2026-10-13).
        self.assertIn('CitedNarrative', types)
        self.assertNotIn('SourceCard', types)
        # Resolved sources are attached by the agent, not recomposed here.
        self.assertIn('sources', body)
        self.assertIsInstance(body['sources'], list)
        # Fixture honesty markers survive.
        self.assertEqual(body['source'], 'fixture')
        self.assertIn('remaining', body)

    @skipUnless(AGENT_IMPORTABLE, AGENT_MISSING)
    def test_fixture_mode_answers_the_literature_chip_from_captured_records(self):
        """`/pubmed` left FIXTURE_UNAVAILABLE_CHIPS when its records were captured.

        4B needs the Literature Risk Matrix to be demonstrable offline, and a demo that
        depends on NCBI being reachable — and on nobody else having hit the rate limit
        from the same address — is a demo that fails on stage. The records are real
        PubMed records, captured once by the agent repository's
        scripts/demo/capture_synthetic_literature_fixtures.py. The honesty marker is the
        `source` field and the note, not a refusal.
        """
        response = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'hadm_id': 90000023, 'chip': 'literature'}),
            content_type='application/json',
        )
        body = response.json()

        self.assertNotIn('error', body)
        self.assertEqual(body['source'], 'fixture')
        # The records the answer rests on, passed through whole.
        self.assertEqual(body['literature']['returned'], 10)
        self.assertEqual(len(body['literature']['articles']), 10)
        self.assertTrue(body['literature']['articles'][0]['pmid'])

        # A literature turn swaps the risk widgets for the records rather than showing
        # both: the question was about published evidence, not about this patient.
        #
        # And it no longer draws a second copy of them (Phase F, 2026-10-26). The records
        # are citations now — a numbered pill in the prose, a hover card, and a row in the
        # turn's references list — so a boxed list under the narrative was the same ten
        # papers told twice, in two different shapes.
        comps = body['a2ui']['messages'][1]['updateComponents']['components']
        types = {c['component'] for c in comps}
        self.assertNotIn('LiteratureList', types)
        self.assertNotIn('RiskInfluencers', types)

        # The citations the reader can open, which is what replaced that list.
        self.assertTrue(body['references'], 'the turn published no references')
        self.assertEqual(body['references'][0]['pmid'],
                         body['literature']['articles'][0]['pmid'])
        self.assertIn('PMID', body['references'][0]['subtitle'])
        self.assertEqual(
            [source['kind'] for source in body['sources'] if source.get('kind')],
            ['Literature'] * len(body['literature']['articles']))

        # The comparative matrix needs a condition, and a condition needs a chart. This
        # fixture turn is `/pubmed` on its own — the search and the risk call, no note —
        # so there is nothing to resolve a phenotype from and no table: a cohort table
        # asserts what the patient has, and this turn never established it. (Live, a
        # `/pubmed` chip clicked in a thread that has read the chart does draw the table,
        # because the discharge diagnosis is in the replay. Architect ruling 3, Phase E.)
        self.assertNotIn('ComparativeRiskMatrix', types)

    @skipUnless(AGENT_IMPORTABLE, AGENT_MISSING)
    def test_fixture_mode_never_invents_a_literature_synthesis(self):
        """With no capture for the query, the answer states the absence.

        The rule the refusal used to enforce has not gone away, it moved. Fixture mode
        may now answer a literature chip, but it may never compose prose about abstracts
        that nothing read — the live path's synthesis is written by a model reading the
        records, and there is no model here. An empty result is a real answer and is
        reported as one.
        """
        from unittest.mock import patch

        with patch('demo.fixtures._captured_literature', return_value={}):
            response = self.client.post(
                reverse('demo:a2ui_ask'),
                data=json.dumps({'hadm_id': 90000017, 'chip': 'literature'}),
                content_type='application/json',
            )
        body = response.json()

        self.assertNotIn('error', body)
        self.assertEqual(
            body['answer'],
            'The literature search returned no records for this question.')


class FeedbackEndpointTests(TestCase):
    """How a clinician rated a turn: telemetry, and it must never fail the reader.

    There is no table behind it, so what these tests hold is the contract rather than
    the storage: 204 with no body in every case, and a log line that a later evals pass
    can join to a stored turn. The refusals are for the two things an unauthenticated
    GET is, and nothing else is refused — a reader has already moved on by the time we
    would be telling them their thumbs-up was malformed.
    """

    def setUp(self):
        self.user = User.objects.create_user('rater', password='x')
        self.client.force_login(self.user)
        self.url = reverse('demo:feedback')

    def _rate(self, payload):
        return self.client.post(self.url, data=json.dumps(payload),
                                content_type='application/json')

    def test_a_rating_is_logged_and_answered_with_no_body(self):
        with self.assertLogs('demo.views', level='INFO') as captured:
            response = self._rate({'turn_id': 'c1:1', 'score': 1, 'timestamp': 123})

        self.assertEqual(response.status_code, 204)
        self.assertFalse(response.content)
        joined = ' '.join(captured.output)
        self.assertIn('c1:1', joined)
        self.assertIn('+1', joined)

    def test_a_negative_rating_is_logged_as_negative(self):
        with self.assertLogs('demo.views', level='INFO') as captured:
            self._rate({'turn_id': 'c1:2', 'score': -1, 'timestamp': 1})

        self.assertIn('-1', ' '.join(captured.output))

    def test_an_unreadable_score_is_accepted_and_ignored(self):
        """Accepted, not refused. The reader has moved on; a 400 helps nobody.

        `True` is in the list because `bool` is an `int` in Python, so a naive check
        would have recorded it as a rating of +1.
        """
        for bad in ('yes', 0, 7, True, None, 1.0):
            with self.subTest(score=bad):
                with self.assertLogs('demo.views', level='INFO') as captured:
                    response = self._rate({'turn_id': 'c1:3', 'score': bad})

                self.assertEqual(response.status_code, 204)
                self.assertIn('ignored', ' '.join(captured.output))

    def test_a_malformed_body_is_not_an_error(self):
        with self.assertLogs('demo.views', level='INFO'):
            response = self.client.post(self.url, data='not json',
                                        content_type='application/json')

        self.assertEqual(response.status_code, 204)

    def test_a_get_is_refused(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_an_anonymous_rating_is_refused(self):
        self.client.logout()

        response = self._rate({'turn_id': 'x', 'score': 1})

        self.assertEqual(response.status_code, 302)


class FeedbackTraceScoreTests(TestCase):
    """A rating reaches the trace it is about.

    The endpoint answers 204 whatever happens, so these tests hold the wiring rather
    than the response: which stored turn a rating is matched to, and that a turn with
    nothing behind it is skipped rather than scored against its neighbour.
    """

    def setUp(self):
        self.user = User.objects.create_user('scorer', password='x')
        self.client.force_login(self.user)
        self.patient = DemoPatient.objects.create(
            hadm_id=90000077, display_name='Score Patient', age=60,
            sex='F', summary='60F', split_name='test',
        )
        self.conversation = Conversation.objects.create(
            user=self.user, patient=self.patient)
        self.url = reverse('demo:feedback')

    def _answered(self, ordinal, trace):
        """One stored turn: the user row and the agent row `record_answer` writes.

        Returns the agent row, because that is the identity a rating names.
        """
        Turn.objects.create(conversation=self.conversation, ordinal=ordinal,
                            role=Turn.Role.USER, question='q')
        return Turn.objects.create(
            conversation=self.conversation, ordinal=ordinal + 1,
            role=Turn.Role.AGENT, answer='a', langfuse_trace_id=trace,
        )

    def _rate(self, turn_id, score):
        return self.client.post(self.url,
                                data=json.dumps({'turn_id': turn_id, 'score': score}),
                                content_type='application/json')

    def test_a_rating_lands_on_the_trace_of_the_turn_it_names(self):
        self._answered(1, 'trace-first')
        second = self._answered(3, 'trace-second')

        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            response = self._rate(str(second.pk), -1)

        self.assertEqual(response.status_code, 204)
        scored.assert_called_once_with('trace-second', -1)

    def test_a_rating_after_a_reload_scores_the_turn_on_screen(self):
        """The defect, as a test: a reloaded thread used to rate its first answer.

        The console composed `turn_id` from a page-local counter, so the first turn it
        drew after a reload was always `:1` whatever the reader was looking at. Here the
        identity comes from the payload the restore path sends — the stored row's own
        key — so a rating on the last restored turn reaches the last turn's trace.
        """
        self._answered(1, 'trace-first')
        self._answered(3, 'trace-second')
        self._answered(5, 'trace-third')

        restored = turn_payloads(self.conversation)

        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            self._rate(str(restored[-1]['turn_id']), 1)

        scored.assert_called_once_with('trace-third', 1)

    def test_a_rating_naming_a_question_row_is_ignored(self):
        """Only an answer has a trace. A half-turn is two rows and one identity."""
        self._answered(1, 'trace-first')
        asked = self.conversation.turns.get(role=Turn.Role.USER)

        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            self._rate(str(asked.pk), 1)

        scored.assert_not_called()

    def test_a_rating_naming_another_readers_turn_is_ignored(self):
        """A score is written into a shared Langfuse project, so the lookup is scoped.

        Nothing in the console can produce this: the ids only ever travel to the reader
        whose turn they are. A hand-written request can, and a rating is not worth an
        authorisation hole.
        """
        other = User.objects.create_user('someone-else', password='x')
        theirs = Conversation.objects.create(user=other, patient=self.patient)
        Turn.objects.create(conversation=theirs, ordinal=1, role=Turn.Role.USER,
                            question='q')
        turn = Turn.objects.create(conversation=theirs, ordinal=2,
                                   role=Turn.Role.AGENT, answer='a',
                                   langfuse_trace_id='trace-theirs')

        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            self._rate(str(turn.pk), 1)

        scored.assert_not_called()

    def test_a_turn_that_was_not_traced_is_not_scored(self):
        untraced = self._answered(1, '')

        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            self._rate(str(untraced.pk), 1)

        scored.assert_not_called()

    def test_a_rating_for_a_turn_that_was_never_stored_is_skipped(self):
        """The old counter's names, and a row that does not exist.

        `unsaved:1` is what the console sent before the conversation id had arrived; a
        bare ordinal is what it sent afterwards. Neither is a row id, and both used to
        be interpreted as one.
        """
        with patch('demo.langfuse_scores.score', return_value=True) as scored:
            self._rate('unsaved:1', 1)
            self._rate('1', 1)

        scored.assert_not_called()

    def test_an_unconfigured_service_says_so_rather_than_failing_silently(self):
        """The production failure of 2026-10-30: a working turn, a dropped rating.

        The site service was deployed without the three Langfuse variables, so `score()`
        returned False before its `try` and logged nothing — the same 204 a successful
        rating returns, with no warning anywhere to say the feature was off. It now says
        which variables are missing, by name, because the fix is always that list.
        """
        turn = self._answered(1, 'trace-first')

        with patch.dict(os.environ, {'LANGFUSE_HOST': '', 'LANGFUSE_PUBLIC_KEY': '',
                                     'LANGFUSE_SECRET_KEY': ''}):
            with self.assertLogs('demo.langfuse_scores', level='WARNING') as captured:
                self._rate(str(turn.pk), 1)

        message = ' '.join(captured.output)
        self.assertIn('LANGFUSE_HOST', message)
        self.assertIn('LANGFUSE_SECRET_KEY', message)

    def test_a_score_that_could_not_be_recorded_still_answers_204(self):
        turn = self._answered(1, 'trace-first')

        with patch('demo.langfuse_scores.score', return_value=False):
            response = self._rate(str(turn.pk), 1)

        self.assertEqual(response.status_code, 204)

    def test_a_thumb_down_is_sent_as_minus_one_rather_than_zero(self):
        """A BOOLEAN 0 is indistinguishable from no rating in the scored table.

        The first version sent `dataType: BOOLEAN` with 1/0, so a negative rating
        arrived as zero and the reader could not tell it apart from an unrated
        trace — which defeats the purpose of scoring at all. Reported from the
        Langfuse UI on 2026-10-17.
        """
        from demo import langfuse_scores

        env = {'LANGFUSE_HOST': 'https://lf.example.invalid',
               'LANGFUSE_PUBLIC_KEY': 'pk', 'LANGFUSE_SECRET_KEY': 'sk'}
        with patch.dict(os.environ, env), \
                patch('demo.langfuse_scores.requests.post') as post:
            post.return_value.status_code = 200
            self.assertTrue(langfuse_scores.score('trace-abc', -1))
            self.assertTrue(langfuse_scores.score('trace-abc', 1))

        first, second = (call.kwargs['json'] for call in post.call_args_list)
        self.assertEqual(first['value'], -1)
        self.assertEqual(first['dataType'], 'NUMERIC')
        self.assertEqual(first['comment'], 'not helpful')
        self.assertEqual(second['value'], 1)
        self.assertEqual(second['comment'], 'helpful')
        # One id per trace, so rating twice replaces rather than appends.
        self.assertEqual(first['id'], 'user-feedback-trace-abc')
        self.assertEqual(second['id'], first['id'])


class ConversationStoreTests(TestCase):
    """The conversation store enforces the policy, not just the schema."""

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.patient = DemoPatient.objects.create(
            hadm_id=90000017, display_name='Eugene Sokolov', age=83,
            sex='M', summary='83M', split_name='test',
        )
        self.other = DemoPatient.objects.create(
            hadm_id=90000018, display_name='Other Patient', age=70,
            sex='F', summary='70F', split_name='test',
        )

    def _conversation(self, patient=None):
        return Conversation.objects.create(
            user=self.user, patient=patient or self.patient)

    def test_the_retention_window_is_set_at_creation(self):
        conversation = self._conversation()

        expected = conversation.created_at + timedelta(
            hours=settings.DEMO_CONVERSATION_TTL_HOURS)
        self.assertEqual(conversation.expires_at, expected)
        self.assertFalse(conversation.is_expired)

    # --- the replay window (Phase 6 Step B, 2026-10-27) -------------------
    #
    # `replay_turns` windows a conversation down to what the agent accepts, and
    # the window is not "the most recent N": it keeps the FIRST turn as well,
    # because that is the question that established what is being asked about
    # this patient. The rule lived only in the function's docstring, and it runs
    # on every thread past turn 6 — the ordinary case for the demo's multi-turn
    # traces.

    def _answered(self, conversation, count):
        """`count` question/answer pairs, numbered as `record_answer` writes them."""
        for index in range(count):
            ordinal = index * 2 + 1
            Turn.objects.create(conversation=conversation, ordinal=ordinal,
                                role=Turn.Role.USER, question=f'question {index}')
            Turn.objects.create(conversation=conversation, ordinal=ordinal + 1,
                                role=Turn.Role.AGENT, answer=f'answer {index}')

    def test_a_short_conversation_replays_every_turn_in_order(self):
        conversation = self._conversation()
        self._answered(conversation, 3)

        replayed = replay_turns(conversation)

        self.assertEqual([turn['question'] for turn in replayed],
                         ['question 0', 'question 1', 'question 2'])

    def test_a_long_conversation_replays_the_anchor_and_the_recent_turns(self):
        """The anchor is load-bearing: a window of recent turns alone would let the
        agent reason about the patient from the last few exchanges only."""
        conversation = self._conversation()
        self._answered(conversation, 10)

        replayed = replay_turns(conversation)

        self.assertEqual(len(replayed), MAX_REPLAYED_TURNS)
        self.assertEqual(replayed[0]['question'], 'question 0', 'the anchor is gone')
        self.assertEqual([turn['question'] for turn in replayed[1:]],
                         [f'question {index}' for index in range(5, 10)])

    def test_the_replay_never_exceeds_what_the_agent_accepts(self):
        """One more than the bound would be a `413 too_many_turns` for every thread
        past this point, so the bound is asserted directly rather than implied."""
        conversation = self._conversation()
        self._answered(conversation, 25)

        replayed = replay_turns(conversation)

        self.assertLessEqual(len(replayed), MAX_REPLAYED_TURNS)
        self.assertTrue(replay_turns(None) == [])

    def test_an_expired_conversation_reports_itself_as_expired(self):
        conversation = self._conversation()
        Conversation.objects.filter(pk=conversation.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1))

        self.assertTrue(Conversation.objects.get(pk=conversation.pk).is_expired)

    def test_the_patient_is_pinned(self):
        """A conversation that could move between patients would let a
        follow-up be answered about the wrong person."""
        conversation = self._conversation()
        conversation.patient = self.other

        with self.assertRaises(ValueError):
            conversation.save()
        self.assertEqual(
            Conversation.objects.get(pk=conversation.pk).patient_id,
            self.patient.pk)

    def test_capacity_stops_at_the_ceiling(self):
        conversation = self._conversation()
        self.assertTrue(conversation.has_capacity)

        Conversation.objects.filter(pk=conversation.pk).update(
            turn_count=settings.DEMO_CONVERSATION_TURN_CEILING)

        self.assertFalse(
            Conversation.objects.get(pk=conversation.pk).has_capacity)

    def test_a_turn_records_identity_rather_than_passage_text(self):
        conversation = self._conversation()
        turn = Turn.objects.create(
            conversation=conversation, ordinal=1, role=Turn.Role.AGENT,
            question='Why was this patient flagged?', answer='She was flagged…',
            model='gemini-3.1-flash-lite', code_revision='abc1234',
            citations=[{'cite': 1, 'section': 'hospital_course',
                        'query': 'why flagged'}],
            tool_calls=[
                {'name': 'predict_readmission', 'args': {'hadm_id': 90000017},
                 'payload': {'probability': 0.31}},
            ],
        )

        stored = Turn.objects.get(pk=turn.pk)
        self.assertEqual(stored.citations[0]['section'], 'hospital_course')
        self.assertNotIn('text', stored.citations[0])

    def test_two_turns_cannot_share_an_ordinal(self):
        conversation = self._conversation()
        Turn.objects.create(conversation=conversation, ordinal=1,
                            role=Turn.Role.USER, question='First?')

        with self.assertRaises(IntegrityError):
            Turn.objects.create(conversation=conversation, ordinal=1,
                                role=Turn.Role.USER, question='Again?')


# Plain storage: this class renders console-derived templates, which reference
# static files by URL. The manifest is a build artifact, so resolving through it
# makes the test fail on a checkout that has not run collectstatic.
@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class StaffConsoleTraceLinkTests(TestCase):
    """The staff console is where a stored turn is read, so it is where the
    pointer has to work.

    Tested through the admin page rather than by calling the inline method: the
    method can be correct and still never appear, because a field missing from
    the inline's `fields` renders nothing at all and no unit test of the method
    would notice. What is asserted here is what an operator would see.
    """

    TRACE_ID = 'a84f7e9903ab13d86b6ee075f2a91f60'
    UI = 'https://observability.example.test'

    def setUp(self):
        self.staff = User.objects.create_user(
            'staff', password='x', is_staff=True, is_superuser=True)
        self.user = User.objects.create_user('demo', password='x')
        self.patient = DemoPatient.objects.create(
            hadm_id=90000017, display_name='Eugene Sokolov', age=83,
            sex='M', summary='83M', split_name='test',
        )
        self.conversation = Conversation.objects.create(
            user=self.user, patient=self.patient)
        self.client.force_login(self.staff)

    def _turn(self, trace_id):
        return Turn.objects.create(
            conversation=self.conversation, ordinal=1, role=Turn.Role.AGENT,
            question='Assess the 30-day readmission risk.',
            answer='Estimated risk is 0.31.', code_revision='abc1234',
            langfuse_trace_id=trace_id,
        )

    def _page(self):
        return self.client.get(reverse(
            'admin:demo_conversation_change', args=[self.conversation.pk]))

    @override_settings(LANGFUSE_UI_URL=UI)
    def test_a_stored_trace_id_is_a_working_link(self):
        self._turn(self.TRACE_ID)

        response = self._page()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'{self.UI}/trace/{self.TRACE_ID}')

    @override_settings(LANGFUSE_UI_URL=UI)
    def test_a_turn_answered_with_tracing_off_shows_no_link(self):
        """Every turn has a row, and most have no trace to point at. A dead link
        in a conversation reads as an absent record, so the empty case has to
        render as nothing rather than as a link to nowhere."""
        self._turn('')

        response = self._page()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, f'{self.UI}/trace/')

    @override_settings(LANGFUSE_UI_URL='')
    def test_no_configured_ui_means_no_link(self):
        """The setting is what keeps the domain out of the code: with it unset
        the console shows the record and no address for it."""
        self._turn(self.TRACE_ID)

        response = self._page()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '/trace/')


class PurgeExpiredConversationsTests(TestCase):
    """The sweep is a job: lazy expiry never touches a row nobody reads."""

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.patient = DemoPatient.objects.create(
            hadm_id=90000017, display_name='Eugene Sokolov', age=83,
            sex='M', summary='83M', split_name='test',
        )

    def _conversation(self, *, expired):
        conversation = Conversation.objects.create(
            user=self.user, patient=self.patient)
        if expired:
            Conversation.objects.filter(pk=conversation.pk).update(
                expires_at=timezone.now() - timedelta(minutes=1))
        return conversation

    def test_it_deletes_what_has_expired_and_keeps_what_has_not(self):
        expired = self._conversation(expired=True)
        Turn.objects.create(conversation=expired, ordinal=1,
                            role=Turn.Role.USER, question='Abandoned?')
        live = self._conversation(expired=False)

        call_command('purge_expired_conversations')

        self.assertFalse(Conversation.objects.filter(pk=expired.pk).exists())
        self.assertEqual(Turn.objects.filter(conversation=expired).count(), 0)
        self.assertTrue(Conversation.objects.filter(pk=live.pk).exists())

    def test_a_dry_run_deletes_nothing(self):
        expired = self._conversation(expired=True)

        call_command('purge_expired_conversations', '--dry-run')

        self.assertTrue(Conversation.objects.filter(pk=expired.pk).exists())

    def test_an_account_deletion_takes_its_conversations_with_it(self):
        conversation = self._conversation(expired=False)

        self.user.delete()

        self.assertFalse(Conversation.objects.filter(pk=conversation.pk).exists())

    # --- why an empty table is not the sweep's doing (Phase 6 Step B) -----
    #
    # `demo_conversation` was found empty 12 hours after a turn had been answered.
    # These two tests settle what the sweep CAN explain, because the investigation
    # needs the impossible causes eliminated rather than assumed away.

    def test_a_conversation_from_this_morning_survives_the_sweep(self):
        """The reported shape: a turn at 00:36, the table read at 12:36.

        The retention window is 168 hours, so a twelve-hour-old conversation is not
        merely kept — it is nine tenths of a week away from being eligible. Asserted
        against the production TTL rather than the test one, because the number is
        the whole answer to "could the sweep have taken it".
        """
        with override_settings(DEMO_CONVERSATION_TTL_HOURS=168,
                               DEMO_CONVERSATION_TURN_CEILING=20):
            conversation = Conversation.objects.create(
                user=self.user, patient=self.patient)
            Turn.objects.create(conversation=conversation, ordinal=1,
                                role=Turn.Role.USER, question='Answered at 00:36')
            Turn.objects.create(conversation=conversation, ordinal=2,
                                role=Turn.Role.AGENT, answer='Answer.')
            # Twelve hours pass.
            Conversation.objects.filter(pk=conversation.pk).update(
                created_at=timezone.now() - timedelta(hours=12),
                expires_at=timezone.now() + timedelta(hours=156),
            )

            call_command('purge_expired_conversations')

            self.assertTrue(Conversation.objects.filter(pk=conversation.pk).exists(),
                            'the sweep deleted a conversation inside its window')

    def test_deleting_a_patient_takes_their_conversations_with_it(self):
        """The other mechanism that empties the table, and the one a deploy can fire.

        `Conversation.patient` is `on_delete=CASCADE`, and the deploy runs
        `seed_demo_patients --prune`, which deletes every `DemoPatient` absent from
        the artifact. So refreshing the cohort silently deletes the conversations of
        any patient the artifact no longer carries — no expiry, no sweep, no log.
        This test pins the mechanism, not the policy: whether a cohort refresh should
        be allowed to do that is a decision for the Architect.
        """
        conversation = self._conversation(expired=False)

        self.patient.delete()

        self.assertFalse(Conversation.objects.filter(pk=conversation.pk).exists())


@override_settings(DEMO_FIXTURE_MODE=True)
class RequestBoundaryTests(TestCase):
    """The site refuses unknown fields instead of dropping them in silence.

    The agent's contract has been closed for some time: it refuses a field it
    does not know rather than answering a question that quietly lost part of its
    input. The site's proxy in front of it was open — it read three keys and
    ignored every other key — so a browser that posted a history was answered as
    though it had not, at the boundary a browser can actually reach. These tests
    hold the two boundaries to the same behaviour, including in fixture mode,
    which answers before the agent is ever called.
    """

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)
        DemoPatient.objects.create(
            hadm_id=90000017, display_name='Eugene Sokolov', age=83,
            sex='M', summary='83M', split_name='test',
        )

    def _post(self, payload):
        return self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps(payload),
            content_type='application/json',
        )

    def test_a_conversation_field_is_refused_rather_than_dropped(self):
        response = self._post(
            {'hadm_id': 90000017, 'question': 'And the potassium?',
             'history': [{'role': 'user', 'text': 'Why was this patient flagged?'}]}
        )

        self.assertEqual(response.status_code, 400)
        error = response.json()['error']
        self.assertIn("'history'", error)
        self.assertIn('single-turn', error)

    def test_an_unknown_field_is_refused_by_name(self):
        response = self._post({'hadm_id': 90000017, 'chip': 'meds', 'foo': 1})

        self.assertEqual(response.status_code, 400)
        error = response.json()['error']
        self.assertIn("'foo'", error)
        self.assertIn('Send a question', error)

    @skipUnless(AGENT_IMPORTABLE, AGENT_MISSING)
    def test_the_known_fields_still_answer(self):
        """The boundary must not refuse what the console actually sends."""
        response = self._post({'hadm_id': 90000017, 'chip': 'meds'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['source'], 'fixture')


@override_settings(DEMO_FIXTURE_MODE=True)
class A2uiConsolePageTests(TestCase):
    """The application page, and the shell the conversation will render inside."""

    def setUp(self):
        # A real-shaped name: the shell renders the profile's name, its initial
        # and the account identifier, and a bare username would prove none of
        # them.
        self.user = User.objects.create_user(
            'demo', password='x', email='lena@example.com',
            first_name='Lena', last_name='Ortiz')
        self.client.force_login(self.user)

    def test_a2ui_ask_free_text_gets_the_live_agent_message(self):
        """Screen 4 §4.1 — free text in fixture mode gets the clear message,
        never a confusing hadm_id error."""
        response = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'question': 'Why was this patient flagged?'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        body = response.json()
        self.assertEqual(body['error'], 'unsupported_in_fixture_mode')
        self.assertIn('Free-text questions need the live agent', body['message'])

    def test_a2ui_console_requires_login(self):
        anon = Client()
        response = anon.get(reverse('demo:a2ui_console'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])

    @override_settings(
        STORAGES={
            **settings.STORAGES,
            "staticfiles": {
                "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
            },
        }
    )
    def test_a2ui_console_renders_the_shell(self):
        """The application shell: a collapsible menu, the signed-in identity at
        its foot, and the ask bar as the working surface.

        Pinned because every failure here is silent. A shell that renders without
        its ask bar, or without its menu, looks like a page that simply has no
        features yet; nothing errors and nothing logs.
        """
        DemoPatient.objects.create(
            hadm_id=90000017, display_name='Eugene Sokolov', age=83,
            sex='M', summary='83M', split_name='test',
        )
        response = self.client.get(reverse('demo:a2ui_console'))
        self.assertEqual(response.status_code, 200)
        # The frame: the menu, and the control that collapses it.
        self.assertContains(response, 'id="copilot-shell"')
        self.assertContains(response, 'id="cp-side"')
        self.assertContains(response, 'id="cp-side-toggle"')
        # The drawer that same control slides in below 700px, and the scrim that
        # closes it. Both are in the document at every width; the stylesheet
        # decides which of them means anything, and at which width.
        self.assertContains(response, 'id="cp-scrim"')
        # The three labels the reference interface reserves, present as
        # placeholders so the layout is honest about what is coming. History was
        # the fourth and is gone: the thread list is on screen from the moment the
        # page loads rather than behind a control that called it something else.
        for label in ('New Conversation', 'Discover', 'Tools'):
            self.assertContains(response, label)
        # The thread list and its filter, which the magnifying glass reveals.
        self.assertContains(response, 'id="cp-threads"')
        self.assertContains(response, 'id="cp-thread-list"')
        self.assertContains(response, 'id="cp-search-btn"')
        self.assertContains(response, 'id="cp-thread-search"')
        # The identity at the foot of the menu: the profile's name, the account
        # identifier under it, and the initials standing in for a picture.
        self.assertContains(response, 'id="cp-account-btn"')
        self.assertContains(response, 'class="cp-avatar"')
        self.assertContains(response, 'Lena Ortiz')
        self.assertContains(response, 'lena@example.com')
        self.assertContains(response, '>LO<')
        # The account menu: the account being signed in as, a Settings
        # placeholder, and sign-out.
        self.assertContains(response, 'id="cp-account-menu"')
        self.assertContains(response, 'Settings')
        # Log out is a POST: LogoutView refuses a GET, and a link that 405s is a
        # control that looks like it works and does not.
        self.assertContains(response, 'action="%s"' % reverse('logout'))
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        # The sidebar head: the collapse control, and the history-search
        # placeholder beside it.
        self.assertContains(response, 'id="cp-search-btn"')
        # The top-right row of the page: the menu carrying the guide and the
        # request count.
        self.assertContains(response, 'id="cp-menu-btn"')
        self.assertContains(response, 'id="cp-menu"')
        self.assertContains(response, 'id="remaining"')
        self.assertContains(response, 'Demo User Guide')
        self.assertContains(response, reverse('demo:guide'))
        self.assertContains(response, 'Patient Directory')
        self.assertContains(response, reverse('demo:patients'))
        # The ask bar, the page's only input.
        self.assertContains(response, 'class="cp-brand-name"')
        self.assertContains(response, 'id="cp-ask-input"')
        self.assertContains(response, 'class="cp-send"')
        # The box is a textarea with one row, which is what lets a long question wrap
        # and grow upward rather than scroll sideways out of sight (§6). An `<input>`
        # satisfies the assertion above just as well, so the growth this feature is made
        # of is pinned by type and by `rows`. What the box then does with its height is
        # script, and script is verified in the browser rather than from here.
        self.assertContains(response, '<textarea id="cp-ask-input"')
        self.assertContains(response, 'rows="1"')
        # The `@` selector: the pill, the list it fills, and the lookup it calls.
        self.assertContains(response, 'class="patient-pill"')
        self.assertContains(response, 'id="cp-patient-list"')
        self.assertContains(
            response, 'data-lookup-url="%s"' % reverse('demo:patient_autocomplete'))
        self.assertContains(response, 'copilot_composer.js')
        # The `/` menu: the command pill, its list, and the intent field it fills.
        # The intent is carried in the field the ask contract already reads, so a
        # command needs no new wire field and nothing is parsed out of the text.
        # The command chip is gone (UX ruling 2026-10-13): the `/` menu arms a
        # command and the typed `/command` in the box is the confirmation. The intent
        # field it sets is what the server reads, so it stays.
        self.assertNotContains(response, 'class="command-pill"')
        self.assertContains(response, 'id="cp-command-intent"')
        self.assertContains(response, 'id="cp-command-list"')
        self.assertContains(response, 'id="cp-command-intent"')
        self.assertContains(response, 'name="chip"')
        self.assertContains(response, 'id="cp-command-data"')
        # Every command is offered, from the one list the server owns.
        for entry in SLASH_COMMANDS:
            self.assertContains(response, entry['description'])
        # The answer surface: stages, the canvas the renderer mounts into, and the
        # prose. `data-submit="live"` is what stops copilot_shell.js swallowing
        # the submit now that the composer has somewhere to send to.
        # The conversation feed: one block per turn, built by copilot_canvas.js. What
        # the page carries is the feed the blocks are built into, and the renderer it
        # fetches on demand. The header, status row, canvas host and prose inside a
        # block are the client's DOM, and pinning them here would be pinning an
        # implementation the client is entitled to change.
        self.assertContains(response, 'id="cp-feed"')
        self.assertContains(response, 'data-renderer-url="')
        self.assertContains(response, 'data-submit="live"')
        # Asserted without its cache-buster, like the three scripts above it: pinning
        # the version here would mean every bump edits this file too, and a test that
        # fails on a correct bump is one people learn to update without reading.
        self.assertContains(response, 'copilot_canvas.js')
        # The two islands split out of it, each with one frozen namespace. Asserted
        # because a script the canvas calls into and the template forgot to load is a
        # `TypeError` in a browser and nothing at all in here — the page would render,
        # the feed would work, and the sidebar would be silently absent.
        self.assertContains(response, 'copilot_threads.js')
        self.assertContains(response, 'copilot_tsv.js')
        # The per-turn singletons are gone, and their absence is the fix: with the
        # canvas host addressed by id, a second turn mounted into the first turn's
        # host. Asserted as absent so that putting one back is a deliberate act with a
        # test to update rather than a quiet regression.
        self.assertNotContains(response, 'id="cp-canvas"')
        self.assertNotContains(response, 'id="cp-answer"')
        self.assertNotContains(response, 'id="cp-question-text"')
        self.assertNotContains(response, 'id="cp-status-toggle"')
        self.assertNotContains(response, 'id="cp-stages"')
        # The persistent patient list is pinned as absent. It is the specific
        # legacy pattern this redesign removes, and re-adding it "just for
        # convenience" is how it would come back.
        self.assertNotContains(response, 'id="patient-list"')
        self.assertNotContains(response, 'class="demo-rail"')
        self.assertNotContains(response, 'id="a2ui-host"')
        # Cache-busted asset links, asserted exactly so a forgotten bump fails
        # here rather than serving a stale page out of a browser's cache.
        self.assertContains(response, 'demo_shell.css?v=')
        self.assertContains(response, 'copilot_shell.js')
        self.assertContains(response, 'copilot_app.js')


class LandingPageTests(TestCase):
    """Retired /demo/ front door: routes visitors straight to OAuth login or live console."""

    def test_anonymous_demo_root_redirects_to_login(self):
        response = Client().get(reverse('demo:landing'))
        self.assertEqual(response.status_code, 302)
        expected = f"{reverse('login')}?next={reverse('demo:a2ui_console')}"
        self.assertEqual(response['Location'], expected)

    def test_authenticated_demo_root_redirects_to_console(self):
        user = User.objects.create_user('demo', password='x')
        client = Client()
        client.force_login(user)
        response = client.get(reverse('demo:landing'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('demo:a2ui_console'))


class PatientAutocompleteTests(TestCase):
    """The `@` selector's lookup over the local patient table."""

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)
        for hadm_id, name, age, sex in (
            (90000001, 'Andre Ashford', 30, 'M'),
            (90000002, 'Andreas Bright', 44, 'F'),
            (90000003, 'Beatrice Ashford', 51, 'F'),
        ):
            DemoPatient.objects.create(
                hadm_id=hadm_id, display_name=name, age=age, sex=sex,
                summary=f'{age}{sex}', split_name='test',
            )

    def _lookup(self, query):
        return self.client.get(
            reverse('demo:patient_autocomplete'), {'q': query}).json()['results']

    def test_the_lookup_requires_a_login(self):
        response = Client().get(reverse('demo:patient_autocomplete'), {'q': 'ash'})
        self.assertEqual(response.status_code, 302)

    def test_console_preselects_patient_from_query_param(self):
        patient = DemoPatient.objects.create(
            hadm_id=90000005, display_name='Alan Marchetti', age=62, sex='M',
            summary='62M · elective admission', split_name='test',
        )
        response = self.client.get(reverse('demo:a2ui_console'), {'patient': patient.hadm_id})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '@Alan Marchetti')
        self.assertContains(response, 'value="90000005"')

        unknown = self.client.get(reverse('demo:a2ui_console'), {'patient': 'not-an-id'})
        self.assertEqual(unknown.status_code, 200)
        self.assertContains(unknown, 'id="cp-patient-pill" hidden')

    def test_a_short_query_is_not_worth_a_lookup(self):
        """One character matches most of the cohort, so it is refused rather than
        answered with a list nobody can use."""
        self.assertEqual(self._lookup('a'), [])

    def test_bare_at_query_returns_starter_patients(self):
        DemoPatient.objects.create(
            hadm_id=90000005, display_name='Alan Marchetti', age=62, sex='M',
            summary='62M', split_name='test',
        )
        rows = self._lookup('')
        self.assertGreaterEqual(len(rows), 1)
        self.assertLessEqual(len(rows), 5)
        self.assertEqual(rows[0]['hadm_id'], 90000005)

    def test_it_matches_anywhere_in_the_name(self):
        self.assertEqual(
            [row['display_name'] for row in self._lookup('ash')],
            ['Andre Ashford', 'Beatrice Ashford'],
        )

    def test_it_ignores_case(self):
        self.assertEqual(
            [row['display_name'] for row in self._lookup('BEATRICE')],
            ['Beatrice Ashford'],
        )

    def test_the_payload_is_the_three_fields_the_dropdown_renders(self):
        """Pinned as an exact dict: the page reads these three keys, and an extra
        one is a field the dropdown silently never shows."""
        self.assertEqual(
            self._lookup('andre')[0],
            {'hadm_id': 90000001, 'display_name': 'Andre Ashford', 'meta': '30M'},
        )

    def test_no_match_is_an_empty_list_rather_than_an_error(self):
        response = self.client.get(
            reverse('demo:patient_autocomplete'), {'q': 'zzz'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'results': []})

    def test_the_list_is_capped(self):
        for index in range(10):
            DemoPatient.objects.create(
                hadm_id=90000100 + index, display_name=f'Ash Test {index}',
                age=40, sex='M', summary='40M', split_name='test',
            )
        self.assertEqual(len(self._lookup('ash')), 5)


@override_settings(DEMO_FIXTURE_MODE=False)
class A2uiAskLiveTests(TestCase):
    """The A2UI live branch — the agent is mocked; what needs proving here is
    that the endpoint does the quota/refund/error dance correctly and forwards
    the agent's presentation contract unchanged."""

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)
        DemoPatient.objects.create(
            hadm_id=90000009, display_name='Test Patient', age=63,
            sex='F', summary='63F · urgent admission', split_name='test',
        )

    def test_retired_presentation_modules_are_gone(self):
        """The citation/canvas logic moved to the agent — these must not
        reappear as a second interpretation layer in the BFF."""
        import importlib
        for module in ('demo.a2ui_canvas', 'demo.feature_labels'):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(module)

    def test_retired_frontend_scripts_stay_gone(self):
        """Phase 1 removed the split-pane console and the Q3 spike.

        None of these are loaded by a template: the console renders
        `bundled/a2ui_clinical.js` alone. A script that comes back without a
        template to load it is dead weight that looks maintained, and a
        `SourceCard` that comes back is a catalog entry the agent never emits —
        `services/agent/a2ui.py` mentions it only in prose.
        """
        from pathlib import Path

        static_js = Path(settings.BASE_DIR) / 'static' / 'js'
        for name in ('demo_flow.js', 'demo_a2ui.js', 'a2ui_renderer.js',
                     'a2ui_risk_components.js'):
            self.assertFalse((static_js / name).exists(), f'{name} was retired')

        components = (static_js / 'a2ui_clinical_components.js').read_text()
        self.assertNotIn("'SourceCard'", components)

    def _post(self, payload):
        return self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps(payload),
            content_type='application/json',
        )

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_live_branch_passes_the_agent_contract_through(self, mocked):
        response = self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        # Derived from the policy, not restated: this asserted 9 when the allowance
        # was ten, so raising it to twenty-five turned a passing test red for no
        # reason other than the number living in two places.
        self.assertEqual(body['remaining'], settings.DEMO_CREDIT_LIMIT - 1)
        # Intent crosses this boundary, not prompt text: the wording lives with
        # the chain, so a prompt change cannot ship from this repository.
        self.assertEqual(mocked.call_args.args[0],
                         {'chip': 'meds', 'hadm_id': 90000009})
        # The presentation contract arrives from the agent pre-composed;
        # Django must forward it byte-for-byte, not recompose it.
        self.assertEqual(body['a2ui'], A2UI_AGENT_REPLY['a2ui'])
        self.assertEqual(body['sources'], A2UI_AGENT_REPLY['sources'])
        comps = body['a2ui']['messages'][1]['updateComponents']['components']
        types = {c['component'] for c in comps}
        self.assertIn('RiskInfluencers', types)
        self.assertIn('CitedNarrative', types)
        self.assertNotIn('SourceCard', types)

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_live_free_text_is_accepted(self, mocked):
        response = self._post({'hadm_id': 90000009, 'question': 'Why was this patient flagged?'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mocked.call_args.args[0],
                         {'question': 'Why was this patient flagged?', 'hadm_id': 90000009})

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_question_without_patient_is_rejected_before_quota(self, mocked):
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'question': 'Why was this patient flagged?'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('patient', response.json()['error'].lower())
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_no_prompt_wording_crosses_the_boundary(self, mocked):
        """Gap 2's whole point.

        Half the prompt used to be composed here, which meant a change to it
        could ship without touching the chain, its revision, or its review. The
        request must now carry intent only — a chip *name*, not a sentence. If
        wording ever reappears in this body, the chain artifact has leaked back
        into the website.
        """
        self._post({'hadm_id': 90000009, 'chip': 'meds'})

        intent = mocked.call_args.args[0]
        self.assertEqual(set(intent), {'chip', 'hadm_id'})
        # A chip name is one word; wording would be a sentence.
        self.assertNotIn(' ', intent['chip'])

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_cloud_trace_id_is_forwarded_to_the_agent(self, mocked):
        """Cloud Run stamps X-Cloud-Trace-Context on the inbound request; the
        trace id (before the slash) is handed to the agent so both services'
        logs carry the same id for one user action."""
        self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'hadm_id': 90000009, 'question': 'Why?'}),
            content_type='application/json',
            HTTP_X_CLOUD_TRACE_CONTEXT='105445aa7843bc8bf206b12000100000/1;o=1',
        )
        self.assertEqual(
            mocked.call_args.kwargs['trace'], '105445aa7843bc8bf206b12000100000'
        )

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_missing_trace_header_forwards_an_empty_trace(self, mocked):
        self._post({'hadm_id': 90000009, 'question': 'Why?'})
        self.assertEqual(mocked.call_args.kwargs['trace'], '')

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_live_free_text_carries_the_selected_admission(self, mocked):
        """The admission travels alongside the text so the agent can embed it
        and ground the answer, rather than having to ask for the hadm_id."""
        response = self._post({'hadm_id': 90000009,
                               'question': 'Why was this patient flagged?'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mocked.call_args.args[0],
                         {'question': 'Why was this patient flagged?',
                          'hadm_id': 90000009})

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_a_chip_travels_as_a_name_not_as_wording(self, mocked):
        """The meds chip must reach the agent as `meds`, so the agent asks the
        medications question (and calls rag_search) rather than the risk one —
        and so the wording stays on the agent's side of the boundary."""
        self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(mocked.call_args.args[0],
                         {'chip': 'meds', 'hadm_id': 90000009})

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_every_chip_travels_unchanged(self, mocked):
        # The chips this proxy accepts. `/risk` was the fifth and retired on 2026-10-26;
        # `labs` has been a chip since Phase 4B and was never in this list, so the set is
        # the vocabulary rather than whatever the loop happened to name.
        for chip in ('meds', 'summarize', 'literature', 'labs'):
            with self.subTest(chip=chip):
                self._post({'hadm_id': 90000009, 'chip': chip})
                intent = dict(mocked.call_args.args[0])
                # One thread per patient, so every chip after the first continues
                # the thread the first one opened and carries it as `turns`. What
                # this test is about is that the chip itself arrives unaltered;
                # the replay is the subject of its own tests.
                intent.pop('turns', None)
                self.assertEqual(intent, {'chip': chip, 'hadm_id': 90000009})

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_text_beside_a_chip_is_forwarded_rather_than_dropped(self, mocked):
        """The literature command needs the clinician's own search terms, so a
        chip and text arriving together is the command's normal input.

        Which commands take text that way is the agent's vocabulary, so this
        side forwards both and lets the agent answer for it. It used to keep the
        chip and discard the text, which is how a typed topic turned into a
        repeat of the previous answer.
        """
        self._post({'hadm_id': 90000009, 'chip': 'literature',
                    'question': 'dual antiplatelet therapy'})

        self.assertEqual(mocked.call_args.args[0], {
            'chip': 'literature',
            'hadm_id': 90000009,
            'question': 'dual antiplatelet therapy',
        })

    @patch('demo.views.ask_agent')
    def test_an_agent_refusal_reaches_the_clinician_and_refunds(self, mocked):
        """A refusal is guidance, not an outage: the clinician is told what to
        send instead, and the credit comes back because nothing was dispatched.

        Replacing the agent's message with the generic outage wording would
        leave them with a command that silently does nothing.
        """
        mocked.side_effect = AgentRefused(
            'topic_required',
            'Please include a clinical topic to search '
            '(e.g., /pubmed coronary artery disease).',
        )
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post({'hadm_id': 90000009, 'chip': 'literature'})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['error'],
            'Please include a clinical topic to search '
            '(e.g., /pubmed coronary artery disease).',
        )
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        self.assertEqual(mocked.call_args.args[0],
                         {'chip': 'literature', 'hadm_id': 90000009})

    # --- the follow-up declaration -------------------------------------------------
    #
    # The reported defect (2026-10-26): clicking a chip under a `/labs` answer forced a
    # second retrieval pass and answered twice. The agent's `route` ends a declared
    # follow-up in one pass — `tests/agent/test_followup_routing.py` pins that with the
    # real graph — and the console sends `intent: "follow_up"` on the click
    # (`tests/js/copilot_followup_intent.test.mjs` pins that against the real scripts).
    # The hop between them is this proxy, and until now nothing asserted it: every test
    # in this class reads `ask_agent`, which is the BLOCKING path, while the console
    # always asks for an event stream.

    CHIP_QUESTION = ('How does the abnormal discharge Red blood cells (3.47 x10^6/uL) '
                     'compare to its reference range and trend?')

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_a_declared_follow_up_reaches_the_agent_unchanged(self, mocked):
        """The declaration is not this side's to interpret, and not its to drop.

        A caller that says a question was generated from the record is telling the agent
        where its evidence is. A proxy that forwards the question without that fact
        sends the agent back for evidence it already has — which is the whole defect.
        """
        response = self._post({'hadm_id': 90000009,
                               'question': self.CHIP_QUESTION,
                               'intent': 'follow_up'})

        self.assertEqual(response.status_code, 200)
        forwarded = mocked.call_args.args[0]
        self.assertEqual(forwarded['intent'], 'follow_up')
        self.assertEqual(forwarded['question'], self.CHIP_QUESTION)
        self.assertEqual(forwarded['hadm_id'], 90000009)

    @patch('demo.views.ask_agent_stream')
    def test_the_streamed_path_forwards_the_same_declaration(self, mocked):
        """The console's path, which is the one the defect happened on.

        `Accept: text/event-stream` selects `_streaming_ask`, and that branch builds the
        request body a second time (`prose_stream` and `follow_ups` are added to it). A
        field added on one branch and not the other is exactly how a fix ships, passes
        the suite, and changes nothing in production.
        """
        def frames():
            # A generator, not a list: the view closes the stream once the answer
            # frame has been relayed, and a list has nothing to close.
            yield 'answer', dict(A2UI_AGENT_REPLY)

        mocked.side_effect = lambda *args, **kwargs: frames()

        response = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'hadm_id': 90000009,
                             'question': self.CHIP_QUESTION,
                             'intent': 'follow_up',
                             'stream_prose': True,
                             'follow_ups': True}),
            content_type='application/json',
            HTTP_ACCEPT='text/event-stream',
        )
        # The frames are pulled here rather than in the view: the streaming response is
        # lazy, and the request body is only built when the first frame is asked for.
        self.assertEqual(response.status_code, 200)
        b''.join(response.streaming_content)

        forwarded = mocked.call_args.args[0]
        self.assertEqual(forwarded['intent'], 'follow_up')
        self.assertEqual(forwarded['question'], self.CHIP_QUESTION)
        self.assertIs(forwarded['stream_prose'], True)

    def test_only_core_tool_failures_are_treated_as_an_outage(self):
        """A peripheral tool's failure must not cost the clinician their answer.

        `search_literature` is the only tool that reaches outside the project. It
        degrades its own external failures and never returns an error, so this list
        is the second line rather than the mechanism — but the rule is what stops a
        future tool that does return one from taking the dashboard down with it.
        """
        from demo.views import _tools_errored

        failure = {'error': 'unknown_patient', 'message': 'Not found.'}

        def result(name, response):
            return {'tool_calls': [{'name': name, 'response': response}]}

        for core in ('predict_readmission', 'rag_search', 'rag_search_sections'):
            with self.subTest(tool=core):
                self.assertTrue(_tools_errored(result(core, failure)))

        self.assertFalse(_tools_errored(result('search_literature', failure)))
        self.assertFalse(_tools_errored(result('predict_readmission', {})))
        self.assertFalse(_tools_errored({}))
        # A core failure alongside a peripheral one is still an outage.
        self.assertTrue(_tools_errored({'tool_calls': [
            {'name': 'search_literature', 'response': failure},
            {'name': 'rag_search', 'response': failure},
        ]}))

    def test_the_agents_own_refusals_are_not_an_outage(self):
        """A budget refusal is bookkeeping, not a broken dependency.

        Found live on 2026-10-17: the agent answered an administrative question
        from the pre-flight manifest, then spent its remaining tool budget on
        searches it did not need. Those calls came back as `tool_call_limit` and
        `repeated_tool_call`, and this function — which cannot tell a refusal from
        an outage by shape alone — announced "the clinical copilot is unavailable"
        over the top of a correct answer.
        """
        from demo.views import _tools_errored

        for code in (
            'tool_call_limit',
            'tool_call_limit_per_tool',
            'tool_already_spent',
            'repeated_tool_call',
        ):
            with self.subTest(code=code):
                refused = {'tool_calls': [
                    {'name': 'rag_search', 'response': {'error': code, 'message': 'no'}},
                ]}
                self.assertFalse(_tools_errored(refused))

        # A genuine core-tool failure in the same turn is still an outage.
        self.assertTrue(_tools_errored({'tool_calls': [
            {'name': 'rag_search', 'response': {'error': 'tool_call_limit'}},
            {'name': 'rag_search', 'response': {'error': 'feature_fetch_failed'}},
        ]}))

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_a_patient_with_nothing_asked_is_refused_rather_than_forwarded(self, mocked):
        """No chip and no text used to be a question: the agent had a default for exactly
        this case, and that default was the retired `/risk` command. There is nothing to
        ask now, so nothing is forwarded and no credit is spent."""
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post({'hadm_id': 90000009})

        self.assertEqual(response.status_code, 400)
        self.assertIn('question', response.json()['error'].lower())
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent')
    def test_the_compare_chip_is_gone(self, mocked):
        """It asked about a previous assessment the single-turn product has no
        data for — a leftover from an earlier UX exercise, never offered in the
        console. Refused before a credit is spent, not merely hidden."""
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'hadm_id': 90000009, 'chip': 'compare'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent')
    def test_unknown_chip_rejected_before_quota(self, mocked):
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'hadm_id': 90000009, 'chip': 'bogus'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent')
    def test_quota_exhaustion_returns_429_without_calling_the_agent(self, mocked):
        DemoQuota.objects.create(user=self.user, daily_limit=0)
        response = self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(response.status_code, 429)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent', side_effect=AgentError('boom'))
    def test_agent_failure_refunds_the_credit(self, mocked):
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent')
    def test_errored_predict_tool_refunds_and_returns_502(self, mocked):
        """A predict tool that errored (e.g. the endpoint is down) must refund
        the credit and return 502 — a deliberate 502, not a server 500."""
        reply = dict(A2UI_AGENT_REPLY)
        reply['tool_calls'] = [
            {'name': 'predict_readmission',
             'args': {'hadm_id': 90000009},
             'response': {'error': 'upstream 503', 'status': 'failed'}},
            dict(A2UI_AGENT_REPLY['tool_calls'][1]),
        ]
        mocked.return_value = reply
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent')
    def test_errored_rag_tool_refunds_quota(self, mocked):
        """Same for a rag tool error — any errored tool means the answer was
        degraded, so the credit is refunded."""
        reply = dict(A2UI_AGENT_REPLY)
        reply['tool_calls'] = [
            dict(A2UI_AGENT_REPLY['tool_calls'][0]),
            {'name': 'rag_search',
             'args': {'hadm_id': 90000009, 'query': 'meds', 'top_k': 5},
             'response': {'error': 'search_failed'}},
        ]
        mocked.return_value = reply
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        response = self._post({'hadm_id': 90000009, 'chip': 'meds'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY))
    def test_bad_input_is_rejected_before_the_quota_is_touched(self, mocked):
        DemoQuota.objects.create(user=self.user, daily_limit=5)
        for payload in ({}, {'hadm_id': 'abc'}, {'hadm_id': -1}, {'question': '   '}):
            with self.subTest(payload=payload):
                self.assertEqual(self._post(payload).status_code, 400)
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        mocked.assert_not_called()

    def test_malformed_json_is_rejected(self):
        response = self.client.post(
            reverse('demo:a2ui_ask'), data='not json', content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)


class A2uiAskStreamTests(TestCase):
    """The streamed progress path (Layer 3, Gap 1).

    Only one thing is new here: frames are relayed while the chain works, and
    the answer arrives as the last frame. Everything else — the quota claim,
    the refund rules, the payload contract — is the blocking path's behaviour,
    so the tests that matter most are the ones proving the streamed path
    behaves the same way when things go wrong.
    """

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)
        DemoPatient.objects.create(
            hadm_id=90000009, display_name='Test Patient', age=63,
            sex='F', summary='63F · urgent admission', split_name='test',
        )

    def _post(self, payload, accept=None):
        headers = {'HTTP_ACCEPT': accept} if accept else {}
        return self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps(payload),
            content_type='application/json',
            **headers,
        )

    def _body(self, response):
        """Collect a streamed response's body.

        Consumed through the response itself, which is the path the ASGI handler
        takes. Collecting `streaming_content` directly would exercise only the
        WSGI one, and would report a healthy stream while the deployed service
        materialized it into a single lump at the end.
        """
        async def collect():
            chunks = []
            async for chunk in response:
                chunks.append(chunk)
            return b''.join(chunks)

        return async_to_sync(collect)()

    def _frames(self, response):
        """The relayed frames, decoded and parsed, keepalives skipped."""
        body = self._body(response).decode('utf-8')
        frames = []
        for block in body.strip().split('\n\n'):
            lines = [line for line in block.split('\n') if line.strip() and not line.startswith(':')]
            if not lines:
                continue
            name = next(line[len('event:'):].strip() for line in lines if line.startswith('event:'))
            raw = next(line[len('data:'):].lstrip() for line in lines if line.startswith('data:'))
            frames.append((name, json.loads(raw)))
        return frames

    def _stream(self, *frames):
        """A stub for ask_stream: an iterable of (event, data) pairs."""
        def generator(question, trace=''):
            yield from frames
        return generator

    # --- the happy path ------------------------------------------------------

    @patch('demo.views.ask_agent_stream')
    def test_stages_are_relayed_then_the_answer_arrives_last(self, mocked):
        mocked.side_effect = self._stream(
            ('planning', {'stage': 'planning', 'label': 'Reading the Question'}),
            ('tool', {'stage': 'tool', 'label': 'Reading The Risk Model',
                      'tool': 'predict_readmission'}),
            ('verify', {'stage': 'verify', 'label': 'Checking the Answer Against the Evidence'}),
            ('answer', dict(A2UI_AGENT_REPLY)),
        )

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/event-stream')
        # Every proxy between here and the browser must be told not to buffer,
        # or the frames all arrive together at the end and streaming is a lie.
        self.assertEqual(response['X-Accel-Buffering'], 'no')

        frames = self._frames(response)
        self.assertEqual([name for name, _ in frames],
                         ['planning', 'tool', 'verify', 'answer'])
        # The label is relayed verbatim: the agent owns the wording, and the
        # proxy must not reformat it on the way through.
        self.assertEqual(frames[1][1]['label'], 'Reading The Risk Model')

        answer = frames[-1][1]
        # The presentation contract still arrives pre-composed from the agent.
        self.assertEqual(answer['a2ui'], A2UI_AGENT_REPLY['a2ui'])
        self.assertEqual(answer['sources'], A2UI_AGENT_REPLY['sources'])
        # Django adds exactly one thing: the quota figure, on the final frame,
        # because it cannot be known before the answer exists.
        self.assertEqual(answer['remaining'], settings.DEMO_CREDIT_LIMIT - 1)

    @patch('demo.views.ask_agent_stream')
    def test_the_stream_is_opt_in_by_accept_header(self, mocked):
        """A caller that does not ask for a stream gets the JSON contract it
        has always had — the new path cannot change existing behaviour."""
        mocked.side_effect = self._stream(('answer', dict(A2UI_AGENT_REPLY)))
        with patch('demo.views.ask_agent', return_value=dict(A2UI_AGENT_REPLY)):
            response = self._post({'hadm_id': 90000009, 'chip': 'meds'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(response.json()['remaining'], settings.DEMO_CREDIT_LIMIT - 1)
        mocked.assert_not_called()

    @patch('demo.views.ask_agent_stream')
    def test_both_handlers_get_frames_before_the_source_is_read_out(self, mocked):
        """The stream must not be materialized by either of Django's handlers.

        Django chooses how to iterate a streaming response from the iterator's
        own type, and then materializes the kind it did not ask for: the WSGI
        handler drains an async iterator into a list (`__iter__` wraps it in
        `async_to_sync(to_list)`) and the ASGI handler drains a sync one
        (`__aiter__` wraps it in `sync_to_async(list)`). This app is served by
        both — `runserver` is WSGI, the deployed service is uvicorn — so a
        response built around one type streams in exactly one environment and
        arrives in a single lump in the other.

        That is not hypothetical: the local server was measured delivering a
        whole turn as one 34KB chunk after 16.2s, with every stage frame in it
        and none of them early. The console's progress label never moved off
        "Sending the question", which is what a reader sees when this breaks.

        Laziness is the property that rules it out, and the only one that does.
        Each direction is checked by pulling a single frame and asking how much
        of the source it took to produce it.
        """

        def source(read):
            """A stand-in for the blocking agent stream, read on demand."""
            def generator(question, trace=''):
                for frame in (
                    ('planning', {'stage': 'planning',
                                  'label': 'Reading the Question'}),
                    ('answer', dict(A2UI_AGENT_REPLY)),
                ):
                    read.append(frame[0])
                    yield frame
            return generator

        # WSGI iterates `streaming_content`, so it has to be a synchronous
        # iterator — and Django flushes those frame by frame.
        read = []
        mocked.side_effect = source(read)
        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )
        self.assertIn(b'event: planning', next(iter(response.streaming_content)))
        self.assertEqual(
            read, ['planning'],
            'the WSGI handler must not be handed a source that is already read out',
        )

        # ASGI consumes the response through `__aiter__` and never
        # `streaming_content` (`django/core/handlers/asgi.py`), so the frames
        # have to arrive from there, one at a time.
        read = []
        mocked.side_effect = source(read)
        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        async def read_one():
            iterator = response.__aiter__()
            try:
                return await iterator.__anext__()
            finally:
                await iterator.aclose()

        self.assertIn(b'event: planning', async_to_sync(read_one)())
        self.assertEqual(
            read, ['planning'],
            'the ASGI handler must not be handed a source that is already read out',
        )

    @patch('demo.views.ask_agent_stream')
    def test_the_stream_survives_the_caller_disconnecting(self, mocked):
        """Closing the stream early must release the agent slot: the browser
        going away is the common case for a long answer, and leaking a slot per
        abandoned request would eventually stall the whole site."""
        closed = []

        def generator(question, trace=''):
            try:
                yield ('planning', {'stage': 'planning', 'label': 'Reading the Question'})
                yield ('answer', dict(A2UI_AGENT_REPLY))
            finally:
                closed.append(True)

        mocked.side_effect = generator
        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        async def read_one_then_abandon():
            # The response's own `__aiter__`, which is the one the ASGI handler
            # consumes — and the path that has to release the agent slot.
            iterator = response.__aiter__()
            await iterator.__anext__()
            await iterator.aclose()

        async_to_sync(read_one_then_abandon)()
        self.assertEqual(closed, [True])

    @patch('demo.views.ask_agent_stream')
    def test_a_refusal_before_the_first_frame_is_a_400_not_a_stream(self, mocked):
        """The streamed path is the one the console uses, so a refusal has to
        arrive there as the same 400 the blocking path returns — with the agent's
        own wording, and without charging for a call that never ran."""
        mocked.side_effect = AgentRefused(
            'topic_required',
            'Please include a clinical topic to search '
            '(e.g., /pubmed coronary artery disease).',
        )
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'literature'},
            accept='text/event-stream',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('Please include a clinical topic', response.json()['error'])
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent_stream')
    @skipUnless(AGENT_IMPORTABLE, AGENT_MISSING)
    def test_fixture_mode_never_streams(self, mocked):
        """Captured payloads answer instantly: no chain runs, so there is
        nothing to narrate."""
        with override_settings(DEMO_FIXTURE_MODE=True):
            response = self._post(
                {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        mocked.assert_not_called()

    # --- the failure paths --------------------------------------------------

    @patch('demo.views.ask_agent_stream')
    def test_a_failure_before_the_first_frame_is_still_a_502(self, mocked):
        """A streamed request that fails before any frame exists can still be
        refused with a real status code, so the browser's existing error
        handling keeps working."""
        mocked.side_effect = AgentError('boom')
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent_stream')
    def test_a_stream_with_no_frames_at_all_is_a_502(self, mocked):
        mocked.side_effect = self._stream()
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent_stream')
    def test_a_tool_error_in_the_streamed_answer_refunds(self, mocked):
        """A downstream failure arrives as a good-looking answer containing a
        tool error. The credit must come back and the browser must be told,
        exactly as on the blocking path."""
        reply = dict(A2UI_AGENT_REPLY)
        reply['tool_calls'] = [
            {'name': 'predict_readmission',
             'response': {'error': 'upstream 503', 'status': 'failed'}},
        ]
        mocked.side_effect = self._stream(('answer', reply))
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        frames = self._frames(response)
        self.assertEqual([name for name, _ in frames], ['error'])
        self.assertEqual(DemoQuota.remaining(self.user), 5)
        # The frame is shaped like the blocking path's 502 body, so the browser
        # renders both failures the same way.
        self.assertIn('unavailable', frames[0][1]['error'])
        self.assertEqual(frames[0][1]['remaining'], 5)

    @patch('demo.views.ask_agent_stream')
    def test_a_stream_failure_mid_answer_refunds_and_replaces_the_placeholder(self, mocked):
        """Once frames have been sent the status code is spent, so the failure
        has to arrive as an error frame — and it must still refund."""
        mocked.side_effect = self._stream(
            ('tool', {'stage': 'tool', 'label': 'Reading The Risk Model'}),
            ('error', {'error': 'agent_failed', 'message': 'upstream died'}),
        )
        DemoQuota.objects.create(user=self.user, daily_limit=5)

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        self.assertEqual(response.status_code, 200)
        frames = self._frames(response)
        self.assertEqual([name for name, _ in frames], ['tool', 'error'])
        self.assertEqual(DemoQuota.remaining(self.user), 5)

    @patch('demo.views.ask_agent_stream')
    def test_a_streamed_failure_discloses_nothing_internal(self, mocked):
        """The agent's error detail routinely embeds the private MCP URL and
        service account names; the frame the browser sees must carry none of
        it (S1-03)."""
        mocked.side_effect = self._stream(
            ('error', {'error': 'agent_failed',
                       'message': 'https://secret-mcp-url/ask audience=projects/12345'}),
        )

        response = self._post(
            {'hadm_id': 90000009, 'chip': 'meds'}, accept='text/event-stream'
        )

        body = self._body(response).decode('utf-8')
        self.assertNotIn('secret-mcp-url', body)
        self.assertNotIn('audience', body)
        self.assertIn('unavailable', body)
