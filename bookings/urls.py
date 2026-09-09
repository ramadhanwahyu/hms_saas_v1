from django.urls import path
from . import views

app_name = 'bookings'

urlpatterns = [
    path('add/', views.add_booking, name='add_booking'),
    path('detail/<int:pk>/', views.detail_booking, name='detail_booking'),
    path('detail/<int:pk>/add-payment/', views.add_payment, name='add_payment'),
    path('detail/<int:pk>/check-in/', views.action_check_in, name='action_check_in'),
    path('detail/<int:pk>/check-out/', views.action_check_out, name='action_check_out'),
    path('', views.booking_list, name='booking_list'),
    path('<int:pk>/edit/', views.edit_booking, name='edit_booking'),
    path('<int:pk>/cancel/confirm/', views.cancel_booking_confirm, name='cancel_booking_confirm'),
    path('<int:pk>/cancel/', views.cancel_booking, name='cancel_booking'),
    path('detail/<int:pk>/invoice/thermal/', views.invoice_thermal, name='invoice_thermal'),
    path('detail/<int:pk>/invoice/pdf/', views.invoice_pdf, name='invoice_pdf'),
    path('calendar/', views.booking_calendar, name='booking_calendar'),

    path('reports/', views.monthly_report, name='monthly_report'),
    path('reports/export/', views.export_excel, name='export_excel'),
]
