from django.db import models
from django.contrib.auth.models import User

class Hotel(models.Model):
    name = models.CharField(max_length=255)
    address = models.TextField()
    phone = models.CharField(max_length=20)
    email = models.EmailField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class Employee(models.Model):
    ROLE_CHOICES = (
        ('MANAGER', 'Owner / Manager'),
        ('FRONTDESK', 'Front Desk / Staf'),
    )

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='employees')
    position = models.CharField(max_length=100, blank=True, null=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='FRONTDESK')

    def is_manager(self):
        return self.role == 'MANAGER' or self.user.is_superuser

    def __str__(self):
        return f"{self.user.username} - {self.hotel.name}"