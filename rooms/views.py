from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models.deletion import ProtectedError
from django.db.models import Count
from django.db import transaction
from decimal import Decimal, ROUND_HALF_UP
from bookings.models import BookingItem
from dashboard.decorators import hotel_required
from .models import Room, RoomCategory


def format_rupiah(amount):
    return format(
        Decimal(amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP), ','
    ).replace(',', '.')


def formatted_categories(hotel):
    categories = list(RoomCategory.objects.filter(hotel=hotel).order_by('name'))
    for category in categories:
        category.base_price_rupiah = format_rupiah(category.base_price)
    return categories

# --- READ: Daftar Kamar ---
@login_required
@hotel_required
def room_list(request):
    hotel = request.user.employee.hotel
    # Kelompokkan berdasarkan kategori, lalu urutkan nomor kamar dalam kategori tersebut.
    rooms = list(Room.objects.filter(hotel=hotel).select_related('category').order_by(
        'category__name', 'room_number'
    ))
    room_groups = []
    for room in rooms:
        if not room_groups or room_groups[-1]['category'].id != room.category_id:
            room.category.base_price_rupiah = format_rupiah(room.category.base_price)
            room_groups.append({'category': room.category, 'rooms': []})
        room_groups[-1]['rooms'].append(room)
    
    context = {
        'rooms': rooms,
        'room_groups': room_groups,
    }
    return render(request, 'rooms/list.html', context)

# --- CREATE: Tambah Kamar Baru ---
@login_required
@hotel_required
def room_add(request):
    hotel = request.user.employee.hotel
    categories = formatted_categories(hotel)
    
    if request.method == 'POST':
        room_number = request.POST.get('room_number')
        category_id = request.POST.get('category_id')
        status = request.POST.get('operational_status')
        
        # Validasi: Pastikan nomor kamar belum dipakai di hotel ini
        if Room.objects.filter(hotel=hotel, room_number=room_number).exists():
            messages.error(request, f"Gagal: Kamar nomor {room_number} sudah ada!")
        else:
            category = get_object_or_404(RoomCategory, id=category_id, hotel=hotel)
            with transaction.atomic():
                Room.objects.create(
                    hotel=hotel,
                    room_number=room_number,
                    category=category,
                    operational_status=status
                )
            messages.success(request, f"Kamar {room_number} berhasil ditambahkan.")
            return redirect('rooms:room_list')
            
    return render(request, 'rooms/form.html', {
        'categories': categories, 
        'status_choices': Room.STATUS_CHOICES,
        'action': 'Tambah'
    })

# --- UPDATE: Edit Kamar ---
@login_required
@hotel_required
def room_edit(request, pk):
    hotel = request.user.employee.hotel
    room = get_object_or_404(Room, id=pk, hotel=hotel)
    categories = formatted_categories(hotel)
    
    if request.method == 'POST':
        new_room_number = request.POST.get('room_number')
        category_id = request.POST.get('category_id')
        status = request.POST.get('operational_status')
        
        # Validasi jika nomor kamar diganti ke nomor yang sudah ada (selain kamar ini sendiri)
        if new_room_number != room.room_number and Room.objects.filter(hotel=hotel, room_number=new_room_number).exists():
            messages.error(request, f"Gagal: Kamar nomor {new_room_number} sudah dipakai!")
        else:
            with transaction.atomic():
                room.room_number = new_room_number
                room.category = get_object_or_404(RoomCategory, id=category_id, hotel=hotel)
                room.operational_status = status
                room.save()
            
            messages.success(request, f"Kamar {new_room_number} berhasil diperbarui.")
            return redirect('rooms:room_list')
            
    return render(request, 'rooms/form.html', {
        'room': room,
        'categories': categories,
        'status_choices': Room.STATUS_CHOICES,
        'action': 'Edit'
    })

