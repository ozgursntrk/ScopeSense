from django.core.management.base import BaseCommand

from lab.analytics import weekly
from lab.integrations import telegram
from lab.models import Experiment


class Command(BaseCommand):
    help = "Print the seven-day summary. Delivery also requires ENABLE_TELEGRAM=1."

    def add_arguments(self, parser):
        parser.add_argument("--send", action="store_true")

    def handle(self, send, **kwargs):
        text = weekly(Experiment.objects.all())
        self.stdout.write(text)
        if send:
            telegram(text)
