# demo/urls.py
from django.urls import path

from . import guide_views, views

app_name = 'demo'

urlpatterns = [
    # The public front door — no login. The project page links here.
    path('', views.landing, name='landing'),
    # A2UI — the guarded application behind the front door.
    path('a2ui/', views.a2ui_console, name='a2ui_console'),
    path('a2ui/onboarding/dismiss/', views.dismiss_guide_onboarding,
         name='dismiss_guide_onboarding'),
    # The `@` selector's lookup, over the local patient table.
    path('a2ui/patients/', views.patient_autocomplete, name='patient_autocomplete'),
    path('a2ui/ask/', views.a2ui_ask, name='a2ui_ask'),
    # Conversation recall: the sidebar's thread list, one thread's stored turns,
    # and the two things a clinician may do to a thread of their own.
    path('a2ui/conversations/', views.conversation_history,
         name='conversation_history'),
    path('a2ui/conversations/<int:pk>/', views.conversation_detail,
         name='conversation_detail'),
    path('a2ui/conversations/<int:pk>/pin/', views.conversation_pin,
         name='conversation_pin'),
    path('a2ui/conversations/<int:pk>/delete/', views.conversation_delete,
         name='conversation_delete'),
    # How the reader rated a turn. Logged, not stored: see `views.feedback`.
    path('api/feedback/', views.feedback, name='feedback'),
    # Demo User Guide and Synthetic Patient Directory
    path('guide/', guide_views.guide, name='guide'),
    path('patients/', guide_views.patient_directory, name='patients'),
]
