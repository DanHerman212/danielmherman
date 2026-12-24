"""The demo patient cohort, per-user identity and usage quota, and the
conversation store.

The cohort is FULLY SYNTHETIC — hadm_id, age, sex, and everything the model
reads are generated values (synthetic_cohort.json), not real patient data.
Assigning names is part of the same deterministic synthetic generation; a
demo that appears to show real patients invites exactly the wrong question.

The name mapping is stored rather than generated at request time. Generated
names would change on every deploy, which breaks screenshots, a written demo
script, and any bug report that refers to a patient by name.
"""

import logging
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import F
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone

logger = logging.getLogger(__name__)


class DemoPatient(models.Model):
    class Sex(models.TextChoices):
        MALE = 'M', 'Male'
        FEMALE = 'F', 'Female'

    # The synthetic admission id (90000001+), and the key the MCP tool takes.
    # It is the natural primary key: reseeding must update a patient in place
    # rather than accumulate duplicates under new surrogate ids.
    hadm_id = models.BigIntegerField(primary_key=True)

    display_name = models.CharField(
        max_length=100,
        db_index=True,
        help_text='Synthetic. Never a real patient name.',
    )
    age = models.PositiveSmallIntegerField()
    sex = models.CharField(max_length=1, choices=Sex.choices)
    summary = models.CharField(
        max_length=255,
        help_text='Clinical descriptor. Must not hint at the predicted outcome.',
    )
    split_name = models.CharField(
        max_length=20,
        help_text='Source split. Demo patients must not be rows the model trained on.',
    )
    updated_at = models.DateTimeField(auto_now=True)
    objects = models.Manager()

    class Meta:
        ordering = ['display_name']
        verbose_name = 'demo patient'
        verbose_name_plural = 'demo patients'

    def __str__(self):
        return f'{self.display_name} (synthetic patient) — synthetic record {self.hadm_id}'


