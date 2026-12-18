# Farming Assist

**Smart agricultural ledger and farm management for soybean farmers, with drone-based AI disease diagnosis.**

**Live demo:** https://farming-assist.onrender.com (free hosting: the first visit after 15 idle minutes takes about 50 seconds to wake up; use *Instant Demo Login*)

![Python](https://img.shields.io/badge/Python-3.12-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688.svg)
![React](https://img.shields.io/badge/React-19-61dafb.svg)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178c6.svg)
![TensorFlow](https://img.shields.io/badge/TensorFlow-2.21-ff6f00.svg)

Farming Assist brings the everyday records and decisions of a small soybean farm into one web app: plots and crops, growth stage from Growing Degree Days, an income/expense ledger (Khata) with labour wages and a Kisan Credit Card appraisal, drone-image disease diagnosis, mandi prices and a spray-safety weather forecast. Every module shares the farm's own data, and the interface works in six Indian languages, in light and dark themes, on phones, tablets and desktops.

Capstone project, Department of Computer Science and Engineering, VIT Bhopal University.

---

## Features

| Module | What it does |
| --- | --- |
| **Farm and crop** | Plots with area, GPS location and soil type; soybean crop cycles whose growth stage comes from Growing Degree Days computed with real Open-Meteo temperatures. First-run setup form for new farmers. |
| **Drone Studio** | Upload the photos of a field flyover. Each photo is classified as **Healthy, Mosaic, Rust or Semilooper pest** by a trained EfficientNetB0 model, with a confidence score, a **Grad-CAM heatmap**, all four class probabilities and a **low-confidence warning** (below 60%). GPS is read from each photo's EXIF geotag, otherwise the plot location is used. |
| **AI advisory** | The predicted class is passed to Google Gemini (`gemini-flash-latest`) for treatment, containment and prevention advice. Gemini never sees the image, cannot change the diagnosis, and is told not to invent doses or brands. If Gemini is slow (>20 s) or unavailable, a conservative built-in advisory is used. |
| **Farm Khata** | Income and expense entries by category and crop, labour sub-ledger with automatic balances, and a printable Kisan Credit Card (KCC) loan appraisal. |
| **Mandi and weather** | APMC prices from data.gov.in (12-hour cache) and a 7-day Open-Meteo forecast turned into a daily spray decision (wash-off, drift and heat rules). |
| **Access** | bcrypt-hashed passwords, JWT access/refresh tokens, every query scoped to the signed-in user; six languages (English, Hindi, Marathi, Telugu, Punjabi, Gujarati); responsive layout with a slide-in menu on phones. |

---

## Disease diagnosis

```text
Drone Studio photos ──► store file + GPS (EXIF or plot) ──► RGB, resize to 224×224×3
        │
        ▼
EfficientNetB0 classifier ──► class + confidence + Grad-CAM heatmap
        │
        ▼
Gemini advisory (≤20 s, else built-in advice) ──► diagnosis record shown in Drone Studio
```

Photos are sent one per request, so large flyovers work on small servers and one failed photo does not stop the rest.

### Model

| | |
| --- | --- |
| Dataset | MH-SoyaHealthVision, UAV subset ([Hugging Face](https://huggingface.co/datasets/Project-AgML/MH_SoyaHealthVision_disease_classification_uav), [Mendeley Data](https://data.mendeley.com/datasets/hkbgh5s3b7/1)) — 2,842 RGB images, DJI Mini 4 Pro, 12–25 m altitude, Sangli and Satara districts, Maharashtra |
| Classes | Healthy (280), Mosaic (772), Rust (1,000), Semilooper_Pest (790) |
| Split | 80% training (2,273) / 20% held-out validation (569) |
| Model | EfficientNetB0 (ImageNet), two-stage transfer learning, balanced class weights |
| File | `backend/models/soya_final_best.keras` |

| Metric (569 held-out images) | Value |
| --- | --- |
| Multi-class accuracy | **92.09%** |
| Macro precision / recall / F1 | 0.9334 / 0.9087 / 0.9172 |
| Weighted F1 | 0.9217 |

**Limitations:** there is no independent test split (the held-out set was also used for checkpoint selection), all images come from one dataset and region, the model classifies whole images (Grad-CAM is an explanation aid, not a measured infected area), and Gemini's advice has not been reviewed by an agronomist.

---

## Tech stack

- **Frontend:** React 19, TypeScript, Vite, plain CSS design tokens, lucide-react
- **Backend:** FastAPI (async Python), Pydantic v2, SQLAlchemy 2.0, Alembic, PostgreSQL or SQLite
- **AI:** TensorFlow 2.21 / Keras 3 (EfficientNetB0), Google GenAI SDK (Gemini)
- **Data:** Open-Meteo (ERA5 archive and forecast), data.gov.in APMC prices
- **Auth:** bcrypt, JWT (python-jose)

## Repository structure

```text
Farming-Assist/
├── backend/
│   ├── app/
│   │   ├── core/        # settings, database, security, demo-account seeding
│   │   ├── models/      # SQLAlchemy models (users, plots, crops, khata, drone)
│   │   ├── routers/     # REST endpoints (auth, crops, khata, drone, market/weather)
│   │   ├── schemas/     # Pydantic request/response schemas
│   │   ├── services/    # GDD agronomy, disease diagnosis, weather, mandi
│   │   └── main.py      # FastAPI app (also serves the built frontend in production)
│   ├── models/          # trained soybean classifier (.keras)
│   ├── alembic/         # database migrations
│   ├── tests/           # pytest suite
│   └── requirements.txt
├── frontend/
│   └── src/             # pages, components, contexts, i18n, styles, typed API client
├── Dockerfile           # one image: builds the frontend, runs the backend
└── render.yaml          # Render blueprint
```

---

## Run it locally

**Requirements:** Python 3.12 (TensorFlow 2.21 has no wheels for 3.14), Node.js 18+, Git.

### 1. Backend

```bash
cd backend
python3.12 -m venv venv
source venv/bin/activate          # Windows (Git Bash): source venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env              # then add your GEMINI_API_KEY
uvicorn app.main:app --port 8000
```

Tables are created on first start, and a demo account is seeded. With no `DATABASE_URL`, SQLite is used at `backend/krishi_khata.db`. API docs: http://127.0.0.1:8000/docs

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The Vite dev server forwards `/api` and `/uploads` to the backend.

### Demo account

Click **Instant Demo Login** on the sign-in page (`admin@krishikhata.com` / `admin123`). It holds two soybean fields in Sangli and Satara with ledger and labour records, and no drone scans until you upload photos. Reset it with `python -m scripts.seed_demo --reset` from `backend/`.

For test photos, download a few UAV images from the MH-SoyaHealthVision dataset linked above.

### Configuration (`backend/.env`)

| Variable | Purpose | Default |
| --- | --- | --- |
| `GEMINI_API_KEY` | Gemini advisory; without it the built-in advisory is used | empty |
| `GEMINI_MODEL` | Gemini model name | `gemini-flash-latest` |
| `ADVISORY_TIMEOUT_S` | Seconds to wait for Gemini before using the built-in advisory | `20` |
| `DATABASE_URL` | e.g. `postgresql+asyncpg://user:pass@host:5432/db` | SQLite file in `backend/` |
| `SECRET_KEY` | JWT signing key — set a long random value in production | development value |
| `DATAGOV_API_KEY` | Live APMC prices; without it reference prices are shown | empty |
| `SOYA_MODEL_PATH` | Path to the `.keras` model | `backend/models/soya_final_best.keras` |
| `PRELOAD_MODEL` | `0` loads the model on first use instead of at startup (small hosts) | `1` |

---

## Tests

```bash
cd backend
pytest tests -q
```

22 tests cover authentication, plots, crops and GDD, the Khata ledger, labour and KCC, drone flights and ingestion, Grad-CAM output, mandi prices, weather rules and demo seeding. The drone tests replace the model and Gemini with a stub, so they check the pipeline, not model accuracy.

```bash
cd frontend
npm run build      # type-checks and builds the production bundle
```

## Deploy to Render

1. In Render choose **New → Blueprint** and point it at this repository; it reads `render.yaml`.
2. Set `GEMINI_API_KEY` (and optionally `DATAGOV_API_KEY`) and apply.

The Docker image builds the frontend and serves it from the FastAPI app, so the whole system runs as one web service. On the free plan (512 MB) keep uploads to a few photos at a time; `PRELOAD_MODEL=0` is set so the health check passes while TensorFlow loads.

---

## API reference

All paths are relative to `/api/v1`. Interactive docs are at `/docs`.

| Method | Endpoint | Description |
| --- | --- | --- |
| POST | `/auth/signup` | Register a farmer (account starts empty) |
| POST | `/auth/login` | Log in with email or phone |
| POST | `/auth/refresh` | New access token from a refresh token |
| GET | `/auth/me` | Profile with plots |
| POST / GET | `/crops/plots` | Create / list plots |
| POST / GET | `/crops` | Register / list crops |
| GET | `/crops/{crop_id}` | Crop details |
| POST | `/crops/{crop_id}/calculate-gdd` | Recompute GDD, stage and daily series |
| POST / GET | `/khata/transactions` | Add / list ledger entries |
| GET | `/khata/summary` | Income, expense, profit and category breakdown |
| POST / GET | `/khata/labor` | Add / list labour records |
| PATCH | `/khata/labor/{labor_id}` | Update days, advance or status |
| GET | `/khata/kcc-report/{crop_id}` | Kisan Credit Card appraisal |
| POST | `/drone/flights/start` | Start a flight session |
| POST | `/drone/flights/{flight_id}/end` | End a flight session |
| GET | `/drone/flights` | List flight sessions |
| GET | `/drone/flights/{flight_id}/summary` | Field summary with geo-referenced pins |
| POST | `/drone/ingest` | Diagnose one image |
| POST | `/drone/ingest-batch` | Diagnose one or more images |
| GET | `/drone/ai/status` | Model file and loaded state |
| GET | `/drone/scans/by-plot/{plot_id}` | Scan history for a plot |
| GET | `/drone/scans/{crop_id}` | Scan history for a crop |
| GET | `/market/prices` | APMC prices (filters: commodity, state, district) |
| GET | `/weather/forecast` | 7-day forecast with spray advisory |
| GET | `/health` | Service health |

---

## Dataset credit

S. Shinde and V. Attar, “An Indian UAV and leaf image dataset for integrated crop health assessment of soybean crop,” *Data in Brief*, vol. 60, art. 111517, 2025. Dataset: MH-SoyaHealthVision, Mendeley Data, V1, doi:10.17632/hkbgh5s3b7.1 (CC BY 4.0).

## Team

| Name | Register No. | Role |
| --- | --- | --- |
| Nandika Sharma | 23BCE11737 | Project lead; backend core, authentication, database |
| Aditya Mishra | 23BCE11643 | Drone monitoring and AI disease diagnosis |
| Harsh | 23BCE11212 | Agronomy (GDD), weather and spray advisory |
| Abhyuday Rastogi | 23BCE11007 | Khata ledger, labour and KCC appraisal |
| Aditya Kumar | 23BCE11367 | Mandi integration, localisation and frontend UI |

Supervisor: **Dr. Nirmala E**, Department of Computer Science and Engineering, VIT Bhopal University.
