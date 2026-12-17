import time

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from campuslost.store_lost import cleanup_expired_found_listings


class Command(BaseCommand):
    help = "Beş saati dolan 'Bulundu' ilanlarını ve görsellerini temizler."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Temizliği arka planda aralıklı olarak tekrarla.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=60,
            help="--loop ile taramalar arasındaki saniye (varsayılan: 60).",
        )

    def handle(self, *args, **options):
        interval = options["interval"]
        if interval < 1:
            raise CommandError("--interval en az 1 saniye olmalıdır.")

        while True:
            close_old_connections()
            try:
                deleted = cleanup_expired_found_listings()
            except Exception as error:
                close_old_connections()
                if not options["loop"]:
                    raise
                self.stderr.write(self.style.ERROR(f"Temizlik başarısız: {error}"))
            else:
                if deleted:
                    self.stdout.write(f"{deleted} süresi dolmuş ilan/kayıt silindi.")
                elif not options["loop"]:
                    self.stdout.write("Süresi dolmuş ilan bulunamadı.")

            if not options["loop"]:
                break
            time.sleep(interval)
