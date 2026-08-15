from django.contrib import admin
from .models import RoomCategory, Room

@admin.register(RoomCategory)
class RoomCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'hotel', 'base_price', 'capacity')
    list_filter = ('hotel',)
    search_fields = ('name', 'hotel__name')

@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ('room_number', 'category', 'hotel', 'operational_status')
    list_filter = ('hotel', 'operational_status', 'category')
    search_fields = ('room_number', 'hotel__name')