from django.urls import path

from . import raster_views

urlpatterns = [
    path("fingerprint/", raster_views.fingerprint, name="raster_fingerprint"),
    path("drafts/", raster_views.drafts, name="raster_drafts"),
    path("drafts/<int:pk>/", raster_views.draft_detail_view, name="raster_draft_detail"),
    path("drafts/<int:pk>/save/", raster_views.draft_save, name="raster_draft_save"),
    path("drafts/<int:pk>/validate/", raster_views.draft_validate, name="raster_draft_validate"),
    path("drafts/<int:pk>/approve/", raster_views.draft_approve, name="raster_draft_approve"),
    path("drafts/<int:pk>/revert/", raster_views.draft_revert, name="raster_draft_revert"),
    path("drafts/<int:pk>/revisions/", raster_views.draft_revisions, name="raster_draft_revisions"),
    path(
        "drafts/<int:pk>/revisions/<int:number>/",
        raster_views.draft_revision_detail,
        name="raster_draft_revision_detail",
    ),
    path("drafts/<int:pk>/diff/", raster_views.draft_diff, name="raster_draft_diff"),
    path(
        "drafts/<int:pk>/review-payload/",
        raster_views.draft_review_payload,
        name="raster_draft_review_payload",
    ),
]
