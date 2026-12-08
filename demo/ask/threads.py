"""Which conversation a turn belongs to, and what it costs.

The policy, in one place, because every rule here has to be decided before a credit is
spent and none of them can be decided anywhere else:

  * a conversation is pinned to the patient it opened with;
  * one thread per patient — asking about the same patient twice continues one thread,
    and a browser that has lost its place must not open a second;
  * a thread past its retention window is refused even if the sweep has not reached it;
  * a thread whose turns are spent is refused rather than quietly replaced;
  * a conversation belonging to somebody else is reported exactly as one that does not
    exist, because the difference is not the caller's business.
"""

from __future__ import annotations

from django.http import JsonResponse
from django.utils import timezone
from django.db.models import F

from ..models import Conversation

# What a caller is told when a conversation has spent its turns. It names the way
# forward rather than only the refusal: the ceiling exists to bound what one
# credit buys, not to end the conversation for the user.
CONVERSATION_FULL = (
    'This conversation has reached its 20-turn limit. '
    'Start a new conversation to keep asking about this patient (uses 1 credit).'
)


def open_conversation(user, hadm_id):
    """Create a fresh conversation thread pinned to `hadm_id` after quota is claimed."""
    return Conversation.objects.create(user=user, patient_id=hadm_id)


def resolve_conversation(request, payload, hadm_id):
    """The conversation this request continues, and whether a credit must be claimed.

    Returns `(conversation, needs_credit, error)`.

    `conversation` is created later via `open_conversation` once quota is actually
    claimed, so an exhausted account (HTTP 429) leaves zero orphan threads behind.

    Rules enforced here before any credit is consumed:
      * every request belongs to a patient (`hadm_id`);
      * one live thread per patient while it has turns remaining (continuing a
        paid thread with `turn_count >= 1` costs 0 extra credits, while retrying an
        unpaid 0-turn thread still claims 1 credit);
      * a thread past its retention window or turn limit is refused everywhere,
        including when `conversation_id` is omitted;
      * only when the latest thread has hit the turn ceiling and the caller passes
        `new_thread=True` does a request open a fresh thread (for 1 new credit).
    """
    new_thread = payload.get('new_thread') is True
    raw = payload.get('conversation_id')
    if raw is None:
        existing = (
            Conversation.objects
            .filter(user=request.user, patient_id=hadm_id,
                    expires_at__gt=timezone.now())
            .order_by('-created_at')
            .first()
        )
        if existing is None:
            return None, True, None
        if existing.has_capacity:
            return existing, existing.turn_count == 0, None
        if new_thread:
            return None, True, None
        return None, False, JsonResponse({
            'error': 'conversation_full',
            'message': CONVERSATION_FULL,
        }, status=409)

    try:
        pk = int(raw)
    except (TypeError, ValueError):
        return None, False, JsonResponse(
            {'error': 'conversation_id must be an integer.'}, status=400)

    conversation = Conversation.objects.filter(pk=pk, user=request.user).first()
    if conversation is None:
        return None, False, JsonResponse({
            'error': 'unknown_conversation',
            'message': 'That conversation does not exist. Start a new one.',
        }, status=404)
    if conversation.is_expired:
        # Belt as well as braces: the sweep is the thing that removes expired
        # conversations, and this is the check that makes the retention promise
        # hold for a request that arrives before the next sweep runs.
        return None, False, JsonResponse({
            'error': 'conversation_expired',
            'message': 'That conversation has expired. Start a new one.',
        }, status=409)
    if hadm_id is not None and conversation.patient_id != hadm_id:
        return None, False, JsonResponse({
            'error': 'conversation_patient_mismatch',
            'message': 'That conversation is about another patient. Start a new '
                       'one.',
        }, status=409)
    if not conversation.has_capacity:
        if new_thread:
            return None, True, None
        return None, False, JsonResponse({
            'error': 'conversation_full',
            'message': CONVERSATION_FULL,
        }, status=409)
    return conversation, conversation.turn_count == 0, None


def record_turn(conversation):
    """Count a turn that produced an answer.

    Only a turn that produced an answer counts, which is what makes the ceiling
    a limit on answers rather than on attempts: a failed first turn keeps its
    credit and its place, and the retry is the first successful turn.
    """
    if conversation is None:
        return
    Conversation.objects.filter(pk=conversation.pk).update(
        turn_count=F('turn_count') + 1, last_turn_at=timezone.now()
    )
