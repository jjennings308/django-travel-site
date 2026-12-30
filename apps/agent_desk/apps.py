from django.apps import AppConfig


class AgentDeskConfig(AppConfig):
    name = "apps.agent_desk"
    label = "agent_desk"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import signals  # noqa: F401  (attachment files go with their messages)
