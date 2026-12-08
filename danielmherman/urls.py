# danielmherman/urls.py
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include

from demo import oauth as demo_oauth

urlpatterns = [
    # Admin off the default path (S1-05); env-configurable via ADMIN_PATH.
    path(f'{settings.ADMIN_PATH}/', admin.site.urls),
    path('ckeditor5/', include('django_ckeditor_5.urls')),
    # Login/logout + Social OAuth (Google & Microsoft, Phase 7).
    path('accounts/login/', demo_oauth.DemoLoginView.as_view(), name='login'),
    path(
        'accounts/staff-login/',
        auth_views.LoginView.as_view(template_name='registration/password_login.html'),
        name='staff_login',
    ),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('accounts/oauth/<str:provider>/start/', demo_oauth.oauth_start, name='oauth_start'),
    path('accounts/oauth/<str:provider>/callback/', demo_oauth.oauth_callback, name='oauth_callback'),
    path('demo/', include('demo.urls')),
    path('', include('content.urls'))
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Serve the LIVE static/ sources (not the collected staticfiles/) so dev
    # reflects edits without re-running collectstatic (S9-07).
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
