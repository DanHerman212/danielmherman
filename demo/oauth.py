"""First-party OAuth 2.0 / OpenID Connect (PKCE + state) for Google, Microsoft, and GitHub."""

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
        'prompt': 'select_account',
    },
    SocialAccount.PROVIDER_MICROSOFT: {
        'label': 'Microsoft',
        'authorize_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
        'token_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/token',
        'userinfo_url': 'https://graph.microsoft.com/oidc/userinfo',
        'scope': 'openid email profile',
        'prompt': 'select_account',
    },
    SocialAccount.PROVIDER_GITHUB: {
        'label': 'GitHub',
        'authorize_url': 'https://github.com/login/oauth/authorize',
        'token_url': 'https://github.com/login/oauth/access_token',
        'userinfo_url': 'https://api.github.com/user',
        'emails_url': 'https://api.github.com/user/emails',
        'scope': 'read:user user:email',
    },
}

_USERNAME_PREFIX = {
    SocialAccount.PROVIDER_GOOGLE: 'g',
    SocialAccount.PROVIDER_MICROSOFT: 'm',
    SocialAccount.PROVIDER_GITHUB: 'gh',
}


def _github_headers(access_token: str) -> dict[str, str]:
    return {
        'Authorization': f'Bearer {access_token}',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'danielmherman-clinical-copilot',
    }


def provider_credentials(provider: str) -> tuple[str, str]:
    """Return (client_id, client_secret) configured for an OAuth provider."""
    if provider == SocialAccount.PROVIDER_GOOGLE:
        return settings.OAUTH_GOOGLE_CLIENT_ID, settings.OAUTH_GOOGLE_CLIENT_SECRET
    if provider == SocialAccount.PROVIDER_MICROSOFT:
        return settings.OAUTH_MICROSOFT_CLIENT_ID, settings.OAUTH_MICROSOFT_CLIENT_SECRET
    if provider == SocialAccount.PROVIDER_GITHUB:
        return settings.OAUTH_GITHUB_CLIENT_ID, settings.OAUTH_GITHUB_CLIENT_SECRET
    return '', ''


def is_provider_configured(provider: str) -> bool:
    client_id, client_secret = provider_credentials(provider)
    return bool(client_id and client_secret)


def login_oauth_context() -> dict:
    """Context shared with registration/login.html for social buttons."""
    google_ready = is_provider_configured(SocialAccount.PROVIDER_GOOGLE)
    microsoft_ready = is_provider_configured(SocialAccount.PROVIDER_MICROSOFT)
    github_ready = is_provider_configured(SocialAccount.PROVIDER_GITHUB)
    return {
        'google_configured': google_ready,
        'microsoft_configured': microsoft_ready,
        'github_configured': github_ready,
        'show_google': settings.DEBUG or google_ready,
        'show_microsoft': settings.DEBUG or microsoft_ready,
        'show_github': settings.DEBUG or github_ready,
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
    prefix = _USERNAME_PREFIX.get(provider, provider[0])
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
    """Public login view adding Google, Microsoft & GitHub OAuth context alongside issued login."""

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(login_oauth_context())
        return ctx


@require_GET
def oauth_start(request, provider: str):
    """Initiate an Authorization Code + PKCE redirect to the selected OAuth provider."""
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
    }
    if cfg.get('prompt'):
        params['prompt'] = cfg['prompt']
    return redirect(f"{cfg['authorize_url']}?{urlencode(params)}")


def _exchange_oauth_token(
    provider: str,
    cfg: dict,
    code: str,
    redirect_uri: str,
    code_verifier: str,
) -> str:
    """Exchange an authorization code + PKCE verifier for a provider access token."""
    client_id, client_secret = provider_credentials(provider)
    try:
        token_resp = requests.post(
            cfg['token_url'],
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': redirect_uri,
                'client_id': client_id,
                'client_secret': client_secret,
                'code_verifier': code_verifier,
            },
            headers={'Accept': 'application/json'},
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning('oauth %s token exchange failed: %s', provider, exc)
        return ''

    if token_resp.status_code != 200:
        logger.warning('oauth %s token status=%s', provider, token_resp.status_code)
        return ''

    try:
        return str(token_resp.json().get('access_token') or '').strip()
    except ValueError:
        return ''


