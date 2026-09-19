# dashboard/views.py
from django.contrib.auth.decorators import login_required
from datetime import timedelta
from rooms.models import Room
from rooms.services.availability import (
    get_category_availability,
    inventory_items_for_stay,
)
from bookings.models import Booking, BookingItem
from bookings.services import get_booking_payment_summary
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.core.paginator import Paginator
from django.views.decorators.http import require_POST
from django.views.decorators.http import require_http_methods
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from .decorators import hotel_required, manager_required, platform_admin_required
from .forms import (HotelLifecycleActionForm, HotelProvisionForm, LegacyHotelAccessForm, PlatformHotelEditForm,
                    PlatformManagerEditForm, PlatformManagerPasswordResetForm,
                    ProfileInfoForm, ProfilePasswordChangeForm, StaffCreationForm,
                    SubscriptionPaymentForm, TemporaryPasswordChangeForm, VoidSubscriptionPaymentForm)
from core.models import Employee, Hotel
from core.services.hotel_access import format_wib_access_deadline
from core.services import (HotelAccessDenied, HotelLifecycleError, activate_hotel,
                           archive_hotel, get_operational_hotel_for_user,
                           normalize_legacy_access_until,
                           operational_date, provision_hotel,
                           record_subscription_payment,
                           reset_primary_manager_password, restore_archived_hotel,
                           suspend_hotel, update_hotel_profile,
                           update_primary_manager, void_subscription_payment)

