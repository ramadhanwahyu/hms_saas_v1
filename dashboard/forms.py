from django.contrib.auth.forms import PasswordChangeForm
from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from core.models import Employee, Hotel, HotelSubscriptionPayment


class ErrorAccessibilityMixin:
    def apply_error_accessibility(self):
        for field_name in self.errors:
            if field_name not in self.fields:
                continue
            field = self.fields[field_name]
            field.widget.attrs['aria-invalid'] = 'true'
            field.widget.attrs['aria-describedby'] = f'{field.widget.attrs.get("id", f"id_{field_name}")}-error'


class ProfileInfoForm(ErrorAccessibilityMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ('username', 'first_name', 'email')
        labels = {
            'username': 'Username', 'first_name': 'Nama lengkap', 'email': 'Email',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        attrs = {
            'username': {'class': 'form-control', 'id': 'profile-username', 'autocomplete': 'username'},
            'first_name': {'class': 'form-control', 'id': 'profile-name', 'autocomplete': 'name', 'placeholder': 'Masukkan nama lengkap'},
            'email': {'class': 'form-control', 'id': 'profile-email', 'autocomplete': 'email', 'placeholder': 'nama@email.com'},
        }
        for field_name, field_attrs in attrs.items():
            self.fields[field_name].widget.attrs.update(field_attrs)
        self.fields['username'].error_messages['required'] = 'Username wajib diisi.'

    def clean_username(self):
        value = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=value).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Username tersebut sudah digunakan.')
        return value


class ProfilePasswordChangeForm(ErrorAccessibilityMixin, PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = {
            'old_password': 'Password saat ini',
            'new_password1': 'Password baru',
            'new_password2': 'Konfirmasi password baru',
        }
        ids = {
            'old_password': 'old-password',
            'new_password1': 'new-password',
            'new_password2': 'confirm-password',
        }
        autocomplete = {
            'old_password': 'current-password',
            'new_password1': 'new-password',
            'new_password2': 'new-password',
        }
        for field_name, field in self.fields.items():
            field.label = labels[field_name]
            field.widget.attrs.update({
                'class': 'form-control', 'id': ids[field_name],
                'autocomplete': autocomplete[field_name],
            })


class StaffCreationForm(ErrorAccessibilityMixin, forms.Form):
    first_name = forms.CharField(label='Nama staf', max_length=150)
    username = forms.CharField(label='Username login', max_length=150)
    password = forms.CharField(label='Password awal', widget=forms.PasswordInput)
    role = forms.ChoiceField(label='Role akun', choices=Employee.ROLE_CHOICES)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        attrs = {
            'first_name': {'class': 'form-control', 'id': 'staff-name', 'autocomplete': 'name', 'placeholder': 'Nama lengkap atau panggilan'},
            'username': {'class': 'form-control', 'id': 'staff-username', 'autocomplete': 'username', 'placeholder': 'Contoh: reception_1'},
            'password': {'class': 'form-control', 'id': 'staff-password', 'autocomplete': 'new-password', 'placeholder': 'Buat password untuk staf'},
            'role': {'class': 'form-control', 'id': 'staff-role'},
        }
        for field_name, field_attrs in attrs.items():
            self.fields[field_name].widget.attrs.update(field_attrs)

    def clean_first_name(self):
        return self.cleaned_data['first_name'].strip()

    def clean_username(self):
        value = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=value).exists():
            raise forms.ValidationError('Username sudah terdaftar.')
        return value

    def clean_password(self):
        value = self.cleaned_data['password']
        validate_password(value)
        return value


class TemporaryPasswordChangeForm(PasswordChangeForm):
    """Styled and localized field labels for the mandatory password reset flow."""

    field_labels = {
        'old_password': 'Password sementara',
        'new_password1': 'Password baru',
        'new_password2': 'Konfirmasi password baru',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, label in self.field_labels.items():
            field = self.fields[field_name]
            field.label = label
            field.widget.attrs.update({
                'class': 'form-control',
                'aria-describedby': f'{field_name}-help',
            })
        self.fields['old_password'].widget.attrs['autofocus'] = True

    def apply_error_accessibility(self):
        for field_name in self.errors:
            if field_name in self.fields:
                self.fields[field_name].widget.attrs['aria-invalid'] = 'true'
                self.fields[field_name].widget.attrs['aria-describedby'] = (
                    f'{field_name}-help id_{field_name}-error'
                )


class HotelProvisionForm(forms.Form):
    name = forms.CharField(label='Nama hotel', max_length=255)
    address = forms.CharField(label='Alamat', widget=forms.Textarea)
    phone = forms.CharField(label='Telepon', max_length=20)
    email = forms.EmailField(label='Email hotel')
    manager_name = forms.CharField(label='Nama manager', max_length=150)
    manager_email = forms.EmailField(label='Email manager')
    username = forms.CharField(label='Username manager', max_length=150)
    temporary_password = forms.CharField(label='Password sementara', widget=forms.PasswordInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values(): field.widget.attrs['class'] = 'form-control'
        self.fields['temporary_password'].widget.attrs['autocomplete'] = 'new-password'

    def clean_username(self):
        value = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=value).exists(): raise forms.ValidationError('Username manager sudah digunakan.')
        return value

    def clean_temporary_password(self):
        value = self.cleaned_data['temporary_password']
        validate_password(value)
        return value


class PlatformHotelEditForm(forms.ModelForm):
    class Meta:
        model = Hotel
        fields = ('name', 'address', 'phone', 'email')
        labels = {
            'name': 'Nama hotel',
            'address': 'Alamat',
            'phone': 'Telepon',
            'email': 'Email hotel',
        }
        widgets = {'address': forms.Textarea(attrs={'rows': 4, 'style': 'resize: none'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'


class PlatformManagerEditForm(forms.Form):
    manager_name = forms.CharField(label='Nama manager', max_length=150)
    manager_email = forms.EmailField(label='Email manager')
    username = forms.CharField(label='Username manager', max_length=150)

    def __init__(self, *args, manager, **kwargs):
        self.manager = manager
        initial = kwargs.setdefault('initial', {})
        initial.setdefault('manager_name', manager.user.first_name)
        initial.setdefault('manager_email', manager.user.email)
        initial.setdefault('username', manager.user.username)
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'

    def clean_username(self):
        value = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=value).exclude(pk=self.manager.user_id).exists():
            raise forms.ValidationError('Username manager sudah digunakan.')
        return value


class PlatformManagerPasswordResetForm(forms.Form):
    temporary_password = forms.CharField(
        label='Password sementara baru',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )
    confirm_reset = forms.BooleanField(
        label='Saya memahami manager harus mengganti password ini saat login berikutnya.',
        required=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['temporary_password'].widget.attrs['class'] = 'form-control'

    def clean_temporary_password(self):
        value = self.cleaned_data['temporary_password']
        validate_password(value)
        return value


class LegacyHotelAccessForm(forms.Form):
    active_until = forms.DateField(
        label='Masa aktif sampai tanggal',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    reason = forms.CharField(
        label='Alasan penetapan',
        widget=forms.Textarea(attrs={'rows': 3, 'style': 'resize: none'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'

    def clean_reason(self):
        value = self.cleaned_data['reason'].strip()
        if not value:
            raise forms.ValidationError('Alasan penetapan wajib diisi.')
        return value


class SubscriptionPaymentForm(forms.Form):
    plan = forms.ChoiceField(label='Paket', choices=HotelSubscriptionPayment.Plan.choices)
    amount = forms.DecimalField(label='Nominal (Rp)', min_value=1, max_digits=12, decimal_places=2)
    payment_method = forms.ChoiceField(label='Metode', choices=HotelSubscriptionPayment.PaymentMethod.choices)
    reference_number = forms.CharField(label='Nomor referensi', max_length=100, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values(): field.widget.attrs['class'] = 'form-control'


class VoidSubscriptionPaymentForm(forms.Form):
    reason = forms.CharField(label='Alasan void', widget=forms.Textarea)

    def clean_reason(self):
        return self.cleaned_data['reason'].strip()


class HotelLifecycleActionForm(forms.Form):
    action = forms.ChoiceField(choices=(('suspend', 'Tangguhkan'), ('activate', 'Aktifkan'), ('archive', 'Arsipkan'), ('restore', 'Pulihkan')))
    reason = forms.CharField(label='Alasan', required=False, widget=forms.Textarea)

    def clean(self):
        data = super().clean()
        if data.get('action') in {'suspend', 'archive'} and not (data.get('reason') or '').strip():
            self.add_error('reason', 'Alasan wajib diisi untuk tindakan ini.')
        return data