def _fetch_github_verified_email(access_token: str, cfg: dict) -> str:
    """Return the user's primary verified (or fallback verified) GitHub email."""
    try:
        emails_resp = requests.get(
            cfg['emails_url'],
            headers=_github_headers(access_token),
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning('oauth github emails fetch failed: %s', exc)
        return ''

    if emails_resp.status_code != 200:
        logger.warning('oauth github emails status=%s', emails_resp.status_code)
        return ''

    try:
        entries = emails_resp.json()
    except ValueError:
        return ''

    if not isinstance(entries, list):
        return ''

    fallback_verified = ''
    for item in entries:
        if not isinstance(item, dict) or not item.get('verified'):
            continue
        address = str(item.get('email') or '').strip().lower()
        if not address:
            continue
        if item.get('primary'):
            return address
        if not fallback_verified:
            fallback_verified = address
    return fallback_verified


def _fetch_provider_identity(provider: str, cfg: dict, access_token: str) -> tuple[dict | None, str | None]:
    """Fetch normalized identity fields from the provider's userinfo endpoint."""
    headers = (
        _github_headers(access_token)
        if provider == SocialAccount.PROVIDER_GITHUB
        else {'Authorization': f'Bearer {access_token}', 'Accept': 'application/json'}
    )
    try:
        info_resp = requests.get(cfg['userinfo_url'], headers=headers, timeout=10)
    except requests.RequestException as exc:
        logger.warning('oauth %s userinfo failed: %s', provider, exc)
        return None, f"Could not read your {cfg['label']} profile. Please try again."

    if info_resp.status_code != 200:
        logger.warning('oauth %s userinfo status=%s', provider, info_resp.status_code)
        return None, f"Could not read your {cfg['label']} profile. Please try again."

    try:
        claims = info_resp.json()
    except ValueError:
        claims = {}
    if not isinstance(claims, dict):
        claims = {}

    if provider == SocialAccount.PROVIDER_GITHUB:
        raw_id = claims.get('id')
        uid = '' if raw_id is None else str(raw_id).strip()
        if not uid:
            return None, 'GitHub did not return a user identifier. Please try again.'
        display_name = str(claims.get('name') or claims.get('login') or '').strip()
        email = _fetch_github_verified_email(access_token, cfg)
        if not email:
            return None, 'Please sign in with a verified GitHub email address.'
        return {'uid': uid, 'email': email, 'display_name': display_name}, None

    uid = str(claims.get('sub') or '').strip()
    email = str(claims.get('email') or claims.get('preferred_username') or '').strip().lower()
    display_name = str(claims.get('name') or '').strip()
    if not uid:
        return None, f"{cfg['label']} did not return a user identifier. Please try again."
    if provider == SocialAccount.PROVIDER_GOOGLE and claims.get('email_verified') is False:
        return None, 'Please sign in with a verified Google email address.'
    return {'uid': uid, 'email': email, 'display_name': display_name}, None


def _resolve_social_user(provider: str, identity: dict) -> tuple[object | None, str | None]:
    """Look up an existing SocialAccount or provision a new quota-capped User."""
    uid = identity['uid']
    email = identity['email']
    display_name = identity['display_name']

    social = (
        SocialAccount.objects.select_related('user')
        .filter(provider=provider, provider_uid=uid)
        .first()
    )

    if social is not None:
        user = social.user
        if not user.is_active:
            return None, 'This account is inactive.'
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
        return user, None

    if not can_provision_new_account():
        return None, 'Self-service demo capacity has been reached. Email dan@danielmherman.com for access.'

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
    return user, None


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

    redirect_uri = request.build_absolute_uri(reverse('oauth_callback', args=[provider]))
    access_token = _exchange_oauth_token(
        provider,
        cfg,
        code,
        redirect_uri,
        pending.get('code_verifier', ''),
    )
    if not access_token:
        messages.error(request, f"Could not complete {cfg['label']} sign-in. Please try again.")
        return redirect('login')

    identity, identity_error = _fetch_provider_identity(provider, cfg, access_token)
    if identity_error or identity is None:
        messages.error(request, identity_error or f"Could not read your {cfg['label']} profile. Please try again.")
        return redirect('login')

    user, account_error = _resolve_social_user(provider, identity)
    if account_error or user is None:
        messages.error(request, account_error or 'Unable to complete sign-in.')
        return redirect('login')

    safe_next = _safe_next_url(request, pending.get('next'))
    auth_login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    return redirect(safe_next)
