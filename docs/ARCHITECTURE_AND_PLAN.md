# Sahayak Setu — Architecture & Implementation Plan

## 1. System Architecture

Sahayak Setu is a modular Django + Django REST Framework + PostgreSQL/PostGIS + Redis/Celery application with a server-rendered Django template + Vanilla JavaScript + Leaflet frontend.

### 1.1 Django App Structure

```
sahayak_setu/
├── config/                  # Settings (base, dev, prod), ASGI/WSGI, Celery, URLs
├── core/                    # Base models (UUID, timestamps), exceptions, adapters (OCR, Maps, Notifications), synthetic label helpers
├── accounts/                # Custom User, Membership/Role, Permissions, Auth APIs & views
├── institutions/            # Institution (Hospital, Blood Bank, EMS), PostGIS location, verification workflow
├── hospitals/               # Hospital-specific views, encounter/patient reference helpers
├── blood_banks/             # Blood bank portal views & response workflows
├── inventory/               # Blood inventory items, freshness, stock adjustments
├── emergency_requests/      # Blood emergency requests, public unverified requests, report artifacts, OCR fields
├── matching/                # Versioned compatibility rules, deterministic ranking, progressive tier search
├── reservations/            # Atomic row-locked reservations, expiry & release
├── notifications/           # Role-specific templates, Alert, BankResponse, NotificationDelivery, retry tasks
├── ambulances/              # Vehicles, Trips, dispatcher & crew workflows
├── tracking/                # GPS LocationSample, stale detection, route/ETA, hospital pre-alerts
├── audit/                   # Immutable AuditEvent logging & query APIs
└── dashboard/               # Portal dashboards (Hospital, Blood Bank, EMS, Admin, Public, Notification Centre)
```

### 1.2 Service & Adapter Boundaries
- **Views / APIViews**: Handle HTTP, authentication, throttling, serialization, and call service functions. No business logic in views.
- **Services**: Encapsulate domain rules, state transitions, database transactions (`@transaction.atomic`, `select_for_update`), and audit logging.
- **Provider Adapters (`core/adapters/`)**:
  - `ocr.py`: `OCRAdapter` base class + `TesseractPyMuPDFOCRAdapter` (real Tesseract + PyMuPDF) + `SimulatedOCRAdapter` fallback. Includes timeout, error mapping, engine/version tracking.
  - `maps.py`: `MapsAdapter` base class + `OSRMRoutingAdapter` (optional OpenStreetMap OSRM) + `SimulatedRoutingAdapter` (for deterministic demo) + straight-line Haversine fallback (explicitly labelled `STRAIGHT_LINE_FALLBACK`, never `ROAD_ETA`).
  - `notifications.py`: `NotificationAdapter` base class + `SimulatedNotificationAdapter` (local DB/console delivery with configurable failure simulation for retry testing).

### 1.3 Core State Machines
1. **EmergencyRequest**:
   `DRAFT` / `PUBLIC_UNVERIFIED` → `VERIFIED` → `SEARCHING` → `PARTIALLY_FULFILLED` / `FULFILLED` → `CLOSED` (or `CANCELLED` / `EXPIRED`)
2. **InventoryItem**:
   `AVAILABLE`, `RESERVED`, `ISSUED`, `EXPIRED`, `QUARANTINED`, `STALE_UNVERIFIED`
3. **NotificationDelivery / Alert**:
   `CREATED` → `QUEUED` → `SENT` → `DELIVERED` / `FAILED` → `RESPONDED` → `CONFIRMED` → `RESERVED` → `DISPATCHED` → `RECEIVED` → `CLOSED` (or `EXPIRED` / `CANCELLED` / `WITHDRAWN` / `RELEASED`)
4. **Trip**:
   `ASSIGNED` → `ACCEPTED` → `AT_PICKUP` → `EN_ROUTE` → `AT_HOSPITAL` → `HANDOVER` (or `CANCELLED`)

### 1.4 Key Assumptions & Safety Decisions
- **PostGIS SRID**: All geographic coordinates use `SRID=4326` (WGS84).
- **Compatibility Rules**: Stored in `CompatibilityRuleSet` (versioned, `is_approved=True`, `is_active=True`). If no approved active rule set exists, matching is blocked with an explicit configuration error.
- **Freshness**: Configurable per component/system (`INVENTORY_FRESHNESS_HOURS`, default 24h). Stock whose `last_verified_at` is older than the threshold is treated as `STALE_UNVERIFIED` and excluded from confirmed matching.
- **Atomic Reservations**: `select_for_update()` locks `InventoryItem` rows inside `transaction.atomic()`, re-verifies status and `quantity_available >= requested_qty`, decrements available / increments reserved, and creates `Reservation`.
- **Synthetic Data**: Every seeded institution, inventory item, vehicle, and user carries `is_synthetic=True` and UI banners display `SIMULATED DATA — NOT REAL MEDICAL AVAILABILITY`.

---

## 2. Development Phases

1. **Phase 1**: SRS analysis, traceability matrix, architecture & plan.
2. **Phase 2**: Django project setup, PostgreSQL/PostGIS, Redis/Celery config, core models & migrations.
3. **Phase 3**: Authentication, institutions, memberships, server-side RBAC & object permissions.
4. **Phase 4**: Hospital portal, patient references, emergency request lifecycle & public unverified requests.
5. **Phase 5**: Report upload security, OCR adapter (Tesseract + PyMuPDF), confidence/conflict detection & clinician verification.
6. **Phase 6**: Blood bank portal, inventory freshness/adjustments & atomic row-locked reservations.
7. **Phase 7**: Deterministic matching engine, versioned compatibility rules & progressive tier search.
8. **Phase 8**: Notifications, idempotency, bounded retry with Celery & bank response workflow.
9. **Phase 9**: Ambulance/EMS portal, Leaflet maps, GPS tracking, stale detection, simulated GPS & hospital pre-alerts.
10. **Phase 10**: Admin portal, institution verification, operational health & immutable audit logs.
11. **Phase 11**: Frontend polish (navy/white institutional UI, accessibility, offline/stale states) & complete synthetic demo seed.
12. **Phase 12**: Automated test suite (AC-001..AC-015, T01..T12), security checks, README & demo login guide.
