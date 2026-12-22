from django.urls import include, path
from django.views.generic import TemplateView

from lab import rc_preview, teach, views
from lab.tutor import api as tutor

urlpatterns = [
    path("", TemplateView.as_view(template_name="bench.html")),
    path("classic/", TemplateView.as_view(template_name="index.html")),
    path("api/tutor/", tutor.home),
    path("api/tutor/ask/", tutor.ask),
    path("api/tutor/hear/", tutor.hear),
    path("api/tutor/say/", tutor.say),
    path("api/tutor/game/", tutor.play),
    path("api/tutor/drawing/<int:pk>/", tutor.drawing),
    path("api/tutor/<slug:key>/ask/", tutor.ask),
    path("api/tutor/<slug:key>/<slug:action>/", tutor.lab),
    path("api/teach/", teach.home),
    path("api/teach/exam/", teach.exam),
    path("api/teach/exam/<slug:action>/", teach.exam),
    path("api/teach/<int:pk>/<slug:action>/", teach.change),
    path("api/login/", views.Login.as_view()),
    path("api/validation/",views.validation),
    path("api/labs/", views.labs),
    path("api/assignments/", views.assignments_list),
    path("api/assignments/create/", views.assignment_create),
    path("api/assignments/<int:pk>/", views.assignment_view),
    path("api/assignments/<int:pk>/section/<int:section_pk>/", views.assignment_section),
    path("api/assignments/<int:pk>/<str:action>/", views.assignment_action),
    path("api/studio/<str:action>/", views.studio),
    path("api/raster/", include("lab.raster_urls")),
    path("api/labs/<int:pk>/", views.detail),
    path("api/labs/<int:pk>/rc-preview/", rc_preview.preview),
    path("api/labs/<int:pk>/<str:action>/", views.act),
]
