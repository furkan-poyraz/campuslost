"""Veri katmanı modülleri (store_*.py) için ortak hata sınıfı; web_store.py yeniden dışa aktarır."""


class IslemHatasi(Exception):
    """Kullanıcıya gösterilecek Türkçe iş kuralı hatası."""
