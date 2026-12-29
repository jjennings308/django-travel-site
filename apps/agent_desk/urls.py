from django.urls import path

from . import views

app_name = "agent_desk"

urlpatterns = [path("", views.agent_page, name="agent")]
