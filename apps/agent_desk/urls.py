from django.urls import path

from . import views

app_name = "agent_desk"

urlpatterns = [
    path("", views.agent_page, name="agent"),
    path("ask/", views.ask, name="ask"),
    path("requests/", views.my_requests, name="requests"),
    path("requests/<int:pk>/", views.conversation, name="request"),
    path("requests/<int:pk>/stage/", views.change_stage, name="stage"),
    path("requests/<int:pk>/trip/", views.link_trip, name="link_trip"),
    path("requests/<int:pk>/access/", views.trip_access, name="trip_access"),
    path("requests/<int:pk>/files/<int:message_pk>/", views.attachment, name="attachment"),
    path("desk/", views.desk, name="desk"),
    path("staff/", views.overview, name="overview"),
]
