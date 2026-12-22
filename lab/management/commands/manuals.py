"""Create the whole lab course for the demo teacher. Safe to run at every start."""

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from lab import manuals


class Command(BaseCommand):
    help = "Create the EE315 labs and a mock exam, each circuit simulated with ngspice."

    def handle(self, **kwargs):
        teacher = User.objects.filter(username="instructor", is_staff=True).first()
        if teacher is None:
            self.stderr.write("Run the demo command first.")
            return
        for lab in [*manuals.LABS, manuals.MOCK_EXAM]:
            if manuals.place(teacher, lab):
                self.stdout.write(f"Added {lab['number']}, {len(lab['circuits'])} circuits")