class DemoQuota(models.Model):
    """A per-user lifetime allowance of conversation request credits.

    Every new conversation costs a Gemini round trip and Vertex predictions, so
    the quota is a hard spend limit that does not reset overnight. It is
    enforced atomically in the database rather than in Python because concurrent
    requests from the same account must not both be allowed through on the same
    last credit.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='demo_quota',
    )
    # Kept as `daily_limit` in the schema so existing rows and manual overrides
    # configured in Django Admin are preserved without data migration risk.
    daily_limit = models.PositiveSmallIntegerField(
        default=20,
        verbose_name='Credit limit',
        help_text='Total request credits permitted for this account (does not reset).',
    )
    used = models.PositiveSmallIntegerField(default=0)
    # Refunds granted for failures that still incurred model spend (agent
    # timeout, downstream tool error). Capped by DEMO_REFUND_CAP so a request
    # engineered to always fail downstream cannot burn unmetered spend (S1-09).
    refunds = models.PositiveSmallIntegerField(default=0)
    # Retained as creation date metadata; no longer resets `used`.
    period_start = models.DateField(default=timezone.localdate)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'demo quota'
        verbose_name_plural = 'demo quotas'

    def __str__(self):
        return f'{self.user}: {self.used}/{self.daily_limit} credits used'

    @classmethod
    def consume(cls, user):
        """Claim one credit. Returns True if debited, or False if exhausted.

        Every write here is a single UPDATE with the arithmetic evaluated by
        the database so concurrent requests cannot race past the limit.
        """
        cls.objects.get_or_create(
            user=user,
            defaults={'daily_limit': settings.DEMO_CREDIT_LIMIT},
        )
        granted = cls.objects.filter(
            user=user, used__lt=F('daily_limit')
        ).update(used=F('used') + 1)
        return bool(granted)

    @classmethod
    def refund(cls, user, claimed=True, spent=True, trace=''):
        """Return a credit after a failure that was not the user's fault.

        `claimed` must be True only when this request debited a credit; follow-up
        turns inside an already-open conversation pass False so they cannot
        refund a credit they never spent.

        `spent=True` (the default) means the failed request still bought a
        Gemini round trip upstream. Those refunds are capped by DEMO_REFUND_CAP
        so a request engineered to always fail downstream cannot loop the quota
        (S1-09). Pass `spent=False` for provably-zero-spend failures (e.g.
        pre-dispatch refusals), which refund freely.

        Guarded by `used__gt=0` so a refund can never drive the counter negative.
        """
        if not claimed:
            return
        qs = cls.objects.filter(user=user, used__gt=0)
        if spent:
            cap = settings.DEMO_REFUND_CAP
            granted = qs.filter(refunds__lt=cap).update(
                used=F('used') - 1, refunds=F('refunds') + 1
            )
            if not granted:
                if cls.objects.filter(user=user, used__gt=0).exists():
                    logger.warning(
                        'refund refused: refund cap of %s reached trace=%s',
                        cap, trace or '-',
                    )
        else:
            qs.update(used=F('used') - 1)

    @classmethod
    def remaining(cls, user):
        quota = cls.objects.filter(user=user).first()
        if quota is None:
            return settings.DEMO_CREDIT_LIMIT
        return max(quota.daily_limit - quota.used, 0)


# --------------------------------------------------------------------------- #
# The conversation store (layer 8 — memory and session state).
#
# The policy these two models implement was settled on 2026-09-18 and is written
# out in the harness at
# docs/architecture/layer-08-memory-and-ux-strategy.md. In one paragraph:
#
#   * a conversation belongs to one account and one patient, and the patient is
#     pinned when it opens and cannot be changed afterwards;
#   * it lives for settings.DEMO_CONVERSATION_TTL_HOURS from the moment it is
#     created, and a sweep deletes what has expired — the sweep is a job, not
#     lazy expiry, because a row that is never read again is never swept by a
#     reader;
#   * a citation is stored as its identity (number, section, query) and not its
#     passage text, which is re-derived from the note on demand, so no clinical
#     note text accumulates in this database;
#   * tool calls are stored as the tool name and arguments plus any payload that
#     cannot be re-derived (the prediction scores). Retrieval payloads are
#     re-derived, which is what keeps passage text out of the store;
#   * deleting the account deletes its conversations, and the end of the
#     demonstration is a purge rather than an archive.
#
# What a conversation therefore holds is a clinician's typed question, the answer
# the agent produced, and references to the passages behind it — not the passages
# themselves.
# --------------------------------------------------------------------------- #


class Conversation(models.Model):
    """One working session between an account and one patient.

    The patient is pinned deliberately. Every request carries its own admission
    and isolation is enforced per request, so a conversation that could move
    between patients would let a follow-up be answered about someone other than
    the patient under discussion — a plausible answer about the wrong person.
    Asking about a different patient starts a new conversation.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='conversations',
    )
    patient = models.ForeignKey(
        DemoPatient,
        on_delete=models.CASCADE,
        related_name='conversations',
        help_text='Pinned at creation. Changing it is refused, not discouraged.',
    )
    created_at = models.DateTimeField(default=timezone.now)
    last_turn_at = models.DateTimeField(null=True, blank=True)
    # Held at the top of the sidebar. Ordering is a preference about the list, so
    # it belongs to the conversation rather than to the browser that set it.
    pinned = models.BooleanField(default=False)
    # A fixed window from creation rather than a sliding one: the retention
    # promise is then about how long a conversation may exist, not about how long
    # it may sit idle.
    expires_at = models.DateTimeField(db_index=True)
    turn_count = models.PositiveSmallIntegerField(
        default=0,
        help_text='User turns spent so far; the ceiling is a hard limit.',
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'conversation'
        verbose_name_plural = 'conversations'

    def __str__(self):
        return (f'conversation {self.pk} — {self.user} with '
                f'{self.patient.display_name}')

    def save(self, *args, **kwargs):
        if self.expires_at is None:
            self.expires_at = self.created_at + timedelta(
                hours=settings.DEMO_CONVERSATION_TTL_HOURS
            )
        if self.pk is not None:
            pinned = type(self).objects.filter(pk=self.pk).values_list(
                'patient_id', flat=True
            ).first()
            if pinned is not None and pinned != self.patient_id:
                raise ValueError(
                    'A conversation is pinned to the patient it opened with '
                    f'({pinned}); start a new conversation to ask about another '
                    'patient.'
                )
        super().save(*args, **kwargs)

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def has_capacity(self):
        """False once the turn ceiling is reached.

        The ceiling is a hard limit rather than a polite one: only the first
        turn of a conversation spends a credit, so the ceiling is the only bound
        on what one credit buys.
        """
        return self.turn_count < settings.DEMO_CONVERSATION_TURN_CEILING


class Turn(models.Model):
    """One question and the answer produced for it.

    A failed turn is still a turn: it carries the error, and it does not spend a
    turn from the ceiling unless the caller records one, so a conversation whose
    first turn failed keeps its state and its credit.
    """

    class Role(models.TextChoices):
        USER = 'user', 'User'
        AGENT = 'agent', 'Agent'

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='turns',
    )
    ordinal = models.PositiveSmallIntegerField()
    role = models.CharField(max_length=8, choices=Role.choices)
    # The question as it was PUT TO THE MODEL, which is not the same text as the
    # question the clinician asked: a chip or a command is composed into a full
    # prompt with the admission in it, and that composed prompt is what the agent
    # is sent and what the reply is an answer to. It is also what gets replayed,
    # so it is the one that has to survive.
    question = models.TextField(blank=True, default='')
    # The question as the CLINICIAN asked it — `/risk`, or the free text typed.
    # The console heads each turn with this, and it is stored rather than derived
    # because the composed prompt cannot be turned back into the command that
    # produced it without a second copy of the command vocabulary. Two fields
    # because the two readers want different things: the agent wants the prompt it
    # was asked, and the reader wants the words they used.
    asked = models.TextField(blank=True, default='')
    answer = models.TextField(blank=True, default='')
    # The model and the code revision that produced the answer, so a stored turn
    # can be explained after the code has moved on.
    model = models.CharField(max_length=64, blank=True, default='')
    code_revision = models.CharField(max_length=64, blank=True, default='')
    # The pointer to the Langfuse trace behind this answer. The run is where the
    # process is recorded — tool calls, timings, what the model was shown — and
    # this row is where the answer survives a deploy, so an operator reading a
    # conversation needs a way to reach the run instead of matching it by
    # timestamp.
    #
    # Empty is the normal state, not an error: tracing is a sink and runs
    # unconfigured, so the admin renders a link only when there is an id.
    # The two records also expire on different clocks — a trace can be swept
    # while its conversation is still inside its retention window — which makes
    # this a convenience for the trace's lifetime and not an evidence link.
    langfuse_trace_id = models.CharField(max_length=64, blank=True, default='')
    # Identities only: [{'cite': 1, 'section': 'hospital_course', 'query': '…'}].
    # The passage behind each is re-derived from the note on demand.
    #
    # Provenance, not a published field. It is kept because it records what the
    # agent resolved this turn against, at the revision that answered it, and that
    # is not recoverable once the index moves on. It is not republished in
    # `turn_payloads`: the console's references drawer lists `presentation`
    # references, which carry the label a reader clicks, and a second list of the
    # same facts with no reader is a second thing to keep correct.
    citations = models.JSONField(default=list, blank=True)
    # The composed A2UI payload for this turn — what the canvas drew, stored rather
    # than recomposed (Phase 3, 2026-10-14).
    #
    # Recall needs it. The canvas is composed by the agent from live evidence, so a
    # thread restored without this would be a transcript of the answer with none of
    # its artifacts: no risk widget, no medication grid, no citation markers. Storing
    # the composed payload restores the visual state without storing what it rests on
    # — the passages behind the citations are still re-derived from the corpus and
    # never land here, and the prediction score the widget drew is a display of a
    # result this turn already recorded.
    #
    # Empty is a real state and not a defect: a turn whose answer the surface did not
    # draw has no presentation, and a turn stored before this column existed has none
    # either. Both render as prose, which is what the answer column holds.
    presentation = models.JSONField(default=dict, blank=True)
    # {display number: array position}, turn-local — the agent's `citation_map`. The answer
    # column holds the prose a reader saw, and its `^[n]` markers are the PAGE's numbering:
    # settlement compacts them to `1..K` per turn so a reader is not shown a document with
    # holes in it. The array they point into keeps its own cumulative numbering, so the two
    # can only be reconciled by this map.
    #
    # Stored because it was not, and the cost was the whole thread: `replay_messages` hands
    # `restore_global_markers` the map, and with `None` it falls back to deleting every
    # numeric marker from the earlier answers. A follow-up was then written against a
    # transcript whose earlier turns cited nothing, so it cited nothing either, and the
    # model was never shown the pattern it was meant to imitate (2026-11-08).
    #
    # Empty is a real state: an answer that cites nothing has no map, and a turn stored
    # before this column existed has none either. Both read as "no numbers to translate",
    # which is what the replay did before the column existed.
    citation_map = models.JSONField(default=dict, blank=True)
    # [{'name': 'predict_readmission', 'args': {…}, 'payload': {…}}]. The payload
    # is kept only where it cannot be re-derived; retrieval results are left out
    # and resolved again on replay.
    tool_calls = models.JSONField(default=list, blank=True)
    # The guardrails that fired on this answer, by name. The agent returns them
    # and this store used to drop them, which left a guardrail's effect visible
    # and its cause not: an answer with a number missing could be traced to "a
    # guard acted" and no further. The names are not patient text — they are
    # codes like `risk_number_unsupported:0.14` — so keeping them costs nothing.
    guardrail_flags = models.JSONField(default=list, blank=True)
    error = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['ordinal']
        verbose_name = 'turn'
        verbose_name_plural = 'turns'
        constraints = [
            models.UniqueConstraint(
                fields=['conversation', 'ordinal'],
                name='unique_turn_ordinal_per_conversation',
            ),
        ]

    def __str__(self):
        return f'{self.ordinal}. conversation {self.conversation_id} ({self.role})'


