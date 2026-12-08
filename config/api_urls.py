from django.urls import path
from accounts.api import LoginAPIView, LogoutAPIView, MeAPIView, SwitchRoleAPIView
from emergency_requests.api import (
    HospitalDraftListCreateAPIView,
    RequestReportUploadAPIView,
    ReportDownloadAPIView,
    VerifyAndSubmitRequestAPIView,
    RequestDetailAPIView,
    CancelRequestAPIView,
    CloseRequestAPIView,
    ExpandSearchAPIView,
    PublicEmergencyHelpAPIView,
    PublicRequestStatusAPIView,
)
from inventory.api import (
    BloodBankInventoryListCreateAPIView,
    InventoryAdjustAPIView,
    InventoryVerifyFreshnessAPIView,
)
from notifications.api import AlertListAPIView, AlertRespondAPIView, NotificationRetryAPIView
from reservations.api import (
    ReservationListCreateAPIView,
    ReservationDispatchAPIView,
    ReservationReceiveAPIView,
    ReservationReleaseAPIView,
)
from ambulances.api import (
    EMSTripListCreateAPIView,
    EMSTripStatusAPIView,
    EMSTripLocationAPIView,
    EMSTripSimulateStepAPIView,
    EMSTripPreAlertAPIView,
)
from dashboard.api_admin import (
    AdminOperationsAPIView,
    AdminVerifyInstitutionAPIView,
    AdminUserStatusAPIView,
    AdminAuditListAPIView,
)

urlpatterns = [
    # Auth
    path("auth/login", LoginAPIView.as_view(), name="api_login"),
    path("auth/logout", LogoutAPIView.as_view(), name="api_logout"),
    path("auth/switch-role", SwitchRoleAPIView.as_view(), name="api_switch_role"),
    path("me", MeAPIView.as_view(), name="api_me"),

    # Public unverified request
    path("public/requests", PublicEmergencyHelpAPIView.as_view(), name="api_public_request_create"),
    path("public/requests/<str:request_code>", PublicRequestStatusAPIView.as_view(), name="api_public_request_status"),

    # Hospital & Emergency Requests
    path("hospital/requests/drafts", HospitalDraftListCreateAPIView.as_view(), name="api_hospital_drafts"),
    path("requests/<uuid:request_id>/reports", RequestReportUploadAPIView.as_view(), name="api_request_report_upload"),
    path("requests/<uuid:request_id>/reports/<uuid:report_id>/download", ReportDownloadAPIView.as_view(), name="api_report_download"),
    path("requests/<uuid:request_id>/verify", VerifyAndSubmitRequestAPIView.as_view(), name="api_request_verify"),
    path("requests/<uuid:request_id>", RequestDetailAPIView.as_view(), name="api_request_detail"),
    path("requests/<uuid:request_id>/cancel", CancelRequestAPIView.as_view(), name="api_request_cancel"),
    path("requests/<uuid:request_id>/close", CloseRequestAPIView.as_view(), name="api_request_close"),
    path("requests/<uuid:request_id>/expand-search", ExpandSearchAPIView.as_view(), name="api_request_expand_search"),

    # Blood Bank Inventory
    path("blood-bank/inventory", BloodBankInventoryListCreateAPIView.as_view(), name="api_inventory_list_create"),
    path("blood-bank/inventory/<uuid:item_id>/adjust", InventoryAdjustAPIView.as_view(), name="api_inventory_adjust"),
    path("blood-bank/inventory/<uuid:item_id>/verify", InventoryVerifyFreshnessAPIView.as_view(), name="api_inventory_verify"),

    # Alerts & Notifications
    path("alerts", AlertListAPIView.as_view(), name="api_alert_list"),
    path("alerts/<uuid:alert_id>/respond", AlertRespondAPIView.as_view(), name="api_alert_respond"),
    path("notifications/<uuid:delivery_id>/retry", NotificationRetryAPIView.as_view(), name="api_notification_retry"),

    # Reservations
    path("reservations", ReservationListCreateAPIView.as_view(), name="api_reservations"),
    path("reservations/<uuid:reservation_id>/dispatch", ReservationDispatchAPIView.as_view(), name="api_reservation_dispatch"),
    path("reservations/<uuid:reservation_id>/receive", ReservationReceiveAPIView.as_view(), name="api_reservation_receive"),
    path("reservations/<uuid:reservation_id>/release", ReservationReleaseAPIView.as_view(), name="api_reservation_release"),

    # Ambulance / EMS
    path("ems/trips", EMSTripListCreateAPIView.as_view(), name="api_ems_trips"),
    path("ems/trips/<uuid:trip_id>/status", EMSTripStatusAPIView.as_view(), name="api_ems_trip_status"),
    path("ems/trips/<uuid:trip_id>/location", EMSTripLocationAPIView.as_view(), name="api_ems_trip_location"),
    path("ems/trips/<uuid:trip_id>/simulate-step", EMSTripSimulateStepAPIView.as_view(), name="api_ems_trip_simulate_step"),
    path("ems/trips/<uuid:trip_id>/pre-alert", EMSTripPreAlertAPIView.as_view(), name="api_ems_trip_pre_alert"),

    # Admin Operations
    path("admin/operations", AdminOperationsAPIView.as_view(), name="api_admin_operations"),
    path("admin/institutions/<uuid:institution_id>/verify", AdminVerifyInstitutionAPIView.as_view(), name="api_admin_verify_institution"),
    path("admin/users/<uuid:user_id>/status", AdminUserStatusAPIView.as_view(), name="api_admin_user_status"),
    path("admin/audit", AdminAuditListAPIView.as_view(), name="api_admin_audit"),
]
