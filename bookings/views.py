from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os
import uuid
from django.db import transaction
from django.db.models import Sum, Prefetch # Tambahkan import ini untuk menghitung total
from rooms.models import Room
from .models import Guest, Booking, BookingItem, Payment, BookingAddon
from rooms.models import RoomCategory 
from django.core.paginator import Paginator
from django.db.models import Q
from django.contrib import messages
from django.template.loader import render_to_string
from django.http import HttpResponse
from django.views.decorators.http import require_POST
from django.db.models import Sum
import calendar
import openpyxl
from dashboard.decorators import hotel_required, manager_required


def operational_date():
    """Return the hotel operational date used for same-day booking rules."""
    current_time = timezone.localtime()
    if current_time.hour < 12:
        return current_time.date() - timedelta(days=1)
    return current_time.date()


def format_rupiah(amount):
    """Return a whole-Rupiah amount using Indonesian thousand separators."""
    return format(
        Decimal(amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
        ',',
    ).replace(',', '.')


_weasyprint_dll_directory_handle = None


def render_pdf_with_weasyprint(html, base_url):
    """Render PDF lazily so a missing Windows runtime never breaks the whole app."""
    global _weasyprint_dll_directory_handle

    if os.name == 'nt':
        dll_directory = os.environ.get(
            'WEASYPRINT_DLL_DIRECTORIES',
            r'C:\msys64\ucrt64\bin',
        ).split(';')[0]
        if (
            _weasyprint_dll_directory_handle is None
            and os.path.isdir(dll_directory)
        ):
            _weasyprint_dll_directory_handle = os.add_dll_directory(dll_directory)

    from weasyprint import HTML
    return HTML(string=html, base_url=base_url).write_pdf()

@login_required
@hotel_required
def booking_list(request):
    hotel = request.user.employee.hotel
    
    # Tangkap parameter filter dan search dari URL
    search_query = request.GET.get('q', '')
    status_filter = request.GET.get('status', '')

    # Ambil relasi yang dipakai oleh tabel sekali saja agar daftar tetap efisien.
    bookings = (
        Booking.objects.filter(hotel=hotel)
        .select_related('guest')
        .prefetch_related(
            Prefetch('items', queryset=BookingItem.objects.select_related('room', 'room_category').order_by(
                'room_category__name', 'room__room_number'
            ))
        )
        .order_by('-created_at')
    )

    # Fitur Search (Cari berdasarkan nama tamu atau nomor kamar)
    if search_query:
        bookings = bookings.filter(
            Q(guest__first_name__icontains=search_query) |
            Q(guest__last_name__icontains=search_query) |
            Q(items__room__room_number__icontains=search_query)
        ).distinct()
    
    # Fitur Filter Status
    if status_filter:
        bookings = bookings.filter(status=status_filter)

    # Fitur Pagination (20 data per halaman)
    paginator = Paginator(bookings, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    for booking in page_obj:
        booking.total_amount_rupiah = format_rupiah(booking.total_amount)

    context = {
        'page_obj': page_obj,
        'search_query': search_query,
        'status_filter': status_filter,
        'status_choices': Booking.STATUS_CHOICES,
    }
    return render(request, 'bookings/list.html', context)

# --- FUNGSI HAPUS (DELETE) ---
@login_required
@hotel_required
def delete_booking(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    
    if request.method == 'POST':
        # Data BookingItem dan Payment akan ikut terhapus otomatis karena 'on_delete=models.CASCADE' di model
        booking.delete()
        messages.success(request, f"Booking {booking.booking_reference} berhasil dihapus.")
        return redirect('bookings:booking_list')
        
    return render(request, 'bookings/confirm_delete.html', {'booking': booking})


@login_required
@hotel_required
def edit_booking(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    min_check_in_date = operational_date()
    
    if request.method == 'POST':
        notes = request.POST.get('notes')
        new_checkout_str = request.POST.get('check_out_date')
        new_checkin_str = request.POST.get('check_in_date')
        
        # 1. Parsing Tanggal Check-out
        try:
            cout_date = datetime.strptime(new_checkout_str, '%Y-%m-%d').date()
        except:
            cout_date = booking.check_out_date

        # 2. Parsing Tanggal Check-in (Hanya jika status belum Check-in)
        if new_checkin_str and booking.status in ['PENDING', 'CONFIRMED']:
            try:
                cin_date = datetime.strptime(new_checkin_str, '%Y-%m-%d').date()
            except:
                cin_date = booking.check_in_date
        else:
            cin_date = booking.check_in_date # Tetap pakai yang lama jika dilarang edit

        # Validasi Logika Waktu Dasar
        if booking.status in ['PENDING', 'CONFIRMED'] and cin_date < min_check_in_date:
            messages.error(request, "GAGAL: Tanggal Check-in tidak boleh sebelum tanggal operasional.")
            return redirect('bookings:edit_booking', pk=pk)
        if cout_date <= cin_date:
            messages.error(request, "GAGAL: Tanggal Check-out harus setelah Check-in!")
            return redirect('bookings:edit_booking', pk=pk)

        # 3. VALIDASI PENCEGAHAN DOUBLE BOOKING
        # Mengecek apakah perubahan tanggal ini menabrak tamu lain
        if cin_date != booking.check_in_date or cout_date != booking.check_out_date:
            overlapping_rooms = []
            
            for item in booking.items.all():
                if item.room: # Pastikan fisik kamar sudah ditentukan
                    overlap = BookingItem.objects.filter(
                        room=item.room,
                        booking__check_in_date__lt=cout_date,
                        booking__check_out_date__gt=cin_date,
                    ).exclude(booking=booking) # PENTING: Jangan hitung booking ini sendiri
                    
                    # Kecualikan juga yang sudah batal/keluar
                    overlap = overlap.exclude(booking__status__in=['CANCELED', 'CHECKED_OUT'])
                    
                    if overlap.exists():
                        overlapping_rooms.append(item.room.room_number)
            
            if overlapping_rooms:
                messages.error(request, f"GAGAL: Perubahan tanggal menabrak jadwal tamu lain di Kamar {', '.join(overlapping_rooms)}!")
                return redirect('bookings:edit_booking', pk=pk)

        # 4. SIMPAN PERUBAHAN TANGGAL & CATATAN
        booking.check_in_date = cin_date
        booking.check_out_date = cout_date
        booking.notes = notes
        
        # 5. REKALKULASI TOTAL HARGA OTOMATIS
        duration = (cout_date - cin_date).days
        if duration < 1: duration = 1
        
        grand_total = 0
        for item in booking.items.prefetch_related('addons').all():
            # Tambah harga kamar x durasi baru
            grand_total += float(item.price_per_night) * duration
            
            # Tambah harga setiap addon x durasi baru
            for addon in item.addons.all():
                grand_total += float(addon.price) * addon.qty * duration
                
        booking.total_amount = grand_total
        booking.save()
        
        messages.success(request, f"Jadwal diperbarui. Total tagihan disesuaikan otomatis untuk {duration} malam.")
        return redirect('bookings:detail_booking', pk=booking.id)
        
    return render(request, 'bookings/edit.html', {
        'booking': booking,
        'min_check_in_date': min_check_in_date.strftime('%Y-%m-%d'),
        'booking_total_rupiah': format_rupiah(booking.total_amount),
    })


@login_required
@hotel_required
def add_booking(request):
    hotel = request.user.employee.hotel
    min_check_in_date = operational_date()
    room_id = request.GET.get('room_id')
    selected_room = Room.objects.filter(
        id=room_id, hotel=hotel, operational_status='READY'
    ).first() if room_id else None

    def render_form(error=None, **values):
        """Render the booking form without trusting data submitted by the client."""
        return render(request, 'bookings/add.html', {
            'error': error,
            'available_rooms': Room.objects.filter(
                hotel=hotel, operational_status='READY'
            ).select_related('category').order_by('category__name', 'room_number'),
            'today': values.get('check_in_date', min_check_in_date.strftime('%Y-%m-%d')),
            'min_check_in_date': min_check_in_date.strftime('%Y-%m-%d'),
            'check_out_date': values.get('check_out_date', ''),
            'first_name': values.get('first_name', ''),
            'phone': values.get('phone', ''),
            'selected_room_id': values.get('selected_room_id'),
            'selected_room': selected_room,
        })

    def parse_money(value):
        amount = Decimal(value)
        # Match DecimalField(max_digits=12, decimal_places=2) before any write occurs.
        if not amount.is_finite() or amount.as_tuple().exponent < -2 or amount.adjusted() > 9:
            raise ValueError
        return amount

    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        phone = request.POST.get('phone', '').strip()
        check_in = request.POST.get('check_in_date', '')
        check_out = request.POST.get('check_out_date', '')
        room_ids = request.POST.getlist('room_id[]')
        prices = request.POST.getlist('price_per_night[]')
        guest_names = request.POST.getlist('guest_name[]')
        selected_room_id = next((int(rid) for rid in room_ids if rid.isdigit()), None)
        form_values = {
            'first_name': first_name, 'phone': phone,
            'check_in_date': check_in, 'check_out_date': check_out,
            'selected_room_id': selected_room_id,
        }

        try:
            cin_date = datetime.strptime(check_in, '%Y-%m-%d').date()
            cout_date = datetime.strptime(check_out, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return render_form('GAGAL: Format tanggal check-in atau check-out tidak valid.', **form_values)
        if cout_date <= cin_date:
            return render_form('GAGAL: Tanggal check-out harus setelah check-in.', **form_values)
        if cin_date < min_check_in_date:
            return render_form('GAGAL: Tanggal check-in tidak boleh sebelum tanggal operasional.', **form_values)
        if not first_name or not phone:
            return render_form('GAGAL: Nama pemesan dan nomor HP wajib diisi.', **form_values)
        if not room_ids or len(room_ids) != len(prices) or len(room_ids) != len(guest_names):
            return render_form('GAGAL: Data kamar yang dikirim tidak lengkap.', **form_values)

        try:
            parsed_room_ids = [int(rid) for rid in room_ids]
        except (TypeError, ValueError):
            return render_form('GAGAL: Kamar yang dipilih tidak valid.', **form_values)
        if len(set(parsed_room_ids)) != len(parsed_room_ids):
            return render_form('GAGAL: Kamar yang sama tidak boleh dipilih lebih dari sekali.', **form_values)

        rooms = list(Room.objects.filter(id__in=parsed_room_ids, hotel=hotel).select_related('category'))
        rooms_by_id = {room.id: room for room in rooms}
        if len(rooms_by_id) != len(parsed_room_ids):
            return render_form('GAGAL: Salah satu kamar tidak ditemukan pada hotel Anda.', **form_values)
        unavailable_rooms = [room.room_number for room in rooms if room.operational_status != 'READY']
        if unavailable_rooms:
            return render_form(f"GAGAL: Kamar {', '.join(unavailable_rooms)} tidak berstatus siap huni.", **form_values)

        booking_lines = []
        try:
            for index, parsed_room_id in enumerate(parsed_room_ids):
                price = parse_money(prices[index])
                if price <= 0:
                    raise ValueError
                addon_names = request.POST.getlist(f'addon_name_{index}[]')
                addon_prices = request.POST.getlist(f'addon_price_{index}[]')
                addon_qtys = request.POST.getlist(f'addon_qty_{index}[]')
                if not (len(addon_names) == len(addon_prices) == len(addon_qtys)):
                    raise ValueError
                addons = []
                for addon_index, addon_name in enumerate(addon_names):
                    addon_name = addon_name.strip()
                    if not addon_name:
                        continue
                    addon_price = parse_money(addon_prices[addon_index])
                    addon_qty = int(addon_qtys[addon_index])
                    if addon_price < 0 or addon_qty < 1:
                        raise ValueError
                    addons.append((addon_name, addon_price, addon_qty))
                booking_lines.append((rooms_by_id[parsed_room_id], price, guest_names[index].strip(), addons))
        except (InvalidOperation, TypeError, ValueError):
            return render_form('GAGAL: Harga kamar atau data tambahan tidak valid.', **form_values)

        duration_days = (cout_date - cin_date).days
        overlap_room_ids = set(BookingItem.objects.filter(
            room_id__in=parsed_room_ids,
            booking__check_in_date__lt=cout_date,
            booking__check_out_date__gt=cin_date,
        ).exclude(booking__status__in=['CANCELED', 'CHECKED_OUT']).values_list('room_id', flat=True))
        if overlap_room_ids:
            overlapping_rooms = [rooms_by_id[item_id].room_number for item_id in parsed_room_ids if item_id in overlap_room_ids]
            return render_form(f"GAGAL: Kamar nomor {', '.join(overlapping_rooms)} sudah dibooking pada tanggal tersebut!", **form_values)

        # All writes are atomic, so a failed request cannot leave a partial booking behind.
        with transaction.atomic():
            locked_rooms = Room.objects.select_for_update().filter(
                id__in=parsed_room_ids, hotel=hotel, operational_status='READY'
            )
            if locked_rooms.count() != len(parsed_room_ids):
                return render_form('GAGAL: Status salah satu kamar berubah. Silakan pilih ulang kamar.', **form_values)
            if BookingItem.objects.filter(
                room_id__in=parsed_room_ids,
                booking__check_in_date__lt=cout_date,
                booking__check_out_date__gt=cin_date,
            ).exclude(booking__status__in=['CANCELED', 'CHECKED_OUT']).exists():
                return render_form('GAGAL: Salah satu kamar baru saja dibooking oleh pengguna lain.', **form_values)

            guest, _ = Guest.objects.get_or_create(phone=phone, hotel=hotel, defaults={'first_name': first_name})
            booking = Booking.objects.create(
                hotel=hotel, guest=guest,
                booking_reference=f"BKG{timezone.now().strftime('%Y%m%d')}{str(uuid.uuid4())[:8].upper()}",
                check_in_date=cin_date, check_out_date=cout_date,
                status='PENDING', total_amount=Decimal('0'), source='Walk-in',
            )
            grand_total = Decimal('0')
            for room, price, guest_name, addons in booking_lines:
                booking_item = BookingItem.objects.create(
                    booking=booking, room_category=room.category, room=room,
                    price_per_night=price, guest_name=guest_name,
                )
                grand_total += price * duration_days
                for addon_name, addon_price, addon_qty in addons:
                    BookingAddon.objects.create(
                        booking_item=booking_item, name=addon_name,
                        price=addon_price, qty=addon_qty,
                    )
                    grand_total += addon_price * addon_qty * duration_days
            booking.total_amount = grand_total
            booking.save(update_fields=['total_amount'])

        return redirect('bookings:detail_booking', pk=booking.id)

    try:
        requested_check_in = datetime.strptime(request.GET.get('check_in_date'), '%Y-%m-%d').date()
        today_str = max(requested_check_in, min_check_in_date).strftime('%Y-%m-%d')
    except (TypeError, ValueError):
        today_str = min_check_in_date.strftime('%Y-%m-%d')
    return render_form(check_in_date=today_str)

# --- FUNGSI ACTION CHECK-IN & CHECK-OUT ---
@login_required
@hotel_required
@require_POST
def action_check_in(request, pk):
    booking = get_object_or_404(Booking, id=pk, hotel=request.user.employee.hotel)
    if booking.status == 'CONFIRMED': # Hanya yang sudah lunas/DP yang boleh masuk
        booking.status = 'CHECKED_IN'
        booking.save()
    return redirect('bookings:detail_booking', pk=pk)

@login_required
@hotel_required
@require_POST
def action_check_out(request, pk):
    booking = get_object_or_404(Booking, id=pk, hotel=request.user.employee.hotel)
    if booking.status == 'CHECKED_IN':
        booking.status = 'CHECKED_OUT'
        booking.save()
    return redirect('bookings:detail_booking', pk=pk)


# ==========================================
# 1. HALAMAN DETAIL
# ==========================================
@login_required
@hotel_required
def detail_booking(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking.objects.select_related('guest'), id=pk, hotel=hotel)
    
    # Hitung total uang masuk (selain Refund)
    paid_amount = Payment.objects.filter(booking=booking).exclude(payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    # Hitung total uang keluar (Refund)
    refund_amount = Payment.objects.filter(booking=booking, payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    
    total_paid = paid_amount - refund_amount
    balance_due = booking.total_amount - total_paid
    abs_balance = abs(balance_due)

    # HITUNG DURASI (MALAM)
    duration = (booking.check_out_date - booking.check_in_date).days
    if duration < 1: duration = 1

    # SIAPKAN DATA RINCIAN (SUBTOTAL)
    enhanced_items = []
    for item in booking.items.select_related('room', 'room_category').prefetch_related('addons').order_by(
        'room_category__name', 'room__room_number'
    ):
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({
                'addon': addon,
                'subtotal': addon_subtotal,
                'price_rupiah': format_rupiah(addon.price),
                'subtotal_rupiah': format_rupiah(addon_subtotal),
            })
            
        enhanced_items.append({
            'item': item,
            'subtotal': item_subtotal,
            'price_rupiah': format_rupiah(item.price_per_night),
            'subtotal_rupiah': format_rupiah(item_subtotal),
            'addons': enhanced_addons,
        })

    payments = list(booking.payments.all())
    for payment in payments:
        payment.amount_rupiah = format_rupiah(payment.amount)

    context = {
        'booking': booking,
        'enhanced_items': enhanced_items, # Kirim data yang sudah ada subtotalnya
        'duration': duration,
        'payments': payments,
        'total_paid': total_paid,
        'balance_due': balance_due,
        'abs_balance': abs_balance,
        'booking_total_rupiah': format_rupiah(booking.total_amount),
        'total_paid_rupiah': format_rupiah(total_paid),
        'balance_due_rupiah': format_rupiah(abs_balance),
    }
    return render(request, 'bookings/detail.html', context)


@login_required
@hotel_required
@require_POST
def add_payment(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    payment_method = request.POST.get('payment_method')
    payment_type = request.POST.get('payment_type')

    valid_methods = {value for value, _ in Payment.PAYMENT_METHOD_CHOICES}
    valid_types = {value for value, _ in Payment.TYPE_CHOICES}
    if payment_method not in valid_methods or payment_type not in valid_types:
        messages.error(request, 'GAGAL: Jenis atau metode pembayaran tidak valid.')
        return redirect('bookings:detail_booking', pk=pk)

    try:
        amount = Decimal(request.POST.get('amount', ''))
        if not amount.is_finite() or amount.as_tuple().exponent < -2 or amount.adjusted() > 9 or amount <= 0:
            raise ValueError
    except (InvalidOperation, TypeError, ValueError):
        messages.error(request, 'GAGAL: Nominal pembayaran tidak valid.')
        return redirect('bookings:detail_booking', pk=pk)

    with transaction.atomic():
        booking = get_object_or_404(Booking.objects.select_for_update(), id=pk, hotel=hotel)
        paid_amount = Payment.objects.filter(booking=booking).exclude(payment_type='REFUND').aggregate(
            Sum('amount')
        )['amount__sum'] or Decimal('0')
        refund_amount = Payment.objects.filter(booking=booking, payment_type='REFUND').aggregate(
            Sum('amount')
        )['amount__sum'] or Decimal('0')
        net_paid = paid_amount - refund_amount
        balance_due = booking.total_amount - net_paid

        if payment_type == 'REFUND':
            if amount > net_paid:
                messages.error(request, 'GAGAL: Nominal refund tidak boleh melebihi pembayaran bersih yang diterima.')
                return redirect('bookings:detail_booking', pk=pk)
        else:
            if balance_due <= 0:
                messages.error(request, 'GAGAL: Booking ini tidak memiliki sisa tagihan untuk dibayar.')
                return redirect('bookings:detail_booking', pk=pk)
            if amount > balance_due:
                messages.error(request, 'GAGAL: Nominal pembayaran tidak boleh melebihi sisa tagihan.')
                return redirect('bookings:detail_booking', pk=pk)
            if payment_type == 'FULL' and amount != balance_due:
                messages.error(request, 'GAGAL: Pelunasan harus sama dengan seluruh sisa tagihan. Gunakan DP untuk pembayaran sebagian.')
                return redirect('bookings:detail_booking', pk=pk)

        Payment.objects.create(
            booking=booking,
            amount=amount,
            payment_method=payment_method,
            payment_type=payment_type,
        )
        if payment_type != 'REFUND' and booking.status == 'PENDING':
            booking.status = 'CONFIRMED'
            booking.save(update_fields=['status'])
        messages.success(request, 'Pembayaran berhasil dicatat.')

    return redirect('bookings:detail_booking', pk=pk)


# ==========================================
# FITUR CETAK INVOICE (THERMAL & PDF)
# ==========================================


@login_required
@hotel_required
def invoice_thermal(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    
    # Hitung total uang masuk (selain Refund)
    paid_amount = Payment.objects.filter(booking=booking).exclude(payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    # Hitung total uang keluar (Refund)
    refund_amount = Payment.objects.filter(booking=booking, payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    
    total_paid = paid_amount - refund_amount
    balance_due = booking.total_amount - total_paid
    
    duration = (booking.check_out_date - booking.check_in_date).days
    if duration < 1: duration = 1

    enhanced_items = []
    for item in booking.items.select_related('room', 'room_category').prefetch_related('addons').order_by(
        'room_category__name', 'room__room_number'
    ):
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({
                'addon': addon,
                'subtotal': addon_subtotal,
                'price_rupiah': format_rupiah(addon.price),
                'subtotal_rupiah': format_rupiah(addon_subtotal),
            })
        enhanced_items.append({
            'item': item,
            'subtotal': item_subtotal,
            'price_rupiah': format_rupiah(item.price_per_night),
            'subtotal_rupiah': format_rupiah(item_subtotal),
            'addons': enhanced_addons,
        })

    context = {
        'hotel': hotel, 'booking': booking, 'enhanced_items': enhanced_items,
        'duration': duration, 'total_paid': total_paid,
        'balance_due': balance_due, 'tanggal_cetak': timezone.now(),
        'booking_total_rupiah': format_rupiah(booking.total_amount),
        'total_paid_rupiah': format_rupiah(total_paid),
        'balance_due_rupiah': format_rupiah(abs(balance_due)),
    }
    return render(request, 'bookings/invoice_thermal.html', context)


@login_required
@hotel_required
def invoice_pdf(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    
    # Hitung total uang masuk (selain Refund)
    paid_amount = Payment.objects.filter(booking=booking).exclude(payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    # Hitung total uang keluar (Refund)
    refund_amount = Payment.objects.filter(booking=booking, payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
    
    total_paid = paid_amount - refund_amount
    balance_due = booking.total_amount - total_paid
    
    duration = (booking.check_out_date - booking.check_in_date).days
    if duration < 1: duration = 1

    enhanced_items = []
    for item in booking.items.select_related('room', 'room_category').prefetch_related('addons').order_by(
        'room_category__name', 'room__room_number'
    ):
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({
                'addon': addon,
                'subtotal': addon_subtotal,
                'price_rupiah': format_rupiah(addon.price),
                'subtotal_rupiah': format_rupiah(addon_subtotal),
            })
        enhanced_items.append({
            'item': item,
            'subtotal': item_subtotal,
            'price_rupiah': format_rupiah(item.price_per_night),
            'subtotal_rupiah': format_rupiah(item_subtotal),
            'addons': enhanced_addons,
        })

    context = {
        'hotel': hotel, 'booking': booking, 'enhanced_items': enhanced_items,
        'duration': duration, 'total_paid': total_paid,
        'balance_due': balance_due, 'tanggal_cetak': timezone.now(),
        'booking_total_rupiah': format_rupiah(booking.total_amount),
        'total_paid_rupiah': format_rupiah(total_paid),
        'balance_due_rupiah': format_rupiah(abs(balance_due)),
    }
    
    filename = f"Invoice_{booking.booking_reference}.pdf"
    html = render_to_string('bookings/invoice_pdf.html', context, request=request)
    try:
        pdf = render_pdf_with_weasyprint(html, request.build_absolute_uri('/'))
    except (ImportError, OSError):
        messages.error(
            request,
            'Generator Invoice PDF belum siap. Instal runtime Pango/GTK untuk WeasyPrint terlebih dahulu.',
        )
        return redirect('bookings:detail_booking', pk=booking.id)

    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
@hotel_required
def booking_calendar(request):
    hotel = request.user.employee.hotel
    
    # 1. Tentukan Bulan dan Tahun yang sedang dilihat
    today = timezone.localdate()
    try:
        target_year = int(request.GET.get('year', today.year))
        target_month = int(request.GET.get('month', today.month))
    except ValueError:
        target_year = today.year
        target_month = today.month

    # 2. Logika Tombol Prev & Next Month
    if target_month == 1:
        prev_month, prev_year = 12, target_year - 1
    else:
        prev_month, prev_year = target_month - 1, target_year
        
    if target_month == 12:
        next_month, next_year = 1, target_year + 1
    else:
        next_month, next_year = target_month + 1, target_year
        
    # 3. Hitung jumlah hari dalam bulan tersebut (misal: 28, 30, atau 31)
    _, num_days = calendar.monthrange(target_year, target_month)
    days_range = range(1, num_days + 1)
    
    start_date = date(target_year, target_month, 1)
    end_date = date(target_year, target_month, num_days)
    
    # 4. Ambil semua Kamar
    rooms = Room.objects.filter(hotel=hotel).select_related('category').order_by(
        'category__name', 'room_number'
    )
    
    # 5. Ambil data Booking yang overlap di bulan ini (Kecuali yang Batal)
    # Catatan: Kita ikutkan yang statusnya 'CHECKED_OUT' agar history bulan lalu tetap merah
    active_items = BookingItem.objects.filter(
        booking__hotel=hotel,
        room__isnull=False,
        booking__check_in_date__lte=end_date,
        booking__check_out_date__gt=start_date
    ).exclude(booking__status='CANCELED').select_related('booking')
    
    # Kelompokkan booking berdasarkan ID Kamar untuk performa
    room_bookings = {}
    for item in active_items:
        if item.room_id not in room_bookings:
            room_bookings[item.room_id] = []
        room_bookings[item.room_id].append((item.booking.check_in_date, item.booking.check_out_date))

    # 6. Bentuk Grid/Matriks Data
    room_grid = []
    for room in rooms:
        room_days = []
        for d in days_range:
            curr_date = date(target_year, target_month, d)
            # Kalender adalah proyeksi reservasi; status operasional saat ini ditampilkan di dashboard.
            status = 'green'
            
            # Cek apakah tanggal ini bertabrakan dengan rentang booking di kamar ini
            if room.id in room_bookings:
                for cin, cout in room_bookings[room.id]:
                    # Logika Hotel: Booked jika Check-in <= Hari Ini < Check-out
                    if cin <= curr_date < cout:
                        status = 'red'
                        break
                        
            # Format tanggal string (YYYY-MM-DD) untuk melempar data jika cell di-klik
            date_str = curr_date.strftime('%Y-%m-%d')
            room_days.append({
                'day': d,
                'status': status,
                'date_str': date_str,
                'weekday_label': ('Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab', 'Min')[curr_date.weekday()],
                'is_today': curr_date == today,
            })
            
        room_grid.append({
            'room': room,
            'days': room_days
        })
        
    # Nama Bulan (Bahasa Indonesia)
    indo_months = ['', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember']
    
    context = {
        'room_grid': room_grid,
        'days_range': days_range,
        'num_days': num_days,
        'month_name': indo_months[target_month],
        'year': target_year,
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
    }
    return render(request, 'bookings/calendar.html', context)


@login_required
@hotel_required
@manager_required
def monthly_report(request):
    hotel = request.user.employee.hotel
    today = timezone.localdate()
    
    try:
        target_year = int(request.GET.get('year', today.year))
        target_month = int(request.GET.get('month', today.month))
    except ValueError:
        target_year = today.year
        target_month = today.month

    # Navigasi Bulan Prev & Next
    if target_month == 1:
        prev_month, prev_year = 12, target_year - 1
    else:
        prev_month, prev_year = target_month - 1, target_year
        
    if target_month == 12:
        next_month, next_year = 1, target_year + 1
    else:
        next_month, next_year = target_month + 1, target_year

    # Rentang Tanggal Bulan Tersebut
    _, num_days = calendar.monthrange(target_year, target_month)
    start_date = date(target_year, target_month, 1)
    end_date = date(target_year, target_month, num_days)
    
    total_rooms_count = Room.objects.filter(hotel=hotel).count()
    if total_rooms_count == 0: total_rooms_count = 1 # Hindari division by zero

    # Ambil semua booking yang aktif/bersinggungan dengan bulan ini
    relevant_items = BookingItem.objects.filter(
        booking__hotel=hotel,
        booking__check_in_date__lte=end_date,
        booking__check_out_date__gt=start_date
    ).exclude(booking__status='CANCELED').select_related('booking').prefetch_related('addons')

    # Variabel Akumulasi Bulanan
    monthly_room_revenue = 0
    monthly_addon_revenue = 0
    total_room_nights_sold = 0
    
    # Struktur harian (Loop 1 sampai akhir bulan)
    daily_report = []
    
    for d in range(1, num_days + 1):
        curr_date = date(target_year, target_month, d)
        
        day_rooms_sold = 0
        day_room_rev = 0
        day_addon_rev = 0
        
        for item in relevant_items:
            # Aturan Accrual: Kamar dihitung terjual jika Check-in <= Tanggal < Check-out
            if item.booking.check_in_date <= curr_date < item.booking.check_out_date:
                day_rooms_sold += 1
                day_room_rev += float(item.price_per_night)
                
                # Hitung addon yang berlaku pada malam itu
                for addon in item.addons.all():
                    day_addon_rev += float(addon.price * addon.qty)

        total_room_nights_sold += day_rooms_sold
        monthly_room_revenue += day_room_rev
        monthly_addon_revenue += day_addon_rev
        
        day_total_rev = day_room_rev + day_addon_rev
        occupancy_pct = round((day_rooms_sold / total_rooms_count) * 100, 1)
        
        daily_report.append({
            'date': curr_date,
            'rooms_sold': day_rooms_sold,
            'occupancy_pct': occupancy_pct,
            'room_rev': day_room_rev,
            'addon_rev': day_addon_rev,
            'total_rev': day_total_rev,
            'room_rev_rupiah': format_rupiah(day_room_rev),
            'addon_rev_rupiah': format_rupiah(day_addon_rev),
            'total_rev_rupiah': format_rupiah(day_total_rev),
        })

    # 1. Total Pendapatan Bulan Ini
    total_monthly_revenue = monthly_room_revenue + monthly_addon_revenue

    # 2. Occupancy Rate Bulan Ini (Rata-rata tertimbang)
    max_possible_room_nights = total_rooms_count * num_days
    monthly_occupancy_rate = round((total_room_nights_sold / max_possible_room_nights) * 100, 1)

    # 3. ADR (Average Daily Rate): Total Pendapatan Kamar / Total Kamar Terjual
    if total_room_nights_sold > 0:
        monthly_adr = monthly_room_revenue / total_room_nights_sold
    else:
        monthly_adr = 0

    # 4. Hitung Occupancy per Kategori Kamar
    categories = RoomCategory.objects.filter(hotel=hotel).order_by('name')
    category_stats = []
    for cat in categories:
        cat_rooms_count = Room.objects.filter(category=cat).count()
        if cat_rooms_count == 0: continue
        
        cat_max_nights = cat_rooms_count * num_days
        cat_sold_nights = sum(
            1 for item in relevant_items 
            for d in range(1, num_days + 1)
            if item.room_category_id == cat.id and item.booking.check_in_date <= date(target_year, target_month, d) < item.booking.check_out_date
        )
        cat_occupancy = round((cat_sold_nights / cat_max_nights) * 100, 1)
        category_stats.append({
            'name': cat.name,
            'total_rooms': cat_rooms_count,
            'sold_nights': cat_sold_nights,
            'occupancy': cat_occupancy
        })

    indo_months = ['', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember']

    context = {
        'month_name': indo_months[target_month],
        'year': target_year,
        'target_month': target_month,
        'prev_month': prev_month, 'prev_year': prev_year,
        'next_month': next_month, 'next_year': next_year,
        'total_revenue': total_monthly_revenue,
        'total_revenue_rupiah': format_rupiah(total_monthly_revenue),
        'occupancy_rate': monthly_occupancy_rate,
        'adr': monthly_adr,
        'adr_rupiah': format_rupiah(monthly_adr),
        'category_stats': category_stats,
        'daily_report': daily_report,
    }
    return render(request, 'bookings/report.html', context)


# ==========================================
# EKSPOR EXCEL (.XLSX)
# ==========================================
@login_required
@hotel_required
@manager_required
def export_excel(request):
    hotel = request.user.employee.hotel
    today = timezone.localdate()
    try:
        target_year = int(request.GET.get('year', today.year))
        target_month = int(request.GET.get('month', today.month))
    except ValueError:
        target_year = today.year
        target_month = today.month

    _, num_days = calendar.monthrange(target_year, target_month)
    start_date = date(target_year, target_month, 1)
    end_date = date(target_year, target_month, num_days)
    
    total_rooms_count = Room.objects.filter(hotel=hotel).count() or 1
    relevant_items = BookingItem.objects.filter(
        booking__hotel=hotel,
        booking__check_in_date__lte=end_date,
        booking__check_out_date__gt=start_date
    ).exclude(booking__status='CANCELED').select_related('booking').prefetch_related('addons')

    # Buat Workbook Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Laporan {target_month}-{target_year}"

    # Header Dokumen
    ws.append([f"LAPORAN KEUANGAN & OKUPANSI - {hotel.name}"])
    ws.append([f"Periode: Bulan {target_month} Tahun {target_year}"])
    ws.append([]) # Baris kosong

    # Header Tabel
    headers = ["Tanggal", "Kamar Terisi", "Occupancy (%)", "Pendapatan Kamar (Rp)", "Pendapatan Tambahan (Rp)", "Total Pendapatan (Rp)"]
    ws.append(headers)

    for d in range(1, num_days + 1):
        curr_date = date(target_year, target_month, d)
        day_rooms_sold = 0
        day_room_rev = 0
        day_addon_rev = 0
        
        for item in relevant_items:
            if item.booking.check_in_date <= curr_date < item.booking.check_out_date:
                day_rooms_sold += 1
                day_room_rev += float(item.price_per_night)
                for addon in item.addons.all():
                    day_addon_rev += float(addon.price * addon.qty)

        day_total_rev = day_room_rev + day_addon_rev
        occupancy_pct = round((day_rooms_sold / total_rooms_count) * 100, 1)

        ws.append([
            curr_date.strftime('%Y-%m-%d'),
            day_rooms_sold,
            f"{occupancy_pct}%",
            day_room_rev,
            day_addon_rev,
            day_total_rev
        ])

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Laporan_Hotel_{target_month}_{target_year}.xlsx"'
    wb.save(response)
    return response
