# Sahayak Setu — MVP (SRS v2.0)

**Sahayak Setu** is a verified emergency medical resource coordination platform connecting hospitals, blood banks, and ambulance/EMS teams.

> **Core Principle**: Prepare Early &rarr; Verify Clinically &rarr; Notify Precisely &rarr; Expand Intelligently &rarr; Confirm Explicitly &rarr; Track to Handover.  
> **Safety Boundary**: Sahayak Setu is a coordination system. It does not diagnose, prescribe, determine transfusion compatibility, allocate organs, replace ambulance dispatch, or independently control traffic infrastructure.

---

## Quick Start (Local Development)

1. **Activate virtual environment & install dependencies**
   ```bash
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Database & Migrations** (PostgreSQL + Redis running)
   ```bash
   python manage.py migrate
   python manage.py seed_demo
   ```
3. **Run the Web Application**
   ```bash
   python manage.py runserver 0.0.0.0:8000
   ```
4. **Run Celery Worker (Background Tasks)**
   ```bash
   celery -A config worker -l info
   ```
5. **Run Automated Tests**
   ```bash
   pytest -v
   ```

## Docker Compose Deployment (PostgreSQL + PostGIS + Redis + Web + Celery)

```bash
cp .env.example .env
docker compose up --build
```

---

## Demo Login Guide (Synthetic Accounts)

> **Notice**: All seeded institutions, stock, vehicles, and users are synthetic (`SIMULATED DATA — NOT REAL MEDICAL AVAILABILITY`).

Password for all demo accounts: `SahayakDemo@2026`

| Portal | Role | Username | Institution |
|---|---|---|---|
| Hospital | Doctor / Authorised Clinician | `doc_aiims` | City General Hospital (Verified) |
| Hospital | Nurse / Intake Staff | `nurse_aiims` | City General Hospital (Verified) |
| Hospital | Hospital Coordinator | `coord_aiims` | City General Hospital (Verified) |
| Hospital | Hospital Admin | `hadmin_aiims` | City General Hospital (Verified) |
| Blood Bank | Blood Bank Operator | `bb_op_redcross` | Central Red Cross Blood Bank (Verified) |
| Blood Bank | Blood Bank Supervisor | `bb_sup_redcross` | Central Red Cross Blood Bank (Verified) |
| EMS | EMS Dispatcher | `ems_disp_1` | Metro EMS Fleet (Verified) |
| EMS | Ambulance Crew | `ems_crew_1` | Metro EMS Fleet (Verified) |
| Admin | System Admin | `sysadmin` | Platform Operations |
| Hospital | Unverified Clinic Staff | `unverified_hosp` | Pending Community Clinic (Pending) |

---

## Documentation
- [Requirements Traceability Matrix](file:///Users/ayushpal/Desktop/SETU/docs/REQUIREMENTS_TRACEABILITY.md)
- [Architecture & Implementation Plan](file:///Users/ayushpal/Desktop/SETU/docs/ARCHITECTURE_AND_PLAN.md)
- [SRS v2.0](file:///Users/ayushpal/Desktop/SETU/docs/Sahayak_Setu_Comprehensive_SRS_v2.pdf)
