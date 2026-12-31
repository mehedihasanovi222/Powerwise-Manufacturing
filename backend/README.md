# PowerWise Backend (Stage 4)

FastAPI, SQLAlchemy 2.x, and Alembic backend for **PowerWise — AI-Powered Energy Intelligence & Production Optimization Platform for Manufacturing SMEs**.

- **API prefix:** `/api/v1`
- **Registered routers:** 14 domain routers
- **Endpoints:** 105 REST endpoints (includes Stage 5 Phase 1 `POST /forecasts/predict-next-hour`)
- **Database schema:** 37 ORM tables managed by Alembic (`0001_initial_schema`)
- **Automated test suite:** 12 test files in `backend/tests/`

---

## 1. Local Setup (Windows PowerShell)

### Create and activate a Python virtual environment

Requires Python 3.11 or newer.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks script activation, run once for the current session:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\.venv\Scripts\Activate.ps1
```

*(On Command Prompt, use `.venv\Scripts\activate.bat`. On macOS/Linux, use `source .venv/bin/activate`.)*

### Install dependencies

Runtime only:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Runtime plus test dependencies (recommended for development):

```powershell
pip install -r requirements-dev.txt
```

---

## 2. Environment Variables

Copy `.env.example` to `.env` inside `backend/`:

```powershell
Copy-Item .env.example .env
```

Generate a strong random `JWT_SECRET_KEY` (at least 32 characters):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Paste the generated value into `backend/.env` for `JWT_SECRET_KEY`.

Key variables in `backend/.env`:

| Variable | Description | Example |
| --- | --- | --- |
| `APP_ENV` | `development`, `testing`, or `production` | `development` |
| `APP_DEBUG` | Must be `false` when `APP_ENV=production` | `true` |
| `API_V1_PREFIX` | Base prefix for all API routes and docs | `/api/v1` |
| `DATABASE_URL` | PostgreSQL or SQLite URL (leave empty to boot health endpoint only) | `sqlite:///./powerwise_dev.db` |
| `JWT_SECRET_KEY` | Random secret ≥32 chars (required for auth; validated in production) | *(generate locally)* |
| `JWT_ALGORITHM` | `HS256`, `HS384`, or `HS512` | `HS256` |
| `JWT_EXPIRE_MINUTES` | Access token lifetime (5–10080 minutes) | `60` |
| `CORS_ORIGINS` | Comma-separated allowed origins (no wildcards `*`) | `http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173` |
| `MAX_UPLOAD_SIZE_BYTES` | Maximum CSV upload size in bytes | `26214400` |
| `UPLOAD_DIR` | Local directory for uploaded CSVs and generated exports | `./storage/uploads` |

> Never commit `backend/.env` or real passwords/secrets to version control.

---

## 3. Database Configuration (Optional Local Setup)

### Option A: Lightweight SQLite (development/local checks)

In `backend/.env`:

```env
DATABASE_URL="sqlite:///./powerwise_dev.db"
```

### Option B: Local PostgreSQL via Docker Compose

`backend/docker-compose.yml` defines an optional local PostgreSQL 16 Alpine service (`powerwise-postgres`). Set a local password in your shell or `.env` before starting it:

```powershell
$env:POSTGRES_PASSWORD = "replace-with-your-local-password"
docker compose -f docker-compose.yml up -d
```

Then configure `backend/.env` with your matching password:

```env
DATABASE_URL="postgresql+psycopg://powerwise:YOUR_LOCAL_PASSWORD@localhost:5432/powerwise"
```

*(Replace `YOUR_LOCAL_PASSWORD` with the password you set above.)*

### Run Alembic migrations

Offline SQL preview (no database connection required):

```powershell
alembic upgrade head --sql
```

Apply migrations to your configured local database:

```powershell
alembic upgrade head
```

---

## 4. Start the FastAPI Server

From inside `backend/` with the virtual environment activated:

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### API & Documentation URLs

- Health check: `http://127.0.0.1:8000/api/v1/health`
- Swagger UI: `http://127.0.0.1:8000/api/v1/docs`
- ReDoc: `http://127.0.0.1:8000/api/v1/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/api/v1/openapi.json`

---

## 5. Run the Test Suite

From inside `backend/` with `requirements-dev.txt` installed:

```powershell
pytest -q
```

All tests use in-memory fake sessions / mocked dependencies and do not require a live PostgreSQL server.

---

## 6. Stage 5 Phase 1 — Energy Forecasting ML Artifact Setup

The verified v1 artifact bundle is placed in:

```text
backend/app/ml/artifacts/energy_forecast_v1/
  metadata.json
  model.joblib
  SHA256.txt
```

- **File size:** `589216` bytes
- **Expected SHA-256:** `bd51cdc20632bb52bd0d9f73595a7826a4480bcdc6a3d4ba3fb4892e2aecc60c`
- **Runtime pins:** `numpy>=2.0,<3.0` (required because `model.joblib` references `numpy._core.multiarray`), `pandas>=2.2,<3.0`, `scikit-learn==1.6.1`, `joblib==1.6.0`.

To verify real model loading, checksum checks, Colab feature parity, and inference locally:

```powershell
# PowerShell
pip install -r requirements.txt -r requirements-dev.txt
$env:RUN_ML_RUNTIME_TESTS = "1"
pytest tests/test_ml_forecast_runtime.py tests/test_ml_forecast_integration.py -q
```

```bash
# Linux / macOS
pip install -r requirements.txt -r requirements-dev.txt
RUN_ML_RUNTIME_TESTS=1 pytest tests/test_ml_forecast_runtime.py tests/test_ml_forecast_integration.py -q
```

Call `POST /api/v1/organizations/{organization_id}/forecasts/predict-next-hour` with an active `analytics:manage` JWT token and a dataset containing at least **168 continuous hourly** `energy_records` rows with non-null, non-negative `energy_kwh`.

If `model.joblib` is missing or its SHA-256 does not match `SHA256.txt` and `metadata.json`, the endpoint fails safely with HTTP `503`.
