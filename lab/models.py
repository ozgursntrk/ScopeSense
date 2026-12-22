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


class RasterReviewDraft(models.Model):
    """Teacher-owned persistent correction draft for one incomplete raster figure."""

    STATUS_INCOMPLETE = "incomplete"
    STATUS_EDITING = "editing"
    STATUS_VALIDATION_REQUIRED = "validation_required"
    STATUS_READY_FOR_REVIEW = "ready_for_review"
    STATUS_INSTRUCTOR_APPROVED = "instructor_approved"
    STATUS_CHOICES = [
        (STATUS_INCOMPLETE, "Incomplete"),
        (STATUS_EDITING, "Editing"),
        (STATUS_VALIDATION_REQUIRED, "Validation required"),
        (STATUS_READY_FOR_REVIEW, "Ready for review"),
        (STATUS_INSTRUCTOR_APPROVED, "Instructor approved"),
    ]

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="raster_review_drafts",
        on_delete=models.CASCADE,
    )
    title = models.CharField(max_length=200)
    source_name = models.CharField(max_length=255, blank=True)
    source_fingerprint = models.CharField(max_length=64, db_index=True)
    page = models.PositiveIntegerField(default=1)
    figure_identity = models.CharField(max_length=200)
    original_figure = models.JSONField(default=dict)
    original_graph = models.JSONField(default=dict)
    original_digest = models.CharField(max_length=64)
    edited_graph = models.JSONField(default=dict)
    status = models.CharField(
        max_length=24, choices=STATUS_CHOICES, default=STATUS_INCOMPLETE
    )
    revision = models.PositiveIntegerField(default=1)
    validation = models.JSONField(default=dict)
    validated_revision = models.PositiveIntegerField(default=0)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="approved_raster_reviews",
        on_delete=models.SET_NULL,
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_revision = models.PositiveIntegerField(null=True, blank=True)
    approved_payload = models.JSONField(default=dict)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["author", "source_fingerprint", "page", "figure_identity"],
                name="unique_raster_figure_per_author_source",
            )
        ]
        indexes = [
            models.Index(fields=["author", "status"]),
            models.Index(fields=["author", "source_fingerprint"]),
        ]


class RasterReviewRevision(models.Model):
    """Immutable snapshot of an edited raster draft graph at a revision number."""

    KIND_CHOICES = [
        ("detected", "Detected"),
        ("manual", "Manual save"),
        ("auto", "Auto save"),
        ("revert", "Revert"),
    ]

    draft = models.ForeignKey(
        RasterReviewDraft, related_name="revisions", on_delete=models.CASCADE
    )
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default="manual")
    status = models.CharField(max_length=24, default=RasterReviewDraft.STATUS_INCOMPLETE)
    edited_graph = models.JSONField(default=dict)
    validation = models.JSONField(default=dict)
    approved = models.BooleanField(default=False)
    note = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["draft", "number"], name="unique_raster_revision_number"
            )
        ]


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


class StudyNote(models.Model):
    """What the tutor remembers about one student and one circuit after a Study session."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    lab = models.ForeignKey(Experiment, related_name="study_notes", on_delete=models.CASCADE)
    missing = models.CharField(max_length=160, blank=True)  # the idea that was not there yet
    log = models.JSONField(default=list)  # one entry per finished session
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "lab"], name="one_note_per_lab")]
