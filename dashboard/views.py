# dashboard/views.py
from django.contrib.auth.decorators import login_required
from datetime import timedelta
from rooms.models import Room
from rooms.services.availability import (
    get_category_availability,
    inventory_items_for_stay,
)
from bookings.models import Booking, BookingItem
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.models import User
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.db.models import Prefetch
from .decorators import hotel_required, manager_required
from core.models import Employee
from core.services import operational_date

@login_required
def dashboard_home(request):
    if not hasattr(request.user, 'employee'):
        if request.user.is_superuser:
            return render(request, 'dashboard/platform_admin.html')
        return render(request, 'dashboard/index.html', {'error': 'Anda belum terdaftar di hotel manapun.'})
        
    hotel = request.user.employee.hotel
    
    # =========================================================
    # LOGIKA WAKTU INDUSTRI PERHOTELAN (OPERATIONAL DATE)
    # =========================================================
    current_operational_date = operational_date()

    # Gunakan operational_date, bukan current_date kalender!
    # Tambahkan prefetch_related agar query nomor kamar di HTML nanti tidak berat (N+1 Problem)
    arrivals_today = Booking.objects.filter(
        hotel=hotel, 
        check_in_date=current_operational_date
    ).exclude(status__in=['CANCELED', 'CHECKED_IN', 'CHECKED_OUT']).prefetch_related(
        Prefetch('items', queryset=BookingItem.objects.select_related('room', 'room_category').order_by(
            'room_category__name', 'room__room_number'
        ))
    )
    
    departures_today = Booking.objects.filter(
        hotel=hotel, 
        check_out_date=current_operational_date,
        status='CHECKED_IN'
    ).prefetch_related(
        Prefetch('items', queryset=BookingItem.objects.select_related('room', 'room_category').order_by(
            'room_category__name', 'room__room_number'
        ))
    )
    
    # Kamar yang aktif di tanggal operasional ini
    active_items = list(inventory_items_for_stay(
        hotel=hotel,
        check_in_date=current_operational_date,
        check_out_date=current_operational_date + timedelta(days=1),
    ).filter(room__isnull=False).select_related('booking', 'room', 'booking__guest'))

    # ==========================================
    # LOGIKA UNTUK ROOM RACK / GRID (BARIS 2)
    # ==========================================
    rooms = list(Room.objects.filter(hotel=hotel).select_related('category').order_by(
        'category__name', 'room_number'
    ))
    room_booking_map = {item.room.id: item for item in active_items}
    occupied_room_ids = set(room_booking_map)
    categories = {room.category_id: room.category for room in rooms}
    availability = [
        get_category_availability(
            hotel=hotel,
            room_category=category,
            check_in_date=current_operational_date,
            check_out_date=current_operational_date + timedelta(days=1),
        )[0]
        for category in categories.values()
    ]
    occupied_rooms_count = sum(day.reserved_units for day in availability)
    available_rooms_count = sum(day.available_units for day in availability)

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
        'operational_date': current_operational_date,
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

@login_required
@hotel_required
def profile_settings(request):
    user = request.user
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'update_info':
            username = request.POST.get('username').strip()
            # Cek duplikasi username
            if User.objects.filter(username=username).exclude(id=user.id).exists():
                messages.error(request, 'Username tersebut sudah digunakan.')
            else:
                user.username = username
                user.first_name = request.POST.get('first_name').strip()
                user.email = request.POST.get('email').strip()
                user.save()
                messages.success(request, 'Profil berhasil diperbarui!')
            return redirect('dashboard:profile')
            
        elif action == 'change_password':
            form = PasswordChangeForm(user, request.POST)
            if form.is_valid():
                updated_user = form.save()
                update_session_auth_hash(request, updated_user)
                messages.success(request, 'Password berhasil diubah!')
                return redirect('dashboard:profile')
            else:
                for error in form.errors.values():
                    messages.error(request, error)
                    
    form = PasswordChangeForm(user)
    return render(request, 'dashboard/profile.html', {'form': form})

@login_required
@hotel_required
@manager_required
def staff_list(request):
    hotel = request.user.employee.hotel
    staffs = Employee.objects.filter(hotel=hotel).select_related('user')
    return render(request, 'dashboard/staff_list.html', {'staffs': staffs})

@login_required
@hotel_required
@manager_required
def staff_add(request):
    hotel = request.user.employee.hotel
    if request.method == 'POST':
        username = request.POST.get('username').strip()
        first_name = request.POST.get('first_name').strip()
        password = request.POST.get('password')
        role = request.POST.get('role')
        
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username sudah terdaftar!')
        else:
            new_user = User.objects.create_user(username=username, password=password, first_name=first_name)
            Employee.objects.create(user=new_user, hotel=hotel, role=role)
            messages.success(request, f'Akun {first_name} berhasil dibuat!')
            return redirect('dashboard:staff_list')
            
    return render(request, 'dashboard/staff_add.html')

@login_required
@hotel_required
@manager_required
@require_POST
def staff_toggle_status(request, employee_id):
    hotel = request.user.employee.hotel
    employee = get_object_or_404(Employee, id=employee_id, hotel=hotel)
    
    if employee.user == request.user:
        messages.error(request, 'Anda tidak bisa menonaktifkan akun sendiri!')
    else:
        employee.user.is_active = not employee.user.is_active
        employee.user.save()
        messages.success(request, f'Status akun {employee.user.username} diperbarui.')
        
    return redirect('dashboard:staff_list')
