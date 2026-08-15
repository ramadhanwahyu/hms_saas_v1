# dashboard/views.py
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import timedelta
from rooms.models import Room
from bookings.models import Booking, BookingItem

@login_required
def dashboard_home(request):
    if not hasattr(request.user, 'employee'):
        return render(request, 'dashboard/index.html', {'error': 'Anda belum terdaftar di hotel manapun.'})
        
    hotel = request.user.employee.hotel
    
    # =========================================================
    # LOGIKA WAKTU INDUSTRI PERHOTELAN (OPERATIONAL DATE)
    # =========================================================
    current_time = timezone.localtime()
    
    # Jika masih di bawah jam 12 siang, maka tanggal operasional = H-1 (Kemarin)
    if current_time.hour < 12:
        operational_date = current_time.date() - timedelta(days=1)
    else:
        operational_date = current_time.date()

    total_rooms = Room.objects.filter(hotel=hotel).count()
    
    # Gunakan operational_date, bukan current_date kalender!
    # Tambahkan prefetch_related agar query nomor kamar di HTML nanti tidak berat (N+1 Problem)
    arrivals_today = Booking.objects.filter(
        hotel=hotel, 
        check_in_date=operational_date
    ).exclude(status__in=['CANCELED', 'CHECKED_IN', 'CHECKED_OUT']).prefetch_related('items__room')
    
    departures_today = Booking.objects.filter(
        hotel=hotel, 
        check_out_date=operational_date, 
        status='CHECKED_IN'
    ).prefetch_related('items__room')
    
    # Kamar yang aktif di tanggal operasional ini
    active_bookings = Booking.objects.filter(
        hotel=hotel,
        check_in_date__lte=operational_date,
        check_out_date__gt=operational_date
    ).exclude(status__in=['CANCELED', 'CHECKED_OUT'])

    active_items = BookingItem.objects.filter(
        booking__in=active_bookings,
        room__isnull=False
    ).select_related('booking', 'room', 'booking__guest')

    occupied_rooms_count = active_items.count()
    available_rooms_count = total_rooms - occupied_rooms_count

    # ==========================================
    # LOGIKA UNTUK ROOM RACK / GRID (BARIS 2)
    # ==========================================
    rooms = Room.objects.filter(hotel=hotel).select_related('category').order_by('room_number')
    room_booking_map = {item.room.id: item for item in active_items}

    room_grid = []
    for room in rooms:
        if room.id in room_booking_map:
            item = room_booking_map[room.id]
            status_color = 'red'
            booking_id = item.booking.id
            guest_name = item.guest_name or item.booking.guest.first_name
        elif room.operational_status in ['DIRTY', 'MAINTENANCE']:
            status_color = 'yellow'
            booking_id = None
            guest_name = dict(Room.STATUS_CHOICES).get(room.operational_status)
        else:
            status_color = 'green'
            booking_id = None
            guest_name = "Tersedia"

        room_grid.append({
            'id': room.id,
            'number': room.room_number,
            'category': room.category.name, # Kategori kita kirim ke HTML
            'color': status_color,
            'booking_id': booking_id,
            'label': guest_name
        })

    context = {
        # Tampilkan tanggal operasional di judul agar user tahu posisi tanggal sistem
        'operational_date': operational_date, 
        'hotel_name': hotel.name,
        'available_rooms': available_rooms_count,
        'occupied_rooms': occupied_rooms_count,
        'arrivals_count': arrivals_today.count(),
        'departures_count': departures_today.count(),
        'arrivals': arrivals_today,
        'departures': departures_today,
        'room_grid': room_grid,
    }
    return render(request, 'dashboard/index.html', context)