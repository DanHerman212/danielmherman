"""Management command to prune old FunnelEvent rows cleanly."""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from content.models import FunnelEvent


class Command(BaseCommand):
    help = 'Delete FunnelEvent rows older than --days (default 90).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=90,
            help='Retention window in days (must be >= 1). Default: 90.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Report how many rows would be deleted without deleting them.',
        )

    def handle(self, *args, **options):
        days = options['days']
        if days < 1:
            raise CommandError('--days must be at least 1.')

        cutoff = timezone.now() - timedelta(days=days)
        qs = FunnelEvent.objects.filter(created_at__lt=cutoff)
        count = qs.count()

        if options['dry_run']:
            self.stdout.write(
                f'dry-run: {count} funnel event(s) older than {days} day(s) would be deleted.'
            )
            return

        deleted, _ = qs.delete()
        self.stdout.write(
            f'deleted {deleted} funnel event(s) older than {days} day(s).'
        )
