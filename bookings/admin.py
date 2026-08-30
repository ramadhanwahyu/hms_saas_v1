from django.contrib import admin
from .models import Guest, Booking, BookingItem, Payment

@admin.register(Guest)
class GuestAdmin(admin.ModelAdmin):
    list_display = ('first_name', 'last_name', 'phone', 'identity_type', 'hotel')
    list_filter = ('hotel', 'identity_type')
    search_fields = ('first_name', 'last_name', 'phone', 'identity_number')

# INLINE: Agar bisa input Kamar langsung di halaman Booking
class BookingItemInline(admin.TabularInline):
    model = BookingItem
    extra = 1 # Menampilkan 1 baris kosong secara default

# INLINE: Agar bisa input Pembayaran langsung di halaman Booking
class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0 # Tidak menampilkan baris kosong kecuali di-klik 'Add'

@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ('booking_reference', 'guest', 'hotel', 'check_in_date', 'check_out_date', 'status', 'total_amount')
    list_filter = ('hotel', 'status', 'source', 'check_in_date')
    search_fields = ('booking_reference', 'guest__first_name', 'guest__last_name')
    readonly_fields = ('created_at',)
    
    # Memanggil inline untuk ditampilkan di halaman form Booking
    inlines = [BookingItemInline, PaymentInline]

    def has_delete_permission(self, request, obj=None):
        # Histori reservasi dan pembayaran dibatalkan melalui lifecycle,
        # bukan dihapus secara fisik dari alur operasional maupun admin.
        return False
