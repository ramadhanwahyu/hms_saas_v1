from django.urls import path
from . import views

app_name = 'dashboard'

urlpatterns = [
    path('', views.dashboard_home, name='dashboard'),
    path('profile/', views.profile_settings, name='profile'),
    path('password/temporary/', views.temporary_password_change, name='temporary_password_change'),
    path('platform/hotels/', views.platform_hotel_list, name='platform_hotel_list'),
    path('platform/hotels/add/', views.platform_hotel_add, name='platform_hotel_add'),
    path('platform/hotels/<int:hotel_id>/', views.platform_hotel_detail, name='platform_hotel_detail'),
    path('platform/hotels/<int:hotel_id>/manage/', views.platform_hotel_manage, name='platform_hotel_manage'),
    path('platform/hotels/<int:hotel_id>/normalize-access/', views.platform_hotel_normalize_access, name='platform_hotel_normalize_access'),
    path('platform/hotels/<int:hotel_id>/payments/add/', views.platform_subscription_payment_add, name='platform_subscription_payment_add'),
    path('platform/hotels/<int:hotel_id>/payments/<int:payment_id>/void/', views.platform_subscription_payment_void, name='platform_subscription_payment_void'),
    path('platform/hotels/<int:hotel_id>/lifecycle/', views.platform_hotel_lifecycle_action, name='platform_hotel_lifecycle_action'),
    path('staff/', views.staff_list, name='staff_list'),
    path('staff/add/', views.staff_add, name='staff_add'),
    path('staff/toggle/<int:employee_id>/', views.staff_toggle_status, name='staff_toggle_status'),
]
