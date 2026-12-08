from django.urls import path
from dashboard import views

urlpatterns = [
    path("", views.login_view, name="home"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("portal/", views.portal_redirect_view, name="portal_redirect"),
    path("roles/", views.role_select_view, name="role_select"),
    path("public-help/", views.public_help_view, name="public_help"),

    # Hospital Portal
    path("hospital/", views.hospital_dashboard_view, name="hospital_dashboard"),
    path("hospital/requests/new/", views.hospital_request_create_view, name="hospital_request_create"),
    path("hospital/requests/<uuid:request_id>/", views.hospital_request_detail_view, name="hospital_request_detail"),

    # Blood Bank Portal
    path("blood-bank/", views.blood_bank_dashboard_view, name="blood_bank_dashboard"),

    # EMS / Ambulance Portal
    path("ems/", views.ems_portal_view, name="ems_portal"),

    # Admin Portal
    path("admin-portal/", views.admin_portal_view, name="admin_portal"),

    # Shared
    path("notifications/", views.notifications_centre_view, name="notifications_centre"),
    path("profile/", views.profile_view, name="profile"),
]
