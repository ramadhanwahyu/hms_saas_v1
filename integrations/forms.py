from django import forms

from integrations.adapters import adapter_registry
from integrations.models import DistributionConnection, DistributionRoomTypeMapping
from rooms.models import RoomCategory
from integrations.contracts import ReservationEventType


class DistributionConnectionForm(forms.ModelForm):
    provider_code = forms.ChoiceField(label='Provider adapter')

    class Meta:
        model = DistributionConnection
        fields = (
            'display_name',
            'provider_type',
            'provider_code',
            'external_property_id',
            'environment',
            'is_active',
        )
        labels = {
            'display_name': 'Nama koneksi',
            'provider_type': 'Jenis provider',
            'external_property_id': 'Property ID eksternal',
            'environment': 'Environment',
            'is_active': 'Aktifkan koneksi',
        }

    def __init__(self, *args, hotel, **kwargs):
        super().__init__(*args, **kwargs)
        self.hotel = hotel
        choices = [
            (definition.code, definition.display_name)
            for definition in adapter_registry.all()
        ]
        if self.instance.pk and not any(
            code == self.instance.provider_code for code, _ in choices
        ):
            choices.append((
                self.instance.provider_code,
                f'{self.instance.provider_code} (adapter tidak terpasang)',
            ))
        self.fields['provider_code'].choices = choices
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'form-control')

        if self.instance.pk and (
            self.instance.external_reservations.exists()
            or self.instance.inbound_events.exists()
            or self.instance.outbound_sync_jobs.exists()
        ):
            self.fields['provider_code'].disabled = True
            self.fields['external_property_id'].disabled = True
            self.fields['provider_code'].help_text = (
                'Provider dikunci karena histori sinkronisasi sudah tercatat.'
            )

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.hotel = self.hotel
        if commit:
            instance.save()
        return instance


class DistributionRoomTypeMappingForm(forms.ModelForm):
    class Meta:
        model = DistributionRoomTypeMapping
        fields = (
            'room_category',
            'external_room_type_id',
            'external_name',
            'is_active',
        )
        labels = {
            'room_category': 'Kategori kamar HMS',
            'external_room_type_id': 'Room type ID eksternal',
            'external_name': 'Nama room type eksternal',
            'is_active': 'Mapping aktif',
        }

    def __init__(self, *args, connection, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = connection
        self.fields['room_category'].queryset = RoomCategory.objects.filter(
            hotel=connection.hotel
        ).order_by('name')
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'form-control')

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.connection = self.connection
        if commit:
            instance.save()
        return instance


class FakeReservationSimulationForm(forms.Form):
    event_type = forms.ChoiceField(
        label='Jenis event',
        choices=[
            (ReservationEventType.CREATED, 'Reservation baru'),
            (ReservationEventType.MODIFIED, 'Perubahan reservation'),
            (ReservationEventType.CANCELED, 'Cancellation'),
        ],
    )
    external_reservation_id = forms.CharField(
        label='Reservation ID eksternal', max_length=150
    )
    remote_revision = forms.CharField(label='Revision', max_length=100)
    check_in_date = forms.DateField(
        label='Check-in', required=False, widget=forms.DateInput(attrs={'type': 'date'})
    )
    check_out_date = forms.DateField(
        label='Check-out', required=False, widget=forms.DateInput(attrs={'type': 'date'})
    )
    guest_first_name = forms.CharField(
        label='Nama tamu', max_length=100, required=False
    )
    external_room_type_id = forms.ChoiceField(
        label='Room type eksternal', required=False
    )
    price_per_night = forms.DecimalField(
        label='Harga per malam', min_value=1, max_digits=12, decimal_places=2,
        required=False,
    )
    total_amount = forms.DecimalField(
        label='Total reservation', min_value=0, max_digits=12, decimal_places=2,
        required=False,
    )

    def __init__(self, *args, connection, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = connection
        self.fields['external_room_type_id'].choices = [
            (mapping.external_room_type_id, mapping.external_name or mapping.room_category.name)
            for mapping in connection.room_type_mappings.filter(is_active=True).select_related(
                'room_category'
            )
        ]
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('event_type') == ReservationEventType.CANCELED:
            return cleaned
        required_fields = (
            'check_in_date',
            'check_out_date',
            'guest_first_name',
            'external_room_type_id',
            'price_per_night',
            'total_amount',
        )
        for field_name in required_fields:
            if cleaned.get(field_name) in (None, ''):
                self.add_error(field_name, 'Field ini wajib untuk snapshot reservation.')
        check_in = cleaned.get('check_in_date')
        check_out = cleaned.get('check_out_date')
        if check_in and check_out and check_out <= check_in:
            self.add_error('check_out_date', 'Check-out harus setelah check-in.')
        return cleaned
