from django.conf import settings
from django.db import models


class Experiment(models.Model):
    title = models.CharField(max_length=120)
    summary = models.TextField()
    source = models.TextField(blank=True)
    pages = models.JSONField(default=list)
    netlist = models.TextField()
    config = models.JSONField(default=dict)
    questions = models.JSONField(default=list)
    readings = models.JSONField(default=list)
    simulation = models.JSONField(default=dict)
    published = models.BooleanField(default=False)
    grouped = models.BooleanField(default=False)
    mode = models.CharField(max_length=16, default="practice")
    policy = models.JSONField(default=dict)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    updated = models.DateTimeField(auto_now=True)


class LabAssignment(models.Model):
    title = models.CharField(max_length=160)
    summary = models.TextField(blank=True)
    source = models.TextField(blank=True)
    pages = models.JSONField(default=list)
    config = models.JSONField(default=dict)
    mode = models.CharField(max_length=16, default="practice")
    policy = models.JSONField(default=dict)
    published = models.BooleanField(default=False)
    archived = models.BooleanField(default=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)


class LabSection(models.Model):
    assignment = models.ForeignKey(
        LabAssignment, related_name="sections", on_delete=models.CASCADE
    )
    experiment = models.ForeignKey(
        Experiment, related_name="section_links", on_delete=models.CASCADE
    )
    order = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=160)
    figure = models.CharField(max_length=120, blank=True)
    source_page = models.PositiveIntegerField(null=True, blank=True)
    required = models.BooleanField(default=True)
    approved = models.BooleanField(default=False)
    incomplete_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["order", "id"]


class AssignmentProgress(models.Model):
    assignment = models.ForeignKey(
        LabAssignment, related_name="progress_entries", on_delete=models.CASCADE
    )
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    active_section = models.ForeignKey(
        LabSection, null=True, blank=True, on_delete=models.SET_NULL
    )
    notes = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "student"], name="one_assignment_per_student"
            )
        ]


class Session(models.Model):
    lab = models.ForeignKey(Experiment, related_name="sessions", on_delete=models.CASCADE)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    progress = models.JSONField(default=dict)
    analysis = models.JSONField(default=dict)
    bode = models.JSONField(default=list)
    notes = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    help_log = models.JSONField(default=list)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["lab", "student"], name="one_lab_per_student")
        ]


class Measurement(models.Model):
    session = models.ForeignKey(Session, related_name="entries", on_delete=models.CASCADE)
    idx = models.PositiveIntegerField()
    value = models.FloatField()
    expected = models.FloatField()
    error = models.FloatField(null=True)
    status = models.CharField(max_length=12)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class BodeStudioSession(models.Model):
    """Persistent Experimental Bode Studio state isolated per user and lab context."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="bode_studio_sessions",
    )
    experiment = models.ForeignKey(
        Experiment,
        on_delete=models.CASCADE,
        related_name="bode_studio_sessions",
    )
    assignment = models.ForeignKey(
        LabAssignment,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="bode_studio_sessions",
    )
    section = models.ForeignKey(
        LabSection,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="bode_studio_sessions",
    )
    context_key = models.CharField(max_length=64, default="standalone")
    state = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "experiment", "context_key"],
                name="one_bode_studio_context",
            )
        ]
        indexes = [models.Index(fields=["experiment", "updated_at"])]
