from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import datetime, date, timedelta
import uuid
from django.db.models import Sum # Tambahkan import ini untuk menghitung total
from rooms.models import Room
from .models import Guest, Booking, BookingItem, Payment
from rooms.models import RoomCategory 
from django.core.paginator import Paginator
from django.db.models import Q
from django.contrib import messages
from django.template.loader import render_to_string, get_template
from django.http import HttpResponse
from django.db.models import Sum
from xhtml2pdf import pisa
import calendar
import openpyxl

@login_required
def booking_list(request):
    hotel = request.user.employee.hotel
    
    # Tangkap parameter filter dan search dari URL
    search_query = request.GET.get('q', '')
    status_filter = request.GET.get('status', '')

    # Ambil semua data booking hotel ini, urutkan dari yang terbaru dibuat
    bookings = Booking.objects.filter(hotel=hotel).order_by('-created_at')

    # Fitur Search (Cari berdasarkan Nama Tamu atau Kode Booking)
    if search_query:
        bookings = bookings.filter(
            Q(guest__first_name__icontains=search_query) |
            Q(guest__last_name__icontains=search_query) |
            Q(booking_reference__icontains=search_query)
        )
    
    # Fitur Filter Status
    if status_filter:
        bookings = bookings.filter(status=status_filter)

    # Fitur Pagination (20 data per halaman)
    paginator = Paginator(bookings, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search_query': search_query,
        'status_filter': status_filter,
        'status_choices': Booking.STATUS_CHOICES,
    }
    return render(request, 'bookings/list.html', context)

