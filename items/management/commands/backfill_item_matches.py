from django.core.management.base import BaseCommand

from items.matching import backfill_item_matches


class Command(BaseCommand):
    help = "Create missing notifications for similar valid lost/found items."

    def handle(self, *args, **options):
        created = backfill_item_matches()
        self.stdout.write(self.style.SUCCESS(f"Created {created} item-match notifications."))
