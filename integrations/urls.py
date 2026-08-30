from django.urls import path

from integrations import views


app_name = 'integrations'

urlpatterns = [
    path(
        'webhooks/<uuid:webhook_public_id>/',
        views.inbound_webhook,
        name='inbound_webhook',
    ),
    path('', views.connection_list, name='connection_list'),
    path('connections/add/', views.connection_create, name='connection_create'),
    path('connections/<int:pk>/', views.connection_detail, name='connection_detail'),
    path('connections/<int:pk>/edit/', views.connection_edit, name='connection_edit'),
    path(
        'connections/<int:connection_pk>/mappings/add/',
        views.mapping_create,
        name='mapping_create',
    ),
    path(
        'connections/<int:connection_pk>/mappings/<int:pk>/edit/',
        views.mapping_edit,
        name='mapping_edit',
    ),
    path(
        'connections/<int:connection_pk>/inbound/<int:pk>/retry/',
        views.retry_inbound,
        name='retry_inbound',
    ),
    path(
        'connections/<int:connection_pk>/outbound/<int:pk>/retry/',
        views.retry_outbound,
        name='retry_outbound',
    ),
    path(
        'connections/<int:connection_pk>/reconcile/',
        views.reconcile_availability,
        name='reconcile_availability',
    ),
    path(
        'connections/<int:connection_pk>/fake-reservation/',
        views.simulate_fake_reservation,
        name='simulate_fake_reservation',
    ),
]
