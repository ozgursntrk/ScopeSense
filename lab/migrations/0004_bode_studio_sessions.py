import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("lab", "0003_practice_exam_modes"),
    ]

    operations = [
        migrations.CreateModel(
            name="BodeStudioSession",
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
                (
                    "context_key",
                    models.CharField(default="standalone", max_length=64),
                ),
                ("state", models.JSONField(default=dict)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "assignment",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bode_studio_sessions",
                        to="lab.labassignment",
                    ),
                ),
                (
                    "experiment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bode_studio_sessions",
                        to="lab.experiment",
                    ),
                ),
                (
                    "section",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bode_studio_sessions",
                        to="lab.labsection",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bode_studio_sessions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "experiment", "context_key"),
                        name="one_bode_studio_context",
                    )
                ],
            },
        ),
        migrations.AddIndex(
            model_name="bodestudiosession",
            index=models.Index(
                fields=["experiment", "updated_at"],
                name="lab_bodestu_experim_9c1063_idx",
            ),
        ),
    ]
