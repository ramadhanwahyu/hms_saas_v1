from django.contrib import admin
from .models import Hotel, Employee

@admin.register(Hotel)
class HotelAdmin(admin.ModelAdmin):
    list_display = ('name', 'phone', 'email', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('name', 'email', 'phone')

@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ('user', 'hotel', 'position')
    list_filter = ('hotel',)
    search_fields = ('user__username', 'user__first_name', 'hotel__name')