class Profile(models.Model):
    """The application's view of a person, kept separate from how they signed in.

    Authentication is a local password today and a social identity later. Both
    land on the same `auth.User`; what differs is which fields can be filled.
    This model holds the two the shell actually needs — a display name and a
    picture — so the OAuth path can populate them from the provider without a
    migration to the user table and without any template changing what it reads.

    A blank field is the normal state for a password account, not an error:
    `name` and `initials` fall back, so the shell always has something to show.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    display_name = models.CharField(
        max_length=150,
        blank=True,
        help_text='Set from the provider on a social sign-in; otherwise blank.',
    )
    avatar_url = models.URLField(
        blank=True,
        help_text='Provider picture on a social sign-in. Empty renders initials.',
    )
    guide_onboarding_dismissed = models.BooleanField(
        default=False,
        help_text='True once the user has dismissed or followed the first-visit User Guide callout.',
    )

    class Meta:
        verbose_name = 'profile'
        verbose_name_plural = 'profiles'

    def __str__(self):
        return f'profile for {self.user.username}'

    @classmethod
    def for_user(cls, user):
        """The profile for `user`, created on first use.

        Lazy rather than signal-driven, matching `DemoQuota.consume`: a row
        exists because something asked for it. A signal would write a second row
        for every account the admin, the test suite or `createsuperuser` creates,
        for a page most of them will never open.
        """
        profile, _ = cls.objects.get_or_create(user=user)
        return profile

    @property
    def name(self):
        """What the shell calls this person.

        The provider's name wins when there is one; then the name Django already
        holds; then the username. That last fallback is why this returns
        something for every account rather than an empty string.
        """
        return self.display_name or self.user.get_full_name() or self.user.username

    @property
    def email(self):
        """The identifier the shell shows under the name.

        Accounts created by hand may carry no address, so the username stands in
        for one: the shell needs something to show, and the username is what the
        account is actually called.
        """
        return self.user.email or self.user.username

    @property
    def initials(self):
        """One or two letters for the avatar circle when there is no picture.

        Derived rather than stored: it is a rendering of `name`, so storing it
        would only create a second thing to keep in step.
        """
        parts = [part for part in self.name.replace('.', ' ').split() if part]
        if not parts:
            return '?'
        if len(parts) == 1:
            return parts[0][0].upper()
        return (parts[0][0] + parts[-1][0]).upper()


class SocialAccount(models.Model):
    """External OAuth 2.0 / OpenID Connect identity (Google or GitHub) linked to a User."""

    PROVIDER_GOOGLE = 'google'
    PROVIDER_GITHUB = 'github'
    PROVIDER_CHOICES = [
        (PROVIDER_GOOGLE, 'Google'),
        (PROVIDER_GITHUB, 'GitHub'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='social_accounts',
    )
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES, db_index=True)
    provider_uid = models.CharField(max_length=255)
    email = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_login_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-last_login_at']
        verbose_name = 'social account'
        verbose_name_plural = 'social accounts'
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'provider_uid'],
                name='unique_social_provider_uid',
            ),
        ]

    def __str__(self):
        return f'{self.provider}:{self.email or self.provider_uid} -> {self.user}'


_DEMO_CONFIG_CACHE_TTL_SECONDS = 15.0
_demo_config_cache_lock = threading.Lock()
_demo_config_cache_value = None
_demo_config_cache_expires_at = 0.0


class DemoConfig(models.Model):
    """Singleton runtime flag controlling public live-demo availability."""

    DEFAULT_PAUSED_TITLE = 'Live Demo Temporarily Paused'
    DEFAULT_PAUSED_MESSAGE = (
        'The live Enterprise Clinical Copilot demo is currently offline to '
        'conserve cloud compute. You can still watch the interactive workflow '
        'previews on the homepage, explore the 12-layer architecture and '
        'evaluation benchmarks, or email dan@danielmherman.com to request a '
        'live walkthrough.'
    )

    demo_enabled = models.BooleanField(
        default=True,
        help_text=(
            'Uncheck to pause the live demo, hide entrypoints across the '
            'site, and disable social OAuth sign-in.'
        ),
    )
    paused_title = models.CharField(
        max_length=120,
        default=DEFAULT_PAUSED_TITLE,
        help_text='Heading displayed on /accounts/login/ while the demo is paused.',
    )
    paused_message = models.TextField(
        default=DEFAULT_PAUSED_MESSAGE,
        help_text='Message displayed on /accounts/login/ while the demo is paused.',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'demo availability'
        verbose_name_plural = 'demo availability'

    def __str__(self):
        return 'Live Demo: Enabled' if self.demo_enabled else 'Live Demo: Paused'

    @classmethod
    def clear_cache(cls) -> None:
        """Invalidate the process-local production cache."""
        global _demo_config_cache_value, _demo_config_cache_expires_at
        with _demo_config_cache_lock:
            _demo_config_cache_value = None
            _demo_config_cache_expires_at = 0.0

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        type(self).clear_cache()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        type(self).clear_cache()

    @classmethod
    def get_solo(cls) -> 'DemoConfig':
        """Return the singleton DemoConfig, using a short TTL cache in production."""
        global _demo_config_cache_value, _demo_config_cache_expires_at
        if settings.IS_PRODUCTION:
            now = time.monotonic()
            with _demo_config_cache_lock:
                if _demo_config_cache_value is not None and now < _demo_config_cache_expires_at:
                    return _demo_config_cache_value

        default_config = cls(
            pk=1,
            demo_enabled=True,
            paused_title=cls.DEFAULT_PAUSED_TITLE,
            paused_message=cls.DEFAULT_PAUSED_MESSAGE,
        )
        try:
            config = cls.objects.filter(pk=1).first() or default_config
        except (OperationalError, ProgrammingError):
            return default_config

        if settings.IS_PRODUCTION:
            with _demo_config_cache_lock:
                _demo_config_cache_value = config
                _demo_config_cache_expires_at = time.monotonic() + _DEMO_CONFIG_CACHE_TTL_SECONDS
        return config

    @classmethod
    def is_demo_enabled(cls) -> bool:
        """True when the public live demo and social OAuth sign-in are enabled."""
        return bool(cls.get_solo().demo_enabled)

