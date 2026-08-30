from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'integrations'
    verbose_name = 'Distribution Integrations'

    def ready(self):
        from integrations.adapters.fake import register_fake_adapter
        from integrations import signals  # noqa: F401

        register_fake_adapter()
