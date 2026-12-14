"""The request this repository sends is the request the agent accepts.

Two repositories, one wire. Neither can import the other — CI builds each one on
its own runner — so the contract is kept in two places and has to be checked in
both. This file holds the checks that are true from this side:

  * every key the proxy forwards is a key this repository admits a browser to
    send, which is the internal half and runs everywhere;
  * the constants that exist in both repositories agree — the question ceiling,
    the chip vocabulary, the served tool names and the refusal vocabulary —
    which needs the sibling checkout and is skipped where there is none.

The second group is the one that would have caught the drift this file exists for:
`CORE_TOOLS` named three tools while the server served seven, so an error from a
medication or lab tool refunded nothing and read as an outage, and no test in
either repository noticed.
"""

import ast
import json
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from demo.conversations import (
    MAX_REPLAYED_TOOL_CALLS,
    MAX_REPLAYED_TURNS,
    MAX_TURN_ANSWER_CHARS,
)
from demo.fixtures import CHIP_NAMES
from demo.models import DemoPatient
from demo.views import (
    APPROVED_REQUEST_FIELDS,
    CORE_TOOLS,
    MAX_QUESTION_CHARS,
    POLICY_REFUSALS,
    _intent_for,
    _with_replay,
)

# The sibling repository, when it is checked out beside this one. CI mounts one
# repository at a time, so every read of it is guarded rather than assumed.
SIBLING = Path(__file__).resolve().parents[3] / 'enterprise_clinical_copilot'
AGENT_CONTRACTS = SIBLING / 'services' / 'agent' / 'ingress' / 'contracts.py'
AGENT_HTTP = SIBLING / 'services' / 'agent' / 'ingress' / 'http.py'
AGENT_QUESTIONS = SIBLING / 'services' / 'agent' / 'routing' / 'routing.py'
MCP_SERVER = SIBLING / 'services' / 'mcp' / 'server.py'
MCP_TOOLS_INIT = SIBLING / 'services' / 'mcp' / 'tools' / '__init__.py'

HAS_SIBLING = AGENT_CONTRACTS.exists()
NO_SIBLING = 'the agent repository is not checked out beside this one'


def _assignment(path, name):
    """The value node of a top-level `name = ...` in `path`."""
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign):
            if any(getattr(target, 'id', None) == name for target in node.targets):
                return node.value
    raise AssertionError(f'{name} not found in {path}')


def _declared_names(path, name):
    """The string members of a `name = frozenset({...})` or a dict literal.

    Read with `ast` rather than imported: these modules belong to the other
    repository and importing them would drag its import graph and its environment
    into this test run. The literal is the whole contract, so reading the literal
    is the honest check.
    """
    value = _assignment(path, name)
    if isinstance(value, ast.Call):  # frozenset({...})
        value = value.args[0]
    if isinstance(value, ast.Dict):
        return {key.value for key in value.keys if isinstance(key, ast.Constant)}
    return {
        element.value
        for element in value.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    }


def _registered_tools(path):
    """The tool names a server registers, read from its own calls.

    Two registration shapes, because the server has had both. It used to call
    `add_tool(discharge_medications)` once per tool, and a name in the call was a name on
    the wire. Since 2026-10-29 it registers from the package's declared list —

        for _name in tools.__all__:
            server.add_tool(getattr(tools, _name))

    — so the call no longer names anything. The names are then `__all__` in
    `services/mcp/tools/__init__.py`, which is where the package already declares what it
    serves; that is read with `ast` rather than imported, because this test must not drag
    the sibling's import graph and virtual environment into this run.

    Recognising the loop rather than the `getattr` call is deliberate: the loop is what
    says "every name in this list is served", which is the fact the assertion needs.
    """
    tree = ast.parse(path.read_text())
    names = set()
    iterates_declared_list = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'add_tool':
            if node.args and isinstance(node.args[0], ast.Name):
                names.add(node.args[0].id)
        if isinstance(node, ast.For):
            source = node.iter
            if (isinstance(source, ast.Attribute) and source.attr == '__all__'
                    and isinstance(source.value, ast.Name)):
                iterates_declared_list = True

    if iterates_declared_list and MCP_TOOLS_INIT.exists():
        names |= _declared_names(MCP_TOOLS_INIT, '__all__')
    return names


