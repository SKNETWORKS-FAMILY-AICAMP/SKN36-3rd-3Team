from django.urls import path
from .views import InternalProfileView, UserProfileView

app_name = "profiles"

urlpatterns = [
    path("internal/profile/", InternalProfileView.as_view(), name="internal-profile"),
    path("profile/", UserProfileView.as_view(), name="profile"),
]