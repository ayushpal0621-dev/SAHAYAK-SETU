# Sahayak Setu — Requirements Traceability Matrix (SRS v2.0)

> **Source of Truth**: [Sahayak_Setu_Comprehensive_SRS_v2.pdf](file:///Users/ayushpal/Desktop/SETU/docs/Sahayak_Setu_Comprehensive_SRS_v2.pdf)  
> **Safety Boundary**: Sahayak Setu is a coordination system. It does not diagnose, prescribe, determine transfusion compatibility, allocate organs, replace ambulance dispatch, or independently control traffic infrastructure.

---

## 1. P0 Functional Requirements (MVP)

| Req ID | Priority | Feature | Backend Implementation | Frontend Implementation | Database Entities | Test Case(s) | Status |
|---|---|---|---|---|---|---|---|
| FR-001 | P0 | Login for Hospital, Ambulance/EMS, Blood Bank, Admin | `accounts/views.py`, `accounts/api.py` (`POST /api/v1/auth/login`, `GET /api/v1/me`) | `login.html`, `role_select.html`, `app.js` | `User`, `Membership` | `test_auth_roles` | COMPLETED |
| FR-002 | P0 | Server-side role & institution permissions on every protected API | `accounts/permissions.py` (DRF & view decorators) | Role UI switcher (display-only; server enforces) | `User`, `Membership`, `RolePermission` | `test_rbac_enforcement`, `T11` | COMPLETED |
| FR-003 | P0 | Institution verification; unverified cannot issue verified requests or edit live stock | `institutions/services.py`, `accounts/permissions.py` (`IsVerifiedInstitution`) | Pending verification banner & disabled actions | `Institution` | `test_unverified_institution_blocked`, `AC-002` | COMPLETED |
| FR-004 | P0 | Activation, suspension, password reset, session revocation | `accounts/services.py`, `accounts/api.py`, Django auth views | `admin_dashboard.html`, `profile.html`, password reset flow | `User`, `UserSession` / Django sessions | `test_account_lifecycle` | COMPLETED |
| FR-006 | P0 | Audit security-sensitive account and permission changes | `audit/services.py` (`log_audit_event`) | `audit_log.html` | `AuditEvent` | `test_audit_security_changes`, `AC-014` | COMPLETED |
| FR-010 | P0 | Authorised hospital staff can create blood emergency request | `emergency_requests/services.py`, `POST /api/v1/hospital/requests/drafts` | `hospital_dashboard.html`, `request_create.html` | `EmergencyRequest`, `PatientReference` | `test_create_blood_request`, `AC-001` | COMPLETED |
| FR-011 | P0 | Request fields: ID, facility, patient/encounter ref, group/Rh, component, qty/unit, urgency, deadline, status | `emergency_requests/models.py`, `serializers.py` | `request_create.html`, `request_detail.html` | `EmergencyRequest`, `PatientReference`, `Institution` | `test_request_fields_validation`, `AC-001` | COMPLETED |
| FR-012 | P0 | Authorised clinician confirmation required before VERIFIED state and alerts | `emergency_requests/services.py` (`verify_and_submit_request`), `POST /api/v1/requests/{id}/verify` | `request_review.html` (clinician confirm button) | `EmergencyRequest` | `test_clinician_verification_required`, `T01`, `AC-003` | COMPLETED |
| FR-013 | P0 | Validate required fields and show field-level actionable errors | DRF serializers & `core/exceptions.py` (`field_errors` envelope) | Inline field validation errors in JS/templates | `EmergencyRequest` | `test_field_validation_errors`, `T01` | COMPLETED |
| FR-014 | P0 | Detect likely duplicate active request; allow audited override with reason | `emergency_requests/services.py` (`detect_duplicate_request`) | Duplicate warning modal + override reason input | `EmergencyRequest`, `AuditEvent` | `test_duplicate_request_detection` | COMPLETED |
| FR-015 | P0 | Support amend/cancel/close with reason and audit | `emergency_requests/services.py` (`amend_request`, `cancel_request`, `close_request`) | `request_detail.html` action modals | `EmergencyRequest`, `Alert`, `Reservation`, `AuditEvent` | `test_request_amend_cancel_close`, `T12` | COMPLETED |
| FR-016 | P0 | Public-submitted request remains UNVERIFIED; cannot alert banks until institution confirms | `emergency_requests/api.py` (`POST /api/v1/public/requests`), `services.py` | `public_help.html`, `hospital_dashboard.html` | `EmergencyRequest` | `test_public_request_unverified`, `T10` | COMPLETED |
| FR-017 | P0 | Show lifecycle, tier, notified facilities, responses and confirmation | `emergency_requests/api.py` (`GET /api/v1/requests/{id}`) | `request_detail.html` | `EmergencyRequest`, `Alert`, `BankResponse`, `Reservation`, `AuditEvent` | `test_request_tracking_view` | COMPLETED |
| FR-020 | P0 | Accept configured image/PDF formats with configurable size/page limit | `emergency_requests/validators.py`, `POST /api/v1/requests/{id}/reports` | `request_create.html` file upload | `ReportArtifact` | `test_report_upload_validation` | COMPLETED |
| FR-021 | P0 | Extract configured candidate fields and source page/region | `core/adapters/ocr.py` (Tesseract + PyMuPDF adapter) | `ocr_review.html` | `ReportArtifact`, `OCRField` | `test_ocr_extraction` | COMPLETED |
| FR-022 | P0 | Mark each field extracted, manually entered, corrected, or unverified | `emergency_requests/models.py` (`OCRField.verification_status`) | `ocr_review.html` status badges | `OCRField` | `test_ocr_field_status_tracking` | COMPLETED |
| FR-023 | P0 | Show confidence/uncertainty and flag low-confidence fields (and conflicts) | `core/adapters/ocr.py`, `emergency_requests/services.py` | `ocr_review.html` confidence & conflict banners | `OCRField` | `test_ocr_conflicting_fields`, `T02` | COMPLETED |
| FR-024 | P0 | OCR creates draft only; cannot decide need or send alert | `emergency_requests/services.py` | `ocr_review.html` | `EmergencyRequest`, `OCRField` | `test_ocr_draft_only`, `T01`, `AC-003` | COMPLETED |
| FR-025 | P0 | OCR failure permits same-form manual entry | `emergency_requests/services.py` (graceful fallback) | `ocr_review.html` / `request_create.html` | `EmergencyRequest`, `ReportArtifact` | `test_ocr_failure_manual_fallback`, `AC-004` | COMPLETED |
| FR-026 | P0 | Capture clinician reviewer identity/time before submission | `emergency_requests/services.py` (`verified_by`, `verified_at`) | `request_review.html` | `EmergencyRequest`, `OCRField` | `test_clinician_reviewer_captured` | COMPLETED |
| FR-027 | P0 | Report retention configured; avoid unnecessary duplicate storage (checksum dedup) | `emergency_requests/models.py` (`checksum`, `retention_until`) | `request_detail.html` | `ReportArtifact` | `test_report_retention_and_checksum` | COMPLETED |
| FR-030 | P0 | Authorised blood bank staff can create/update configured blood component inventory | `inventory/services.py`, `GET/POST /api/v1/blood-bank/inventory` | `blood_bank_dashboard.html`, `inventory.html` | `InventoryItem` | `test_inventory_crud` | COMPLETED |
| FR-031 | P0 | Store group/Rh, component, qty/unit, status, expiry/batch, source, updated/verified timestamps | `inventory/models.py` | `inventory.html` | `InventoryItem` | `test_inventory_fields` | COMPLETED |
| FR-032 | P0 | Distinguish AVAILABLE, RESERVED, ISSUED, EXPIRED, QUARANTINED, STALE/UNVERIFIED | `inventory/models.py`, `inventory/services.py` | `inventory.html` explicit text badges | `InventoryItem` | `test_inventory_states`, `AC-005` | COMPLETED |
| FR-033 | P0 | Display freshness; stale stock cannot be labelled confirmed available | `inventory/services.py` (`is_fresh`), `matching/services.py` | `inventory.html` freshness indicator | `InventoryItem` | `test_stale_stock_excluded`, `T07`, `AC-005` | COMPLETED |
| FR-034 | P0 | Stock adjustment requires authorised user, reason and audit | `inventory/services.py` (`adjust_stock`) | `inventory.html` adjustment modal | `InventoryItem`, `AuditEvent` | `test_stock_adjustment_audit` | COMPLETED |
| FR-035 | P0 | Reserve only after authorised bank confirmation | `reservations/services.py`, `POST /api/v1/reservations` | `blood_bank_dashboard.html` | `Reservation`, `BankResponse` | `test_reservation_requires_bank_auth` | COMPLETED |
| FR-036 | P0 | Reservation is atomic and prevents concurrent over-reservation | `reservations/services.py` (`select_for_update()` in `transaction.atomic()`) | Conflict error + UI refresh | `Reservation`, `InventoryItem` | `test_concurrent_reservation_prevention`, `T04`, `AC-009` | COMPLETED |
| FR-037 | P0 | Support configured reservation expiry/release policy | `reservations/services.py`, `reservations/tasks.py` | `reservations.html` | `Reservation`, `InventoryItem` | `test_reservation_expiry_and_release` | COMPLETED |
| FR-040 | P0 | Filter candidates using clinically reviewed compatibility rules, component, stock status, quantity | `matching/services.py`, `matching/models.py` (`CompatibilityRuleSet`) | `request_detail.html` | `CompatibilityRuleSet`, `InventoryItem`, `Institution` | `test_matching_compatibility_and_stock`, `AC-005` | COMPLETED |
| FR-041 | P0 | Compatibility rules versioned/configurable/clinically approved; block matching if unconfigured | `matching/models.py`, `matching/services.py` | Admin rule config / error notice | `CompatibilityRuleSet` | `test_unconfigured_compatibility_blocks_matching` | COMPLETED |
| FR-042 | P0 | Rank deterministically by verified availability, freshness, road ETA, response state | `matching/services.py` (`rank_candidates`) | `request_detail.html` | `Institution`, `InventoryItem`, `Alert` | `test_deterministic_ranking` | COMPLETED |
| FR-043 | P0 | Configurable progressive tiers based on road ETA/network region, not only straight-line radius | `matching/models.py` (`SearchPolicy`), `matching/services.py` | `request_detail.html` tier display | `SearchPolicy`, `Alert` | `test_progressive_tiers_and_routing_fallback`, `AC-006` | COMPLETED |
| FR-044 | P0 | Expand when response window expires or confirmed quantity is insufficient | `matching/services.py` (`expand_search_tier`), `matching/tasks.py` | `request_detail.html` | `EmergencyRequest`, `Alert`, `SearchPolicy` | `test_tier_expansion_and_partial`, `T03`, `T05`, `AC-006` | COMPLETED |
| FR-045 | P0 | Urgent/rare policy may notify wider tiers in parallel | `matching/services.py` | `request_detail.html` | `SearchPolicy`, `EmergencyRequest`, `AuditEvent` | `test_urgent_parallel_search`, `T06`, `AC-007` | COMPLETED |
| FR-046 | P0 | Stop creating new alerts when required qty confirmed/reserved; resolve already-sent alerts | `matching/services.py`, `reservations/services.py` | `blood_bank_dashboard.html`, `request_detail.html` | `Alert`, `Reservation`, `EmergencyRequest` | `test_stop_alerts_when_fulfilled` | COMPLETED |
| FR-047 | P0 | Escalate unresolved shortage to authorised hospital coordinator | `matching/services.py` (Tier 4 escalation) | `hospital_dashboard.html` shortage panel | `EmergencyRequest`, `Alert`, `NotificationDelivery` | `test_shortage_escalation`, `T06` | COMPLETED |
| FR-050 | P0 | Provide role-specific notification templates | `notifications/templates.py`, `notifications/services.py` | `notifications.html` | `NotificationDelivery` | `test_role_specific_notifications` | COMPLETED |
| FR-051 | P0 | Bank alert shows minimum actionable fields: group/component, qty, deadline, facility, ETA, response | `notifications/templates.py`, `notifications/api.py` | `blood_bank_dashboard.html` alert card | `Alert`, `NotificationDelivery` | `test_bank_alert_card_content`, `AC-008` | COMPLETED |
| FR-052 | P0 | Do not include full report or unnecessary identifiers in push/SMS | `notifications/templates.py` | `notifications.html` | `NotificationDelivery` | `test_notification_privacy_minimization`, `AC-010` | COMPLETED |
| FR-053 | P0 | Responses: AVAILABLE, PARTIAL, UNAVAILABLE, CLARIFICATION | `notifications/api.py` (`POST /api/v1/alerts/{id}/respond`) | `blood_bank_dashboard.html` response modal | `BankResponse`, `Alert` | `test_bank_responses`, `AC-008`, `T03` | COMPLETED |
| FR-054 | P0 | Record CREATED/QUEUED/SENT/DELIVERED/FAILED/etc.; never claim delivery without evidence | `notifications/models.py`, `core/adapters/notifications.py` | `notifications.html`, `admin_dashboard.html` | `NotificationDelivery`, `Alert` | `test_notification_delivery_states` | COMPLETED |
| FR-055 | P0 | Retry transient failure with bounded backoff and expose failure | `notifications/tasks.py`, `notifications/services.py` | `admin_dashboard.html`, `notifications.html` | `NotificationDelivery` | `test_notification_retry_and_failure`, `T08` | COMPLETED |
| FR-056 | P0 | Idempotency/duplicate suppression for alert and response | `notifications/services.py`, `matching/services.py` (`idempotency_key`) | `request_detail.html` | `Alert`, `BankResponse` | `test_duplicate_alert_suppression`, `T05` | COMPLETED |
| FR-060 | P0 | Support approved vehicle records and dispatcher assignment | `ambulances/models.py`, `ambulances/services.py`, `POST /api/v1/ems/trips` | `ems_dispatcher.html` | `Vehicle`, `Trip` | `test_ems_trip_assignment` | COMPLETED |
| FR-061 | P0 | Crew sees assigned trips and minimum transport information only | `ambulances/api.py`, `accounts/permissions.py` | `ems_crew.html` | `Trip`, `Vehicle` | `test_crew_assigned_trips_only` | COMPLETED |
| FR-062 | P0 | Trip screen displays pickup, destination, map/route, GPS, ETA, elapsed time | `tracking/api.py`, `ambulances/api.py` | `ems_crew.html`, `ems_dispatcher.html` (Leaflet) | `Trip`, `LocationSample` | `test_trip_tracking_display`, `AC-011` | COMPLETED |
| FR-063 | P0 | Capture assigned, accepted, at_pickup, en_route, at_hospital, handover, cancelled timestamps | `ambulances/models.py`, `ambulances/services.py` | `ems_crew.html` large touch buttons | `Trip` | `test_trip_lifecycle_timestamps` | COMPLETED |
| FR-064 | P0 | Send destination hospital pre-alert based on configurable ETA/dispatch policy | `tracking/services.py`, `notifications/services.py` | `hospital_dashboard.html` incoming ambulances | `Trip`, `NotificationDelivery` | `test_hospital_pre_alert`, `AC-011` | COMPLETED |
| FR-065 | P0 | Mark ETA as estimate and show stale GPS/provider failure | `tracking/services.py` | `ems_crew.html`, `hospital_dashboard.html` stale badges | `Trip`, `LocationSample` | `test_stale_gps_eta_indication`, `T09`, `AC-012` | COMPLETED |
| FR-066 | P0 | Stop tracking or apply approved retention after trip completion | `tracking/services.py`, `ems_crew.js` | `ems_crew.html` | `Trip`, `LocationSample` | `test_gps_stops_on_completion` | COMPLETED |
| FR-070 | P0 | Admin can approve/reject institution verification with reason | `institutions/services.py`, `dashboard/api_admin.py` | `admin_dashboard.html` | `Institution`, `AuditEvent` | `test_admin_institution_verification`, `AC-002` | COMPLETED |
| FR-071 | P0 | Admin manages account activation, role and institution link | `accounts/services.py`, `dashboard/api_admin.py` | `admin_dashboard.html` | `User`, `Membership`, `AuditEvent` | `test_admin_user_management` | COMPLETED |
| FR-072 | P0 | Admin dashboard shows requests, failures, stale stock, active trips, system health | `dashboard/api_admin.py` (`GET /api/v1/admin/operations`) | `admin_dashboard.html` | All operational models | `test_admin_operations_dashboard` | COMPLETED |
| FR-073 | P0 | Admin has no default unrestricted report access | `accounts/permissions.py`, `emergency_requests/api.py` | Denied view + security audit | `ReportArtifact`, `AuditEvent` | `test_admin_report_access_denied`, `T11`, `AC-013` | COMPLETED |
| FR-074 | P0 | Admin operational changes are audited | `audit/services.py` | `audit_log.html` | `AuditEvent` | `test_admin_changes_audited`, `AC-014` | COMPLETED |

---

## 2. P0 Security & Non-Functional Requirements

| Req ID | Priority | Feature | Implementation | Test Case | Status |
|---|---|---|---|---|---|
| SEC-001 | P0 | TLS/HTTPS in production | `config/settings/prod.py` (`SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS`) | Config check | COMPLETED |
| SEC-002 | P0 | Django-approved password hashing | `AUTH_PASSWORD_VALIDATORS`, PBKDF2/Argon2 | `test_password_hashing` | COMPLETED |
| SEC-003 | P0 | Server-side role/institution/object permissions | `accounts/permissions.py` on all endpoints | `test_rbac_enforcement` | COMPLETED |
| SEC-004 | P0 | Private file storage, allowlisted type, size validation, malware scan hook | `emergency_requests/validators.py`, `MEDIA_ROOT` private + signed URL view | `test_file_security_and_access` | COMPLETED |
| SEC-005 | P0 | Secrets in env vars, never source control | `.env.example`, `os.environ.get`, `.gitignore` | Static check | COMPLETED |
| SEC-006 | P0 | Sensitive actions require policy-defined auth/approval | Clinician confirm, bank supervisor stock adjust, admin verification | `test_sensitive_action_approvals` | COMPLETED |
| SEC-007 | P0 | Audit privileged & institution-owner actions | `audit/services.py` | `test_audit_immutability` | COMPLETED |
| SEC-008 | P0 | Rate-limit login, public request, OCR, alert endpoints | DRF `ScopedRateThrottle` / `AnonRateThrottle` | `test_rate_limiting` | COMPLETED |
| SEC-009 | P0 | CSRF protection for cookie auth; narrow CORS | Django `CsrfViewMiddleware`, `CORS_ALLOWED_ORIGINS` | `test_csrf_and_cors` | COMPLETED |
| SEC-010 | P0 | Encrypted backup documentation & scripts | `docs/DEPLOYMENT.md` & backup notes | Doc check | COMPLETED |
| NFR-001..012 | P0 | Usability, p95 ≤2s, queueing, graceful degradation, accessibility, observability, data quality | Modular services, structured logging, explicit UI states, ARIA labels | Integration & UI checks | COMPLETED |

---

## 3. Future Scope (Explicitly Excluded from MVP Execution)

| Req ID | Priority | Feature | Notes |
|---|---|---|---|
| FR-005 | P1 | MFA for privileged/institutional accounts | Data model has `mfa_enabled` placeholder; full TOTP/WebAuthn in P1 |
| FR-018 | P1 | Escalation to hospital coordination staff (extended workflow) | Basic Tier 4 coordinator alert in MVP; extended escalation rules in P1 |
| FR-028 | P1 | Approved EHR/document adapter | Adapter interface stubbed; EHR integration in P1 |
| FR-038 | P1 | Barcode/QR unit identification | Future P1 |
| FR-048 | P1 | Per-pilot dynamic tier/region/group UI editor | Seeded/DB-backed `SearchPolicy` in MVP; full pilot editor in P1 |
| FR-057 | P1 | Approved push & SMS fallback channel | Adapter pattern implemented with local/simulated provider in MVP |
| FR-067 | P1 | Dispatcher reassign/cancel with reason and audit | Basic cancel in MVP; full reassign workflow in P1 |
| FR-075 | P1 | De-identified operational metrics export | Future P1 |
| FR-080..082 | P1 | Consent-based donor recall | Explicitly future scope (P1) |
| FR-068, FR-083, FR-084 | P2 | Traffic priority, medicine coordination, organ coordination | Explicitly future scope (P2) |
| FR-085 | OUT | Shopping coupons, cash or material inducement for donation | Permanently excluded (OUT) |
