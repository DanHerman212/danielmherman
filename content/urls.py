# content/urls.py
from django.urls import path

from . import views

urlpatterns = [
    path('robots.txt', views.robots_txt, name='robots_txt'),
    path('', views.HomeView.as_view(), name='home'),
    path('category/<str:category>/', views.CategoryView.as_view(), name='category'),
    path('articles/', views.ArticleListView.as_view(), name='articles'),
    path('article/<slug:slug>/preview/', views.ArticlePreviewView.as_view(), name='article_preview'),
    path('article/<slug:slug>/', views.ArticleDetailView.as_view(), name='article_detail'),
    path('resume/', views.ResumeView.as_view(), name='resume'),
    path('resume/pdf/', views.resume_pdf, name='resume_pdf'),
    path('telemetry/event/', views.telemetry_event, name='telemetry_event'),
    path('videos/<str:filename>', views.showcase_video, name='showcase_video'),
    path('projects/', views.ProjectListView.as_view(), name='projects'),
    path('projects/<slug:slug>/preview/', views.ProjectPreviewView.as_view(), name='project_preview'),
    path('projects/<slug:slug>/<slug:section>/', views.ProjectSectionView.as_view(), name='project_section'),
    path('projects/<slug:slug>/', views.ProjectDetailView.as_view(), name='project_detail'),
    path('contact/', views.ContactView.as_view(), name='contact'),
    path('privacy/', views.PrivacyPolicyView.as_view(), name='privacy'),
    path('terms/', views.TermsOfServiceView.as_view(), name='terms'),
]