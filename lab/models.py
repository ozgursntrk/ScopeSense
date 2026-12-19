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
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    updated = models.DateTimeField(auto_now=True)


class Session(models.Model):
    lab = models.ForeignKey(Experiment, related_name="sessions", on_delete=models.CASCADE)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    progress = models.JSONField(default=dict)
    analysis = models.JSONField(default=dict)
    bode = models.JSONField(default=list)
    notes = models.TextField(blank=True)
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