class ForwardedRequestTests(TestCase):
    """What leaves this repository for `/ask`, key by key."""

    def setUp(self):
        self.user = User.objects.create_user('demo', password='x')
        self.client.force_login(self.user)
        DemoPatient.objects.create(
            hadm_id=90000009, display_name='Test Patient', age=63, sex='F',
            summary='63F', split_name='test',
        )

    def _forwarded(self, payload):
        intent, error = _intent_for(payload)
        self.assertIsNone(error)
        return intent

    def test_every_intent_this_proxy_builds_is_a_body_a_browser_may_send(self):
        """A field the proxy adds and this repository does not admit is a field no
        browser could have asked for, which means the proxy invented a capability.

        The reverse — admitted and never forwarded — is `conversation_id` and
        `asked`, both consumed here, and the comment on the constant says so.
        """
        bodies = [
            {'chip': 'meds', 'hadm_id': 90000009},
            {'chip': 'meds', 'hadm_id': 90000009, 'question': 'and his meds?'},
            {'hadm_id': 90000009, 'question': 'Why does her RDW drive risk?',
             'intent': 'risk_driver'},
        ]

        for body in bodies:
            with self.subTest(body=sorted(body)):
                self.assertLessEqual(set(self._forwarded(body)),
                                     APPROVED_REQUEST_FIELDS)

    def test_a_question_without_patient_is_refused(self):
        """Strict patient isolation: no request leaves the proxy without a cohort patient."""
        intent, error = _intent_for({'question': 'What was her course?'})

        self.assertIsNone(intent)
        self.assertIn('patient', error.lower())

    def test_an_admission_with_no_question_is_refused_rather_than_forwarded(self):
        """The proxy used to forward this and let the agent compose its default, and that
        default was the retired `/risk` command's own question. There is nothing to ask,
        so nothing is built."""
        intent, error = _intent_for({'hadm_id': 90000009})

        self.assertIsNone(intent)
        self.assertIn('question', error.lower())

    def test_the_replay_adds_turns_and_nothing_else(self):
        """Continuity is the one thing this side contributes to a follow-up, and it
        contributes it as structure the agent replays rather than as text it
        pastes."""
        intent = self._forwarded({'chip': 'meds', 'hadm_id': 90000009})
        earlier = [{'question': 'q', 'answer': 'a'}]

        with patch('demo.views.replay_turns', return_value=earlier):
            replayed = _with_replay(dict(intent), conversation=object())

        self.assertEqual(set(replayed) - set(intent), {'turns'})
        # `turns` is the one key the proxy forwards that a browser may not send:
        # it is this side's replay of the thread, not a capability on offer.
        self.assertLessEqual(set(replayed) - {'turns'}, APPROVED_REQUEST_FIELDS)

    def test_a_declared_follow_up_travels_across_untouched(self):
        """A chip generated from a tool result is answered from the transcript, and the
        agent learns that from the declaration rather than from the wording. This side
        carries the value and does not interpret it: the vocabulary belongs to the agent,
        so a value it has never heard of is refused there with its own message."""
        intent = self._forwarded(
            {'question': 'How does the red cell count compare to its range?',
             'hadm_id': 90000009, 'intent': 'follow_up'})

        self.assertEqual(intent['intent'], 'follow_up')
        self.assertLessEqual(set(intent), APPROVED_REQUEST_FIELDS)

    @override_settings(DEMO_FIXTURE_MODE=False)
    def test_the_stream_adds_its_two_flags_and_nothing_else(self):
        """`stream_prose` and `follow_ups` are capabilities the page asks for, not
        intent, so they are merged at the last moment. Asserted on what the client
        layer was actually handed."""
        sent = []
        requested = {'chip': 'meds', 'hadm_id': 90000009}

        def fake_stream(body, trace=''):
            sent.append(dict(body))
            return iter(())

        with patch('demo.views.ask_agent_stream', side_effect=fake_stream):
            self.client.post(
                reverse('demo:a2ui_ask'),
                data=json.dumps({**requested, 'stream_prose': True,
                                 'follow_ups': True}),
                content_type='application/json',
                HTTP_ACCEPT='text/event-stream',
            )

        self.assertEqual(len(sent), 1)
        self.assertEqual(set(sent[0]) - set(requested),
                         {'stream_prose', 'follow_ups'})
        self.assertLessEqual(set(sent[0]), APPROVED_REQUEST_FIELDS)

    def test_an_unknown_field_is_refused_before_anything_is_spent(self):
        response = self.client.post(
            reverse('demo:a2ui_ask'),
            data=json.dumps({'chip': 'meds', 'hadm_id': 90000009,
                             'temperature': 0.2}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('temperature', response.json()['error'])


class SiblingContractTests(SimpleTestCase):
    """The constants both repositories hold, checked against each other.

    Skipped when the sibling is not checked out. That is the point of the guard:
    the parity is verified wherever both repositories exist, and the suite still
    runs on a runner that has one.
    """

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_the_question_ceiling_is_the_same_number_in_both(self):
        ceiling = ast.literal_eval(_assignment(AGENT_HTTP, 'MAX_QUESTION_CHARS'))

        self.assertEqual(ceiling, MAX_QUESTION_CHARS)

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_the_chip_vocabulary_is_the_same_words_in_both(self):
        self.assertEqual(set(CHIP_NAMES),
                         _declared_names(AGENT_QUESTIONS, 'CHIP_QUESTIONS'))

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_every_core_tool_is_a_tool_the_server_registers(self):
        """The drift this file exists for. A core tool that is not served can never
        fail, so its absence from the outage rule is invisible."""
        self.assertLessEqual(CORE_TOOLS, _registered_tools(MCP_SERVER))

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_the_agent_admits_every_field_this_proxy_forwards(self):
        """`turns` is the one forwarded field a browser never sends, so it is
        admitted by the agent's request schema rather than by this repository's,
        which admits only what a browser may ask for. `conversation_id`,
        `asked`, and `new_thread` are consumed locally in Django."""
        accepted = _declared_names(AGENT_CONTRACTS, 'ACCEPTED_REQUEST_FIELDS')

        self.assertIn('turns', accepted)
        self.assertLessEqual(APPROVED_REQUEST_FIELDS - {'conversation_id', 'asked', 'new_thread'},
                             accepted)

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_the_replay_bounds_are_the_same_numbers_in_both(self):
        """`conversations.py` windows a replay to what the agent accepts, and the
        window is this repository's own literals.

        The failure is asymmetric and silent until it bites: sending more turns
        than the agent admits is a `413 too_many_turns`, so a thread that has been
        working stops working at the turn where the two numbers part — for every
        account, with both suites green. Guarded by the sibling checkout, like the
        ceiling and the chip vocabulary beside it.
        """
        for name, ours in (
            ('MAX_REPLAYED_TURNS', MAX_REPLAYED_TURNS),
            ('MAX_REPLAYED_TOOL_CALLS', MAX_REPLAYED_TOOL_CALLS),
            ('MAX_TURN_ANSWER_CHARS', MAX_TURN_ANSWER_CHARS),
        ):
            with self.subTest(bound=name):
                self.assertEqual(
                    ast.literal_eval(_assignment(AGENT_CONTRACTS, name)), ours,
                    f'{name} disagrees with the agent',
                )

    @skipUnless(HAS_SIBLING, NO_SIBLING)
    def test_the_policy_refusals_are_a_subset_of_what_the_agent_can_say(self):
        spoken = {
            node.value
            for path in sorted((SIBLING / 'services' / 'agent').rglob('*.py'))
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }

        self.assertLessEqual(POLICY_REFUSALS, spoken)
