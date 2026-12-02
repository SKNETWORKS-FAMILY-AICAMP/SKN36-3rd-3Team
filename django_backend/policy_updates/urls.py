from django.urls import path

from .views import PolicyUpdateIngestView

app_name = 'policy_updates'
urlpatterns = [
    path('ingest/', PolicyUpdateIngestView.as_view(), name='ingest'),
]
