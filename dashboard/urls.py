from django.urls import path
from . import views

app_name = 'dashboard'

urlpatterns = [
    path('', views.dashboard_home, name='dashboard'),
    path('profile/', views.profile_settings, name='profile'),
    path('staff/', views.staff_list, name='staff_list'),
    path('staff/add/', views.staff_add, name='staff_add'),
    path('staff/toggle/<int:employee_id>/', views.staff_toggle_status, name='staff_toggle_status'),
]