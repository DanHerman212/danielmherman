"""Account provisioning and quota initialization for self-service demo accounts."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model

from .models import DemoQuota


def active_demo_account_count() -> int:
    """Return the count of non-staff user accounts subject to the global demo cap."""
    User = get_user_model()
    return User.objects.filter(is_staff=False, is_superuser=False).count()


def can_provision_new_account() -> bool:
    """Return True if registering another self-service account stays under DEMO_MAX_ACCOUNTS."""
    return active_demo_account_count() < settings.DEMO_MAX_ACCOUNTS


def provision_demo_quota(user, limit: int | None = None) -> DemoQuota:
    """Idempotently ensure `user` has a DemoQuota initialized with the default allowance."""
    credit_limit = settings.DEMO_CREDIT_LIMIT if limit is None else limit
    quota, _ = DemoQuota.objects.get_or_create(
        user=user,
        defaults={'daily_limit': credit_limit},
    )
    return quota
