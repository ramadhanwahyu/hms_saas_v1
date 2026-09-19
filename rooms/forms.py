from django import forms

from .models import Room, RoomCategory


def format_rupiah_label(amount):
    return f'{amount:,.0f}'.replace(',', '.')


class RoomCategoryChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.name} · Rp {format_rupiah_label(obj.base_price)}'


class ErrorAccessibilityMixin:
    def apply_error_accessibility(self):
        for field_name in self.errors:
            if field_name not in self.fields:
                continue
            field = self.fields[field_name]
            field.widget.attrs['aria-invalid'] = 'true'
            current = field.widget.attrs.get('aria-describedby', '').strip()
            error_id = f'{field.widget.attrs.get("id", f"id_{field_name}")}-error'
            field.widget.attrs['aria-describedby'] = ' '.join(
                value for value in (current, error_id) if value
            )


class RoomConfigurationForm(ErrorAccessibilityMixin, forms.Form):
    room_number = forms.CharField(label='Nomor kamar', max_length=20)
    category_id = RoomCategoryChoiceField(
        label='Kategori kamar', queryset=RoomCategory.objects.none(), empty_label='Pilih kategori'
    )
    operational_status = forms.ChoiceField(
        label='Status kamar', choices=Room.STATUS_CHOICES
    )
    reason = forms.CharField(
        label='Alasan perubahan', required=False,
        widget=forms.Textarea(attrs={'rows': 3, 'style': 'resize: none'}),
    )

    def __init__(self, *args, hotel, room=None, **kwargs):
        self.hotel = hotel
        self.room = room
        if room is not None and 'initial' not in kwargs:
            kwargs['initial'] = {
                'room_number': room.room_number,
                'category_id': room.category_id,
                'operational_status': room.operational_status,
            }
        super().__init__(*args, **kwargs)
        self.fields['category_id'].queryset = RoomCategory.objects.filter(
            hotel=hotel
        ).order_by('name')
        field_attrs = {
            'room_number': {
                'class': 'form-control', 'id': 'room-number',
                'placeholder': 'Contoh: 101 atau 102A',
            },
            'category_id': {'class': 'form-control', 'id': 'room-category'},
            'operational_status': {'class': 'form-control', 'id': 'room-status'},
            'reason': {
                'class': 'form-control', 'id': 'room-change-reason',
                'placeholder': 'Contoh: kamar selesai dibersihkan atau dialihkan ke kategori baru',
            },
        }
        for field_name, attrs in field_attrs.items():
            self.fields[field_name].widget.attrs.update(attrs)

    def clean_room_number(self):
        value = self.cleaned_data['room_number'].strip()
        existing = Room.objects.filter(hotel=self.hotel, room_number=value)
        if self.room is not None:
            existing = existing.exclude(pk=self.room.pk)
        if existing.exists():
            raise forms.ValidationError(f'Kamar nomor {value} sudah digunakan.')
        return value


class RoomCategoryForm(ErrorAccessibilityMixin, forms.ModelForm):
    class Meta:
        model = RoomCategory
        fields = ('name', 'description', 'base_price', 'capacity')
        error_messages = {
            'name': {'required': 'Nama kategori wajib diisi.'},
            'base_price': {
                'required': 'Tarif dasar wajib diisi.',
                'invalid': 'Tarif dasar harus berupa nominal yang valid.',
            },
            'capacity': {
                'required': 'Kapasitas maksimal wajib diisi.',
                'invalid': 'Kapasitas maksimal harus berupa angka bulat.',
            },
        }
        widgets = {
            'description': forms.Textarea(attrs={'rows': 4, 'style': 'resize: none'}),
            'base_price': forms.HiddenInput(),
        }

    def __init__(self, *args, hotel, **kwargs):
        self.hotel = hotel
        super().__init__(*args, **kwargs)
        self.instance.hotel = hotel
        if not self.is_bound and self.instance.pk:
            self.initial['base_price'] = f'{self.instance.base_price:.0f}'
        self.fields['base_price'].min_value = 0
        self.fields['capacity'].min_value = 1
        attrs = {
            'name': {
                'class': 'form-control', 'id': 'category-name',
                'placeholder': 'Contoh: Deluxe, Suite, Standard',
            },
            'description': {
                'class': 'form-control', 'id': 'category-description',
                'placeholder': 'Contoh: AC, TV, air panas, dan pemandangan kota',
            },
            'base_price': {
                'id': 'base-price-value',
            },
            'capacity': {'class': 'form-control', 'id': 'category-capacity', 'min': '1'},
        }
        for field_name, field_attrs in attrs.items():
            self.fields[field_name].widget.attrs.update(field_attrs)

    def clean_name(self):
        value = self.cleaned_data['name'].strip()
        existing = RoomCategory.objects.filter(hotel=self.hotel, name__iexact=value)
        if self.instance.pk:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise forms.ValidationError(f"Kategori '{value}' sudah digunakan.")
        return value
