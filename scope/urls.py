from django.urls import path
from django.views.generic import TemplateView

from lab import views

urlpatterns = [
    path("", TemplateView.as_view(template_name="index.html")),
    path("api/login/", views.Login.as_view()),
    path("api/validation/",views.validation),
    path("api/labs/", views.labs),
    path("api/studio/<str:action>/", views.studio),
    path("api/labs/<int:pk>/", views.detail),
    path("api/labs/<int:pk>/<str:action>/", views.act),
]