@login_required
def dashboard_home(request):
    if not hasattr(request.user, 'employee'):
        if request.user.is_superuser:
            return render(request, 'dashboard/platform_admin.html')
        return render(request, 'dashboard/index.html', {'error': 'Anda belum terdaftar di hotel manapun.'})
        
    try:
        hotel = get_operational_hotel_for_user(request.user).hotel
    except HotelAccessDenied as exc:
        return render(request, 'dashboard/hotel_access_blocked.html', {
            'hotel_access_message': str(exc),
        }, status=403)
    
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
    
    departures_today = list(Booking.objects.filter(
        hotel=hotel, 
        check_out_date=current_operational_date,
        status='CHECKED_IN'
    ).prefetch_related(
        Prefetch('items', queryset=BookingItem.objects.select_related('room', 'room_category').order_by(
            'room_category__name', 'room__room_number'
        ))
    ))
    for departure in departures_today:
        payment_summary = get_booking_payment_summary(departure)
        departure.balance_due = payment_summary.balance_due
    
    # Kamar yang aktif di tanggal operasional ini
    active_items = list(inventory_items_for_stay(
        hotel=hotel,
        check_in_date=current_operational_date,
        check_out_date=current_operational_date + timedelta(days=1),
    ).filter(room__isnull=False).select_related('booking', 'room', 'booking__guest'))

    # ==========================================
    # LOGIKA UNTUK ROOM RACK / GRID (BARIS 2)
    # ==========================================
    rooms = list(Room.objects.filter(
        hotel=hotel,
        lifecycle_status=Room.LifecycleStatus.ACTIVE,
    ).select_related('category').order_by(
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
        'departures_count': len(departures_today),
        'arrivals': arrivals_today,
        'departures': departures_today,
        'room_grid': room_grid,
    }
    return render(request, 'dashboard/index.html', context)

@login_required
@hotel_required
def profile_settings(request):
    user = request.user
    profile_form = ProfileInfoForm(instance=user)
    password_form = ProfilePasswordChangeForm(user)
    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'update_info':
            profile_form = ProfileInfoForm(request.POST, instance=user)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'Profil berhasil diperbarui!')
                return redirect('dashboard:profile')
            profile_form.apply_error_accessibility()

        elif action == 'change_password':
            password_form = ProfilePasswordChangeForm(user, request.POST)
            if password_form.is_valid():
                updated_user = password_form.save()
                update_session_auth_hash(request, updated_user)
                messages.success(request, 'Password berhasil diubah!')
                return redirect('dashboard:profile')
            password_form.apply_error_accessibility()
        else:
            messages.error(request, 'Tindakan profil tidak dikenali.')

    return render(request, 'dashboard/profile.html', {
        'profile_form': profile_form, 'password_form': password_form,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def temporary_password_change(request):
    """Mandatory first-login password change for provisioned hotel accounts."""
    employee = getattr(request.user, 'employee', None)
    if employee is None or not employee.must_change_password:
        return redirect('dashboard:dashboard')

    form = TemporaryPasswordChangeForm(
        request.user, request.POST if request.method == 'POST' else None
    )
    if request.method == 'POST' and form.is_valid():
        updated_user = form.save()
        employee.must_change_password = False
        employee.save(update_fields=('must_change_password',))
        update_session_auth_hash(request, updated_user)
        messages.success(request, 'Password berhasil diperbarui. Anda dapat melanjutkan ke dashboard.')
        return redirect('dashboard:dashboard')
    if request.method == 'POST':
        form.apply_error_accessibility()
    return render(request, 'dashboard/temporary_password_change.html', {'form': form})


@login_required
@platform_admin_required
def platform_hotel_list(request):
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '')
    access = request.GET.get('access', '')
    today = timezone.localdate()
    expiry_window_end = today + timedelta(days=7)
    hotels = Hotel.objects.all()
    metrics = hotels.aggregate(
        total=Count('id'),
        active=Count('id', filter=Q(account_status=Hotel.AccountStatus.ACTIVE)),
        suspended=Count('id', filter=Q(account_status=Hotel.AccountStatus.SUSPENDED)),
        archived=Count('id', filter=Q(account_status=Hotel.AccountStatus.ARCHIVED)),
        expired=Count('id', filter=Q(account_status=Hotel.AccountStatus.ACTIVE, active_until__lt=today)),
        expiring=Count('id', filter=Q(account_status=Hotel.AccountStatus.ACTIVE, active_until__gte=today, active_until__lte=expiry_window_end)),
        unset=Count('id', filter=Q(active_until__isnull=True)),
    )
    if q:
        hotels = hotels.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q))
    if status in Hotel.AccountStatus.values:
        hotels = hotels.filter(account_status=status)
    else:
        status = ''
    access_filters = {
        'expired': Q(account_status=Hotel.AccountStatus.ACTIVE, active_until__lt=today),
        'expiring': Q(account_status=Hotel.AccountStatus.ACTIVE, active_until__gte=today, active_until__lte=expiry_window_end),
        'unset': Q(active_until__isnull=True),
        'current': Q(account_status=Hotel.AccountStatus.ACTIVE, active_until__gt=expiry_window_end),
    }
    if access in access_filters:
        hotels = hotels.filter(access_filters[access])
    else:
        access = ''
    paginator = Paginator(hotels.annotate(employee_count=Count('employees')).order_by('-created_at'), 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    filter_params = request.GET.copy()
    filter_params.pop('page', None)
    return render(request, 'dashboard/platform_hotel_list.html', {
        'hotels': page_obj.object_list,
        'page_obj': page_obj,
        'metrics': metrics,
        'q': q,
        'status': status,
        'access': access,
        'filter_query': filter_params.urlencode(),
        'status_choices': Hotel.AccountStatus.choices,
        'today': today,
        'expiry_window_end': expiry_window_end,
    })


@login_required
@platform_admin_required
def platform_hotel_add(request):
    form = HotelProvisionForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        hotel, manager = provision_hotel(actor=request.user,
            hotel_data={k: form.cleaned_data[k] for k in ('name', 'address', 'phone', 'email')},
            manager_data={'first_name': form.cleaned_data['manager_name'], 'email': form.cleaned_data['manager_email'], 'username': form.cleaned_data['username'], 'temporary_password': form.cleaned_data['temporary_password']})
        messages.success(request, f'Hotel {hotel.name} dan akun manager {manager.username} berhasil dibuat.')
        return redirect('dashboard:platform_hotel_detail', hotel_id=hotel.id)
    return render(request, 'dashboard/platform_hotel_form.html', {'form': form})


@login_required
@platform_admin_required
def platform_hotel_detail(request, hotel_id):
    hotel = get_object_or_404(Hotel, pk=hotel_id)
    return render(request, 'dashboard/platform_hotel_detail.html', {'hotel': hotel,
        'manager': hotel.employees.filter(role='MANAGER').select_related('user').first(),
        'audits': hotel.account_audits.select_related('actor')[:15], 'payment_form': SubscriptionPaymentForm(),
        'payments': hotel.subscription_payments.select_related('recorded_by').order_by('-paid_at')[:10], 'lifecycle_form': HotelLifecycleActionForm()})


@login_required
@platform_admin_required
@require_http_methods(['GET', 'POST'])
def platform_hotel_manage(request, hotel_id):
    hotel = get_object_or_404(Hotel, pk=hotel_id)
    manager = hotel.employees.filter(role='MANAGER').select_related('user').order_by('id').first()
    form_data = request.POST if request.method == 'POST' else None
    hotel_form = PlatformHotelEditForm(form_data, instance=hotel, prefix='hotel')
    manager_form = PlatformManagerEditForm(
        form_data, manager=manager, prefix='manager',
    ) if manager else None
    password_form = PlatformManagerPasswordResetForm(form_data, prefix='password') if manager else None

    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'hotel' and hotel_form.is_valid():
                _, changed = update_hotel_profile(
                    hotel_id=hotel.id, actor=request.user, hotel_data=hotel_form.cleaned_data,
                )
                messages.success(request, 'Data hotel diperbarui.' if changed else 'Tidak ada perubahan data hotel.')
                return redirect('dashboard:platform_hotel_manage', hotel_id=hotel.id)
            if action == 'manager' and manager_form and manager_form.is_valid():
                _, changed = update_primary_manager(
                    hotel_id=hotel.id, employee_id=manager.id, actor=request.user,
                    manager_data={
                        'first_name': manager_form.cleaned_data['manager_name'],
                        'email': manager_form.cleaned_data['manager_email'],
                        'username': manager_form.cleaned_data['username'],
                    },
                )
                messages.success(request, 'Data manager diperbarui.' if changed else 'Tidak ada perubahan data manager.')
                return redirect('dashboard:platform_hotel_manage', hotel_id=hotel.id)
            if action == 'reset_password' and password_form and password_form.is_valid():
                reset_primary_manager_password(
                    hotel_id=hotel.id, employee_id=manager.id, actor=request.user,
                    temporary_password=password_form.cleaned_data['temporary_password'],
                )
                messages.success(request, 'Password sementara manager berhasil direset.')
                return redirect('dashboard:platform_hotel_manage', hotel_id=hotel.id)
        except HotelLifecycleError as exc:
            messages.error(request, str(exc))
        if action not in {'hotel', 'manager', 'reset_password'}:
            messages.error(request, 'Tindakan administrasi tidak dikenali.')
        else:
            messages.error(request, 'Perubahan belum disimpan. Periksa data yang ditandai.')

    return render(request, 'dashboard/platform_hotel_manage.html', {
        'hotel': hotel,
        'manager': manager,
        'hotel_form': hotel_form,
        'manager_form': manager_form,
        'password_form': password_form,
    })


@login_required
@platform_admin_required
@require_http_methods(['GET', 'POST'])
def platform_hotel_normalize_access(request, hotel_id):
    hotel = get_object_or_404(Hotel, pk=hotel_id)
    if hotel.active_until is not None or hotel.initial_access_until is not None:
        messages.info(request, 'Hotel ini sudah memiliki masa aktif yang ditetapkan.')
        return redirect('dashboard:platform_hotel_detail', hotel_id=hotel.id)
    form = LegacyHotelAccessForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            normalize_legacy_access_until(
                hotel_id=hotel.id,
                actor=request.user,
                active_until=form.cleaned_data['active_until'],
                reason=form.cleaned_data['reason'],
            )
        except HotelLifecycleError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Masa aktif hotel lama berhasil ditetapkan.')
            return redirect('dashboard:platform_hotel_detail', hotel_id=hotel.id)
    return render(request, 'dashboard/platform_hotel_normalize_access.html', {
        'hotel': hotel,
        'form': form,
    })


@login_required
@platform_admin_required
@require_POST
def platform_subscription_payment_add(request, hotel_id):
    form = SubscriptionPaymentForm(request.POST)
    if form.is_valid():
        try:
            record_subscription_payment(hotel_id=hotel_id, actor=request.user, **form.cleaned_data)
        except HotelLifecycleError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Pembayaran dicatat dan masa aktif hotel diperpanjang.')
    else:
        messages.error(request, 'Pembayaran belum dicatat. Periksa kembali data yang diisi.')
    return redirect('dashboard:platform_hotel_detail', hotel_id=hotel_id)


@login_required
@platform_admin_required
@require_POST
def platform_subscription_payment_void(request, hotel_id, payment_id):
    form = VoidSubscriptionPaymentForm(request.POST)
    if form.is_valid():
        try:
            void_subscription_payment(hotel_id=hotel_id, payment_id=payment_id, actor=request.user, reason=form.cleaned_data['reason'])
        except HotelLifecycleError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Pembayaran di-void dan masa aktif dihitung ulang.')
    else:
        messages.error(request, 'Void pembayaran memerlukan alasan.')
    return redirect('dashboard:platform_hotel_detail', hotel_id=hotel_id)


@login_required
@platform_admin_required
@require_POST
def platform_hotel_lifecycle_action(request, hotel_id):
    get_object_or_404(Hotel, pk=hotel_id)
    form = HotelLifecycleActionForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Tindakan belum dijalankan. Alasan wajib diisi bila diperlukan.')
        return redirect('dashboard:platform_hotel_detail', hotel_id=hotel_id)
    handlers = {'suspend': suspend_hotel, 'activate': activate_hotel, 'archive': archive_hotel, 'restore': restore_archived_hotel}
    try:
        handlers[form.cleaned_data['action']](hotel_id=hotel_id, actor=request.user, reason=form.cleaned_data['reason'])
    except HotelLifecycleError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Status akun hotel berhasil diperbarui.')
    return redirect('dashboard:platform_hotel_detail', hotel_id=hotel_id)

@login_required
@hotel_required
@manager_required
def staff_list(request):
    hotel = request.user.employee.hotel
    staffs = Employee.objects.filter(hotel=hotel).select_related('user')
    payments = hotel.subscription_payments.order_by('-paid_at', '-id')
    payment_page = Paginator(payments, 10).get_page(request.GET.get('payments_page'))
    return render(request, 'dashboard/staff_list.html', {
        'staffs': staffs,
        'account_hotel': hotel,
        'access_deadline': format_wib_access_deadline(hotel.active_until),
        'payment_page': payment_page,
    })

@login_required
@hotel_required
@manager_required
def staff_add(request):
    hotel = request.user.employee.hotel
    form = StaffCreationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            new_user = User.objects.create_user(
                username=form.cleaned_data['username'],
                password=form.cleaned_data['password'],
                first_name=form.cleaned_data['first_name'],
            )
            Employee.objects.create(
                user=new_user, hotel=hotel, role=form.cleaned_data['role']
            )
        messages.success(request, f"Akun {form.cleaned_data['first_name']} berhasil dibuat!")
        return redirect('dashboard:staff_list')
    if request.method == 'POST':
        form.apply_error_accessibility()
    return render(request, 'dashboard/staff_add.html', {'form': form})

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