# --- FUNGSI HAPUS (DELETE) ---
@login_required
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
def edit_booking(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    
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
        
    return render(request, 'bookings/edit.html', {'booking': booking})


@login_required
def add_booking(request):
    hotel = request.user.employee.hotel
    room_id = request.GET.get('room_id')
    selected_room = Room.objects.filter(id=room_id, hotel=hotel).first() if room_id else None
    error_message = None

    if request.method == 'POST':
        first_name = request.POST.get('first_name')
        phone = request.POST.get('phone')
        check_in = request.POST.get('check_in_date')
        check_out = request.POST.get('check_out_date')
        
        # Tangkap data array kamar
        room_ids = request.POST.getlist('room_id[]')
        prices = request.POST.getlist('price_per_night[]')
        guest_names = request.POST.getlist('guest_name[]')

        cin_date = datetime.strptime(check_in, '%Y-%m-%d').date()
        cout_date = datetime.strptime(check_out, '%Y-%m-%d').date()
        duration = (cout_date - cin_date).days
        if duration < 1: duration = 1

        # ==========================================
        # VALIDASI PENCEGAHAN DOUBLE BOOKING MULTI-KAMAR
        # ==========================================
        overlapping_rooms = []
        for rid in room_ids:
            if not rid: continue
            overlap = BookingItem.objects.filter(
                room_id=rid,
                booking__check_in_date__lt=cout_date,
                booking__check_out_date__gt=cin_date,
            ).exclude(booking__status__in=['CANCELED', 'CHECKED_OUT'])
            
            if overlap.exists():
                r = Room.objects.get(id=rid)
                overlapping_rooms.append(r.room_number)

        if overlapping_rooms:
            error_message = f"GAGAL: Kamar nomor {', '.join(overlapping_rooms)} sudah dibooking pada tanggal tersebut!"
            available_rooms = Room.objects.filter(hotel=hotel, operational_status='READY')
            
            # KEMBALIKAN DATA YANG SUDAH DIISI KE TEMPLATE
            context = {
                'error': error_message, 
                'available_rooms': available_rooms, 
                'today': check_in, # Check-in dikembalikan via variabel today
                'first_name': first_name,
                'phone': phone,
                'check_out_date': check_out,
                # Kembalikan id kamar pertama yang dipilih (jika ada)
                'selected_room_id': int(room_ids[0]) if room_ids and room_ids[0].isdigit() else None,
            }
            return render(request, 'bookings/add.html', context)
        # ==========================================

        # Jika aman, buat tamu dan master booking
        guest, _ = Guest.objects.get_or_create(phone=phone, hotel=hotel, defaults={'first_name': first_name})
        ref = f"BKG{timezone.now().strftime('%Y%m%d')}{str(uuid.uuid4())[:4].upper()}"
        
        booking = Booking.objects.create(
            hotel=hotel, guest=guest, booking_reference=ref,
            check_in_date=cin_date, check_out_date=cout_date,
            status='PENDING', total_amount=0, source='Walk-in'
        )

        grand_total = 0

        # Looping setiap kamar yang diinput
        for i, rid in enumerate(room_ids):
            if not rid: continue
            room = get_object_or_404(Room, id=rid, hotel=hotel)
            price = float(prices[i])
            g_name = guest_names[i]

            # 1. Hitung dan simpan Kamar
            room_total = price * duration
            grand_total += room_total

            b_item = BookingItem.objects.create(
                booking=booking, room_category=room.category, 
                room=room, price_per_night=price, guest_name=g_name
            )

            # 2. Tangkap dan proses Additional (Addons) khusus untuk indeks kamar ke-i
            addon_names = request.POST.getlist(f'addon_name_{i}[]')
            addon_prices = request.POST.getlist(f'addon_price_{i}[]')
            addon_qtys = request.POST.getlist(f'addon_qty_{i}[]')

            from .models import BookingAddon # Pastikan model ini di-import
            for j, a_name in enumerate(addon_names):
                if a_name.strip():
                    a_price = float(addon_prices[j] or 0)
                    a_qty = int(addon_qtys[j] or 1)
                    
                    BookingAddon.objects.create(
                        booking_item=b_item, name=a_name, price=a_price, qty=a_qty
                    )
                    # Addon dihitung per malam
                    addon_total = a_price * a_qty * duration
                    grand_total += addon_total

        # Update Grand Total di master booking
        booking.total_amount = grand_total
        booking.save()

        return redirect('bookings:detail_booking', pk=booking.id)

    available_rooms = Room.objects.filter(hotel=hotel, operational_status='READY')
    today_str = timezone.localdate().strftime('%Y-%m-%d')
    return render(request, 'bookings/add.html', {'selected_room': selected_room, 'available_rooms': available_rooms, 'today': today_str})

# --- FUNGSI ACTION CHECK-IN & CHECK-OUT ---
@login_required
def action_check_in(request, pk):
    booking = get_object_or_404(Booking, id=pk, hotel=request.user.employee.hotel)
    if booking.status == 'CONFIRMED': # Hanya yang sudah lunas/DP yang boleh masuk
        booking.status = 'CHECKED_IN'
        booking.save()
    return redirect('bookings:detail_booking', pk=pk)

@login_required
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
def detail_booking(request, pk):
    hotel = request.user.employee.hotel
    booking = get_object_or_404(Booking, id=pk, hotel=hotel)
    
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
    for item in booking.items.prefetch_related('addons').all():
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({'addon': addon, 'subtotal': addon_subtotal})
            
        enhanced_items.append({'item': item, 'subtotal': item_subtotal, 'addons': enhanced_addons})

    context = {
        'booking': booking,
        'enhanced_items': enhanced_items, # Kirim data yang sudah ada subtotalnya
        'duration': duration,
        'payments': booking.payments.all(),
        'total_paid': total_paid,
        'balance_due': balance_due,
        'abs_balance': abs_balance,
    }
    return render(request, 'bookings/detail.html', context)


@login_required
def add_payment(request, pk):
    if request.method == 'POST':
        hotel = request.user.employee.hotel
        booking = get_object_or_404(Booking, id=pk, hotel=hotel)
        
        amount = float(request.POST.get('amount', 0))
        payment_method = request.POST.get('payment_method')
        payment_type = request.POST.get('payment_type') # Bisa berisi FULL, DP, atau REFUND
        
        if amount > 0:
            Payment.objects.create(
                booking=booking,
                amount=amount,
                payment_method=payment_method,
                payment_type=payment_type,
            )
            
            # Cek Pembayaran (Ubah ke CONFIRMED selama ada uang masuk bersih / DP)
            paid_amt = Payment.objects.filter(booking=booking).exclude(payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
            ref_amt = Payment.objects.filter(booking=booking, payment_type='REFUND').aggregate(Sum('amount'))['amount__sum'] or 0
            
            # Hitung total uang bersih yang sudah diterima hotel
            net_paid = paid_amt - ref_amt 
            
            # Jika ada uang yang masuk (walau hanya DP) dan status masih PENDING
            if net_paid > 0 and booking.status == 'PENDING':
                booking.status = 'CONFIRMED'
                booking.save()
                
    return redirect('bookings:detail_booking', pk=pk)


# ==========================================
# FITUR CETAK INVOICE (THERMAL & PDF)
# ==========================================


@login_required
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
    for item in booking.items.prefetch_related('addons').all():
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({'addon': addon, 'subtotal': addon_subtotal})
        enhanced_items.append({'item': item, 'subtotal': item_subtotal, 'addons': enhanced_addons})

    context = {
        'hotel': hotel, 'booking': booking, 'enhanced_items': enhanced_items,
        'duration': duration, 'total_paid': total_paid,
        'balance_due': balance_due, 'tanggal_cetak': timezone.now(),
    }
    return render(request, 'bookings/invoice_thermal.html', context)


@login_required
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
    for item in booking.items.prefetch_related('addons').all():
        item_subtotal = item.price_per_night * duration
        enhanced_addons = []
        for addon in item.addons.all():
            addon_subtotal = addon.price * addon.qty * duration
            enhanced_addons.append({'addon': addon, 'subtotal': addon_subtotal})
        enhanced_items.append({'item': item, 'subtotal': item_subtotal, 'addons': enhanced_addons})

    context = {
        'hotel': hotel, 'booking': booking, 'enhanced_items': enhanced_items,
        'duration': duration, 'total_paid': total_paid,
        'balance_due': balance_due, 'tanggal_cetak': timezone.now(),
    }
    
    response = HttpResponse(content_type='application/pdf')
    filename = f"Invoice_{booking.booking_reference}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    
    template = get_template('bookings/invoice_pdf.html')
    html = template.render(context)
    
    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err: return HttpResponse('Terjadi kesalahan saat mencetak PDF.')
    return response


@login_required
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
    rooms = Room.objects.filter(hotel=hotel).select_related('category').order_by('room_number')
    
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
            status = 'green' # Default Tersedia
            
            # Cek apakah tanggal ini bertabrakan dengan rentang booking di kamar ini
            if room.id in room_bookings:
                for cin, cout in room_bookings[room.id]:
                    # Logika Hotel: Booked jika Check-in <= Hari Ini < Check-out
                    if cin <= curr_date < cout:
                        status = 'red'
                        break
                        
            # Format tanggal string (YYYY-MM-DD) untuk melempar data jika cell di-klik
            date_str = curr_date.strftime('%Y-%m-%d')
            room_days.append({'day': d, 'status': status, 'date_str': date_str})
            
        room_grid.append({
            'room': room,
            'days': room_days
        })
        
    # Nama Bulan (Bahasa Indonesia)
    indo_months = ['', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember']
    
    context = {
        'room_grid': room_grid,
        'days_range': days_range,
        'month_name': indo_months[target_month],
        'year': target_year,
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
    }
    return render(request, 'bookings/calendar.html', context)


@login_required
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
    categories = RoomCategory.objects.filter(hotel=hotel)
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
        'occupancy_rate': monthly_occupancy_rate,
        'adr': monthly_adr,
        'category_stats': category_stats,
        'daily_report': daily_report,
    }
    return render(request, 'bookings/report.html', context)


# ==========================================
# EKSPOR EXCEL (.XLSX)
# ==========================================
@login_required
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
