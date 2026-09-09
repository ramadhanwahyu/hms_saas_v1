from django.urls import path

from . import views


app_name = 'rooms'

urlpatterns = [
    path('', views.room_list, name='room_list'),
    path('add/', views.room_add, name='room_add'),
    path('<int:pk>/edit/', views.room_edit, name='room_edit'),
    path('<int:pk>/delete/confirm/', views.room_delete_confirm, name='room_delete_confirm'),
    path('<int:pk>/delete/', views.room_delete, name='room_delete'),
    path('<int:pk>/retire/', views.room_retire, name='room_retire'),
    path('<int:pk>/restore/', views.room_restore, name='room_restore'),
    path('categories/', views.category_list, name='category_list'),
    path('categories/add/', views.category_add, name='category_add'),
    path('categories/<int:pk>/edit/', views.category_edit, name='category_edit'),
    path('categories/<int:pk>/delete/confirm/', views.category_delete_confirm, name='category_delete_confirm'),
    path('categories/<int:pk>/delete/', views.category_delete, name='category_delete'),
]