# --- DELETE: Hapus Kamar ---
@login_required
@hotel_required
def room_delete(request, pk):
    hotel = request.user.employee.hotel
    room = get_object_or_404(Room, id=pk, hotel=hotel)
    
    if request.method == 'POST':
        # Catatan: Hati-hati, jika kamar ini pernah dibooking (ada di BookingItem), 
        # maka data BookingItem.room akan menjadi NULL karena 'on_delete=models.SET_NULL'
        with transaction.atomic():
            room.delete()
        messages.success(request, f"Kamar {room.room_number} berhasil dihapus.")
        return redirect('rooms:room_list')
        
    return render(request, 'rooms/confirm_delete.html', {'room': room})

# ==========================================
# CRUD KATEGORI KAMAR
# ==========================================

# --- READ: Daftar Kategori ---
@login_required
@hotel_required
def category_list(request):
    hotel = request.user.employee.hotel
    categories = RoomCategory.objects.filter(hotel=hotel).annotate(
        room_count=Count('rooms')
    ).order_by('name')
    for category in categories:
        category.base_price_rupiah = format_rupiah(category.base_price)
    return render(request, 'rooms/category_list.html', {'categories': categories})

# --- CREATE: Tambah Kategori ---
@login_required
@hotel_required
def category_add(request):
    hotel = request.user.employee.hotel
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description')
        base_price = request.POST.get('base_price')
        capacity = request.POST.get('capacity')
        
        # Validasi: Cek nama kategori duplikat (case-insensitive)
        if RoomCategory.objects.filter(hotel=hotel, name__iexact=name).exists():
            messages.error(request, f"Kategori dengan nama '{name}' sudah ada.")
        else:
            RoomCategory.objects.create(
                hotel=hotel, name=name, description=description, 
                base_price=base_price, capacity=capacity
            )
            messages.success(request, f"Kategori '{name}' berhasil ditambahkan.")
            return redirect('rooms:category_list')
            
    return render(request, 'rooms/category_form.html', {'action': 'Tambah'})

# --- UPDATE: Edit Kategori ---
@login_required
@hotel_required
def category_edit(request, pk):
    hotel = request.user.employee.hotel
    category = get_object_or_404(RoomCategory, id=pk, hotel=hotel)
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description')
        base_price = request.POST.get('base_price')
        capacity = request.POST.get('capacity')
        
        # Cek duplikat jika namanya diubah
        if name.lower() != category.name.lower() and RoomCategory.objects.filter(hotel=hotel, name__iexact=name).exists():
            messages.error(request, f"Kategori '{name}' sudah digunakan.")
        else:
            category.name = name
            category.description = description
            category.base_price = base_price
            category.capacity = capacity
            category.save()
            messages.success(request, f"Kategori '{name}' berhasil diperbarui.")
            return redirect('rooms:category_list')
            
    return render(request, 'rooms/category_form.html', {'category': category, 'action': 'Edit'})

# --- DELETE: Hapus Kategori ---
@login_required
@hotel_required
def category_delete(request, pk):
    hotel = request.user.employee.hotel
    category = get_object_or_404(RoomCategory, id=pk, hotel=hotel)
    booking_items_count = BookingItem.objects.filter(room_category=category).count()
    
    if request.method == 'POST':
        # PROTEKSI KRUSIAL: Jangan biarkan kategori dihapus jika ada kamar di dalamnya
        if category.rooms.exists():
            messages.error(request, f"GAGAL: Kategori '{category.name}' tidak bisa dihapus karena masih ada kamar fisik yang menggunakannya!")
            return redirect('rooms:category_list')
        if booking_items_count:
            messages.error(request, f"GAGAL: Kategori '{category.name}' tidak bisa dihapus karena dipakai oleh {booking_items_count} histori booking.")
            return redirect('rooms:category_list')

        try:
            category.delete()
        except ProtectedError:
            messages.error(request, f"GAGAL: Kategori '{category.name}' masih dipakai oleh histori booking dan tidak dapat dihapus.")
            return redirect('rooms:category_list')
        messages.success(request, f"Kategori '{category.name}' berhasil dihapus.")
        return redirect('rooms:category_list')
        
    return render(request, 'rooms/category_confirm_delete.html', {
        'category': category,
        'booking_items_count': booking_items_count,
    })
