# Generated manually for the persistent raster review draft system.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("lab", "0003_practice_exam_modes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="RasterReviewDraft",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("title", models.CharField(max_length=200)),
                ("source_name", models.CharField(blank=True, max_length=255)),
                ("source_fingerprint", models.CharField(db_index=True, max_length=64)),
                ("page", models.PositiveIntegerField(default=1)),
                ("figure_identity", models.CharField(max_length=200)),
                ("original_figure", models.JSONField(default=dict)),
                ("original_graph", models.JSONField(default=dict)),
                ("original_digest", models.CharField(max_length=64)),
                ("edited_graph", models.JSONField(default=dict)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("incomplete", "Incomplete"),
                            ("editing", "Editing"),
                            ("validation_required", "Validation required"),
                            ("ready_for_review", "Ready for review"),
                            ("instructor_approved", "Instructor approved"),
                        ],
                        default="incomplete",
                        max_length=24,
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1)),
                ("validation", models.JSONField(default=dict)),
                ("validated_revision", models.PositiveIntegerField(default=0)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("approved_revision", models.PositiveIntegerField(blank=True, null=True)),
                ("approved_payload", models.JSONField(default=dict)),
                ("created", models.DateTimeField(auto_now_add=True)),
                ("updated", models.DateTimeField(auto_now=True)),
                (
                    "approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="approved_raster_reviews",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "author",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="raster_review_drafts",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-updated", "-id"],
            },
        ),
        migrations.CreateModel(
            name="RasterReviewRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("number", models.PositiveIntegerField()),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("detected", "Detected"),
                            ("manual", "Manual save"),
                            ("auto", "Auto save"),
                            ("revert", "Revert"),
                        ],
                        default="manual",
                        max_length=16,
                    ),
                ),
                ("status", models.CharField(default="incomplete", max_length=24)),
                ("edited_graph", models.JSONField(default=dict)),
                ("validation", models.JSONField(default=dict)),
                ("approved", models.BooleanField(default=False)),
                ("note", models.CharField(blank=True, max_length=300)),
                ("created", models.DateTimeField(auto_now_add=True)),
                (
                    "draft",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="revisions",
                        to="lab.rasterreviewdraft",
                    ),
                ),
            ],
            options={
                "ordering": ["-number", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="rasterreviewdraft",
            constraint=models.UniqueConstraint(
                fields=("author", "source_fingerprint", "page", "figure_identity"),
                name="unique_raster_figure_per_author_source",
            ),
        ),
        migrations.AddConstraint(
            model_name="rasterreviewrevision",
            constraint=models.UniqueConstraint(
                fields=("draft", "number"), name="unique_raster_revision_number"
            ),
        ),
        migrations.AddIndex(
            model_name="rasterreviewdraft",
            index=models.Index(
                fields=["author", "status"], name="lab_rasterr_author__e932be_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="rasterreviewdraft",
            index=models.Index(
                fields=["author", "source_fingerprint"],
                name="lab_rasterr_author__7871bb_idx",
            ),
        ),
    ]
