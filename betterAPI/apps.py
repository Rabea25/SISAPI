from django.apps import AppConfig


class BetterapiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "betterAPI"

    def ready(self):
        # Connect cache-invalidation signals once the models exist.
        from .caching import register_invalidation

        register_invalidation()
