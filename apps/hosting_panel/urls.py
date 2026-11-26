from django.urls import path

from apps.hosting_panel import views

app_name = "hosting_panel"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path(
        "services/<int:service_id>/gauges/",
        views.resource_gauges_partial,
        name="resource_gauges",
    ),
    path(
        "services/<int:service_id>/ssl/issue/",
        views.trigger_ssl_issue,
        name="trigger_ssl_issue",
    ),
]
