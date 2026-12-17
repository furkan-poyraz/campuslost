"""Yönetim paneli kayıtları.

Projede şu an django.contrib.admin kurulu değildir; kayıtlar yalnızca admin
INSTALLED_APPS'e eklenirse yapılır, aksi halde bu modül zararsızca içe aktarılır.
"""

from django.apps import apps
from django.contrib import admin

from items.models import ClaimRequest, LostItemFinder, LostItemImage


class ClaimRequestAdmin(admin.ModelAdmin):
    list_display = ("item", "user", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("item__inventory_code", "item__item_name", "user__email")


class LostItemFinderAdmin(admin.ModelAdmin):
    list_display = ("listing", "finder", "created_at")
    search_fields = ("listing__item_name", "finder__email")


class LostItemImageAdmin(admin.ModelAdmin):
    list_display = ("listing", "image", "created_at")
    search_fields = ("listing__item_name",)


if apps.is_installed("django.contrib.admin"):
    admin.site.register(ClaimRequest, ClaimRequestAdmin)
    admin.site.register(LostItemFinder, LostItemFinderAdmin)
    admin.site.register(LostItemImage, LostItemImageAdmin)
