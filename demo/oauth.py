"""First-party OAuth 2.0 / OpenID Connect (PKCE + state) for Google and Microsoft."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import views as auth_views
from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET

from content.models import FunnelEvent
from content.telemetry import (
    client_ip,
    hash_client_ip,
    is_bot_request,
    is_staff_excluded,
    record_funnel_event,
)

from .models import Profile, SocialAccount
from .provisioning import can_provision_new_account, provision_demo_quota

logger = logging.getLogger(__name__)

PROVIDERS = {
    SocialAccount.PROVIDER_GOOGLE: {
        'label': 'Google',
        'authorize_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'userinfo_url': 'https://openidconnect.googleapis.com/v1/userinfo',
        'scope': 'openid email profile',
    },
    SocialAccount.PROVIDER_MICROSOFT: {
        'label': 'Microsoft',
        'authorize_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
        'token_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/token',
        'userinfo_url': 'https://graph.microsoft.com/oidc/userinfo',
        'scope': 'openid email profile',
    },
}


def provider_credentials(provider: str) -> tuple[str, str]:
    """Return (client_id, client_secret) configured for an OAuth provider."""
    if provider == SocialAccount.PROVIDER_GOOGLE:
        return settings.OAUTH_GOOGLE_CLIENT_ID, settings.OAUTH_GOOGLE_CLIENT_SECRET
    if provider == SocialAccount.PROVIDER_MICROSOFT:
        return settings.OAUTH_MICROSOFT_CLIENT_ID, settings.OAUTH_MICROSOFT_CLIENT_SECRET
    return '', ''


def is_provider_configured(provider: str) -> bool:
    client_id, client_secret = provider_credentials(provider)
    return bool(client_id and client_secret)


def login_oauth_context() -> dict:
    """Context shared with registration/login.html for social buttons."""
    google_ready = is_provider_configured(SocialAccount.PROVIDER_GOOGLE)
    microsoft_ready = is_provider_configured(SocialAccount.PROVIDER_MICROSOFT)
    return {
        'google_configured': google_ready,
        'microsoft_configured': microsoft_ready,
        'show_google': settings.DEBUG or google_ready,
        'show_microsoft': settings.DEBUG or microsoft_ready,
        'credit_limit': settings.DEMO_CREDIT_LIMIT,
    }


def _safe_next_url(request, raw_next: str | None) -> str:
    default_url = reverse('demo:a2ui_console')
    candidate = (raw_next or '').strip()
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return default_url


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def _unique_username(provider: str, uid: str) -> str:
    User = get_user_model()
    prefix = provider[0]
    digest = hashlib.sha256(f'{provider}:{uid}'.encode('utf-8')).hexdigest()[:14]
    candidate = f'{prefix}_{digest}'
    suffix = 1
    while User.objects.filter(username=candidate).exists():
        suffix += 1
        candidate = f'{prefix}_{digest[:11]}_{suffix}'
    return candidate


def _split_name(display_name: str) -> tuple[str, str]:
    parts = display_name.split(None, 1)
    if not parts:
        return '', ''
    first = parts[0][:150]
    last = parts[1][:150] if len(parts) > 1 else ''
    return first, last


class DemoLoginView(auth_views.LoginView):
    """Public login view adding Google & Microsoft OAuth context alongside issued login."""

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(login_oauth_context())
        return ctx


@require_GET
def oauth_start(request, provider: str):
    """Initiate an Authorization Code + PKCE redirect to Google or Microsoft."""
    cfg = PROVIDERS.get(provider)
    if cfg is None:
        raise Http404('Unknown OAuth provider.')

    if not is_bot_request(request) and not is_staff_excluded(request):
        record_funnel_event(
            request,
            FunnelEvent.EVENT_OAUTH_START,
            path=request.path,
            metadata={'provider': provider},
        )

    if not is_provider_configured(provider):
        messages.info(
            request,
            f"{cfg['label']} sign-in is not configured in this environment yet.",
        )
        return redirect('login')

    ip_hash = hash_client_ip(client_ip(request))
    rate_key = f'oauth-start:{ip_hash}'
    count = cache.get(rate_key, 0)
    if count >= settings.OAUTH_START_MAX_PER_WINDOW:
        form = DemoLoginView.form_class(request)
        ctx = {
            'form': form,
            'next': _safe_next_url(request, request.GET.get('next')),
            'oauth_error': 'Too many sign-in attempts. Please wait a few minutes and try again.',
            **login_oauth_context(),
        }
        return render(request, 'registration/login.html', ctx, status=429)
    cache.set(rate_key, count + 1, settings.OAUTH_START_WINDOW_SECONDS)

    client_id, _ = provider_credentials(provider)
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(48)
    safe_next = _safe_next_url(request, request.GET.get('next'))

    request.session['oauth_pending'] = {
        'provider': provider,
        'state': state,
        'code_verifier': code_verifier,
        'next': safe_next,
    }

    redirect_uri = request.build_absolute_uri(reverse('oauth_callback', args=[provider]))
    params = {
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': cfg['scope'],
        'state': state,
        'code_challenge': _pkce_challenge(code_verifier),
        'code_challenge_method': 'S256',
        'prompt': 'select_account',
    }
    return redirect(f"{cfg['authorize_url']}?{urlencode(params)}")


@require_GET
def oauth_callback(request, provider: str):
    """Verify state, exchange authorization code + PKCE verifier, provision quota, and sign in."""
    cfg = PROVIDERS.get(provider)
    if cfg is None:
        raise Http404('Unknown OAuth provider.')

    if not is_provider_configured(provider):
        messages.info(
            request,
            f"{cfg['label']} sign-in is not configured in this environment yet.",
        )
        return redirect('login')

    pending = request.session.pop('oauth_pending', None)

    if request.GET.get('error'):
        messages.info(request, f"{cfg['label']} sign-in was cancelled.")
        return redirect('login')

    code = request.GET.get('code', '').strip()
    state = request.GET.get('state', '')
    if (
        not isinstance(pending, dict)
        or pending.get('provider') != provider
        or not code
        or not state
        or not secrets.compare_digest(str(pending.get('state', '')), state)
    ):
        messages.error(request, 'Your sign-in session expired or did not match. Please try again.')
        return redirect('login')

    client_id, client_secret = provider_credentials(provider)
    redirect_uri = request.build_absolute_uri(reverse('oauth_callback', args=[provider]))

    try:
        token_resp = requests.post(
            cfg['token_url'],
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': redirect_uri,
                'client_id': client_id,
                'client_secret': client_secret,
                'code_verifier': pending.get('code_verifier', ''),
            },
            headers={'Accept': 'application/json'},
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning('oauth %s token exchange failed: %s', provider, exc)
        messages.error(request, f"Could not complete {cfg['label']} sign-in. Please try again.")
        return redirect('login')

    if token_resp.status_code != 200:
        logger.warning('oauth %s token status=%s', provider, token_resp.status_code)
        messages.error(request, f"Could not complete {cfg['label']} sign-in. Please try again.")
        return redirect('login')

    try:
        access_token = token_resp.json().get('access_token', '')
    except ValueError:
        access_token = ''
    if not access_token:
        messages.error(request, f"Could not complete {cfg['label']} sign-in. Please try again.")
        return redirect('login')

    try:
        info_resp = requests.get(
            cfg['userinfo_url'],
            headers={
                'Authorization': f'Bearer {access_token}',
                'Accept': 'application/json',
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning('oauth %s userinfo failed: %s', provider, exc)
        messages.error(request, f"Could not read your {cfg['label']} profile. Please try again.")
        return redirect('login')

    if info_resp.status_code != 200:
        logger.warning('oauth %s userinfo status=%s', provider, info_resp.status_code)
        messages.error(request, f"Could not read your {cfg['label']} profile. Please try again.")
        return redirect('login')

    try:
        claims = info_resp.json()
    except ValueError:
        claims = {}

    uid = str(claims.get('sub') or '').strip()
    email = str(claims.get('email') or claims.get('preferred_username') or '').strip().lower()
    display_name = str(claims.get('name') or '').strip()

    if not uid:
        messages.error(request, f"{cfg['label']} did not return a user identifier. Please try again.")
        return redirect('login')

    if provider == SocialAccount.PROVIDER_GOOGLE and claims.get('email_verified') is False:
        messages.error(request, 'Please sign in with a verified Google email address.')
        return redirect('login')

    safe_next = _safe_next_url(request, pending.get('next'))
    social = (
        SocialAccount.objects.select_related('user')
        .filter(provider=provider, provider_uid=uid)
        .first()
    )

    if social is not None:
        user = social.user
        if not user.is_active:
            messages.error(request, 'This account is inactive.')
            return redirect('login')
        social.last_login_at = timezone.now()
        if email and email != social.email:
            social.email = email[:254]
            social.save(update_fields=['email', 'last_login_at'])
        else:
            social.save(update_fields=['last_login_at'])
        if display_name:
            profile = Profile.for_user(user)
            if profile.display_name != display_name[:150]:
                profile.display_name = display_name[:150]
                profile.save(update_fields=['display_name'])
        provision_demo_quota(user)
    else:
        if not can_provision_new_account():
            messages.error(
                request,
                'Self-service demo capacity has been reached. Email dan@danielmherman.com for access.',
            )
            return redirect('login')

        User = get_user_model()
        first_name, last_name = _split_name(display_name)
        with transaction.atomic():
            user = User(
                username=_unique_username(provider, uid),
                email=email[:254],
                first_name=first_name,
                last_name=last_name,
            )
            user.set_unusable_password()
            user.save()
            SocialAccount.objects.create(
                user=user,
                provider=provider,
                provider_uid=uid,
                email=email[:254],
            )
            if display_name:
                Profile.objects.create(user=user, display_name=display_name[:150])
            provision_demo_quota(user)

    auth_login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(safe_next)
