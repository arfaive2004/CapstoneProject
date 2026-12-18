# 🌾 Farming Assist
### Next-Gen Agritech & Farm Ledger Operating System

[![Python](https://img.shields.io/badge/Python-3.13%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-18-61dafb.svg)](https://reactjs.org/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0%2B-3178c6.svg)](https://www.typescriptlang.org/)
[![Vite](https://img.shields.io/badge/Vite-8.0%2B-646cff.svg)](https://vitejs.dev/)
[![CSS](https://img.shields.io/badge/Style-Vanilla%20CSS%20Glassmorphism-027b7f.svg)](frontend/src/styles/glassmorphism.css)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Farming Assist** is an end-to-end intelligent agricultural operating system and double-entry farm ledger designed specifically for modern farmers, agronomists, and lending institutions. It bridges aerial drone computer vision, physiological crop growth tracking, agricultural accounting, and hyper-local meteorological intelligence into a unified glassmorphic workspace.

---

## ✨ Key System Features

### 1. 🛸 Autonomous Drone Studio & Field Vision AI
- **Whole-Field Flyover Batches**: Upload every photo from one flyover pass in a single request — no per-photo crop selection. GPS is read straight from each photo's own EXIF geotag, falling back to the plot's recorded location only when a photo has none.
- **Soybean UAV Analysis**: The Drone Studio is now explicitly backed by the trained soybean UAV classifier. Each image is classified as Healthy, Mosaic, Rust, or Semilooper Pest; the model confidence is stored with the scan. Spatial disease localization is not claimed by this classifier.
- **Soybean UAV Disease AI**: Uses the trained `soya_final_best.keras` EfficientNetB0 classifier on real UAV imagery to classify **Healthy, Mosaic, Rust, or Semilooper Pest** and return a model confidence score. The diagnosis is then passed to **Gemini `gemini-flash-latest`** for grounded treatment, medication guidance, containment, and prevention advice. The classifier is image-level; it does not claim pixel-level disease localization.
- **Agricultural Advisory**: The ML diagnosis and confidence are passed to Gemini `gemini-flash-latest`, which generates treatment, containment and prevention guidance. Chemical guidance is instructed to defer to current locally registered product labels and agricultural advice; the classifier itself contains no medication database.
- **Dynamic Radar HUD**: Rotating SVG radar scanner reflecting active flight telemetry and affected canopy sectors.

### 2. 🌡️ Growing Degree Day (GDD) Thermal Crop Stage Engine
- **Heat Unit Accumulation**: Connects directly to Open-Meteo temperature archives and forecasts from sowing date:
  $$\text{GDD} = \sum \max\left(0, \frac{T_{\max} + T_{\min}}{2} - T_{\text{base}}\right)$$
- **Phenological Stage Tracking**: Maps cumulative thermal units against crop base temperatures ($T_{\text{base}}$), automatically transitioning through Emergence, Squaring/Vegetative, Flowering, and Boll Opening/Maturity.
- **Interactive SVG Gauge**: Circular progress visualization comparing current accumulation against target thermal maturity.

### 3. 📒 Smart Double-Entry Farm Ledger (Khata) & Labor Payroll
- **Farm Bookkeeping**: Real-time revenue and expenditure tracking categorized by agricultural operations (Seeds, Fertilizers, Agrochemicals, Diesel, Harvesting, Subsidies, Mandi sales).
- **Labor Sub-Ledger**: Tracks field laborer attendance, piece-rate wages, task allocations (weeding, spraying, picking), advance payouts, and one-click wage settlement.
- **Kisan Credit Card (KCC) Bank Appraisal**: Calculates eligible crop loan limits based on NABARD scales of finance and cultivated acreage, with a print-ready underwriting appraisal document.

### 4. 📈 APMC Mandi Market Intelligence & 7-Day Spray Advisory
- **Mandi Price Discovery**: Real-time modal price benchmarks, daily price trends, arrival tonnages, and MSP comparisons across commodities and agricultural mandis.
- **Agrochemical Spray Feasibility Radar**: Hyper-local 7-day weather evaluation preventing pesticide wash-off (precipitation $> 40\%$) and drift risk (wind speed $> 15\text{ km/h}$).

### 5. 🎨 Custom Teal Oceanic Glassmorphism & Theme Engine
- **Tailored 5-Shade Palette**: Custom teal oceanic aesthetic across dark and light surfaces:
  - Light Seafoam: `#95c1c0`
  - Sage Teal: `#58a4a7`
  - Vibrant Peacock Teal: `#027b7f`
  - Deep Ocean Teal: `#015457`
  - Obsidian Spruce: `#013337`
- **Light & Dark Mode**: Seamless toggle with zero layout shift and automatic `localStorage` persistence.

### 6. 🌐 6 Indian Languages Localization Engine
- Full interface localization supporting native scripts:
  - **English**
  - **हिन्दी (Hindi)**
  - **मराठी (Marathi)**
  - **తెలుగు (Telugu)**
  - **ਪੰਜਾਬੀ (Punjabi)**
  - **ગુજરાતી (Gujarati)**

---

## 🏛️ System Architecture

```text
                                  ┌──────────────────────────────────────────────────┐
                                  │             Farming Assist Frontend              │
                                  │      (Vite + React 18 + TS + Vanilla CSS)        │
                                  └──────────────────────┬───────────────────────────┘
                                                         │ HTTP / REST (JWT Auth)
                                                         ▼
                                  ┌──────────────────────────────────────────────────┐
                                  │              FastAPI Backend Engine              │
                                  │         (Python 3.13, Async SQLAlchemy 2.0)      │
                                  └──────┬───────────────┬───────────────────┬───────┘
                                         │               │                   │
                     ┌───────────────────┴──────┐ ┌──────┴──────────┐ ┌──────┴─────────────┐
                     ▼                          ▼ ▼                  ▼ ▼                     ▼
             ┌───────────────┐          ┌──────────────┐     ┌──────────────┐       ┌──────────────┐
             │ SQLite / PG   │          │ Gemini LLM   │     │  Open-Meteo  │       │  APMC Mandi  │
             │ Async Engine  │          │ AI Pathology │     │  Weather API │       │ Market Rates │
             └───────────────┘          └──────────────┘     └──────────────┘       └──────────────┘
```

---

## 📂 Repository Structure

```text
Farming-Assist/
├── backend/
│   ├── models/             # Trained ML artifacts (soya_final_best.keras)
│   ├── app/
│   │   ├── core/           # Security, native bcrypt, JWT, and async database engine
│   │   ├── models/         # SQLAlchemy 2.0 async ORM models (User, Crop, Drone, Khata)
│   │   ├── routers/        # Modular API endpoints (auth, crops, drone, khata, market)
│   │   ├── schemas/        # Pydantic V2 validation schemas
│   │   ├── services/       # Agronomy GDD, Vision AI Doctor, Mandi, Weather engines
│   │   └── main.py         # FastAPI application entry point
│   ├── tests/              # Pytest test suite (16 comprehensive async tests)
│   ├── requirements.txt    # Python dependencies
│   └── .env.example        # Environment variables template
├── frontend/
│   ├── src/
│   │   ├── components/     # Glassmorphic UI components (Radar, Gauge, Layout)
│   │   ├── context/        # Auth, Theme (Light/Dark), and Language Contexts
│   │   ├── i18n/           # Translations for 6 Indian languages
│   │   ├── pages/          # Dashboard, DroneStudio, KhataPage, MandiWeatherPage, AuthPage
│   │   ├── services/       # Typed API client
│   │   └── styles/         # Vanilla CSS design tokens & glassmorphism system
│   ├── index.html          # HTML5 entry with Google Fonts
│   ├── package.json        # Frontend dependencies
│   └── vite.config.ts      # Vite configuration
├── README.md               # Project documentation
└── PROGRESS.md             # Development milestones & commit tracking
```

---

## 🚀 Quickstart & Installation

### Prerequisites
- **Python**: 3.11+ (Python 3.13 recommended)
- **Node.js**: 18+ (Node 22 or 24 recommended)
- **Git**

### 1. Backend Setup

```bash
# Navigate to backend directory
cd backend

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure environment variables — edit .env after copying:
#   DATABASE_URL     -> your PostgreSQL connection string (or leave the
#                        SQLite default for a zero-setup local run)
#   GEMINI_API_KEY    -> from https://ai.google.dev. Used for the post-classification
#                        agricultural treatment/containment advisory. The trained
#                        soybean classifier itself runs locally from the bundled model.
#   DATAGOV_API_KEY   -> optional, from https://data.gov.in — enables live
#                        APMC Mandi prices. Without it, a static fallback
#                        rate list is shown to all accounts.
cp .env.example .env

# Apply database migrations (run from the repo root, not backend/)
cd .. && alembic upgrade head && cd backend

# Run FastAPI development server
# (On first boot this also auto-seeds the demo account — see below)
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Interactive API documentation will be accessible at:
- **Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **ReDoc**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)

### 2. Frontend Setup

```bash
# Navigate to frontend directory
cd ../frontend

# Install dependencies
npm install

# Start Vite dev server
npm run dev -- --host 127.0.0.1 --port 5173
```

Open your browser at **`http://127.0.0.1:5173/`**.

---

## 🔑 Demo Reviewer Account

For quick evaluation without manual signup, a single seeded account demonstrates every module (plots, crops with live GDD staging, khata ledger, labor payroll, KCC loan appraisal, and drone/vision-AI scans). It's provisioned automatically the first time the backend starts (idempotent — safe on every restart) and is the **only** place synthetic data exists; real signups start completely empty.

- **Email / Phone**: `admin@krishikhata.com`
- **Password**: `admin123`
- *(Or click the **Instant Demo Login** button directly on the login screen)*

To force a clean reset before a live demo:
```bash
cd backend
python -m scripts.seed_demo --reset
```

---

## 🧪 Testing & Verification

### Run Backend Unit & Integration Tests
```bash
cd backend
source venv/bin/activate
pytest tests/ -v
```
*Executes all 21 test cases across Auth, Crops, GDD thermal calculations, Drone ingestion (single + batch flyover), Khata double-entry ledger, and Mandi price discovery.*

### Build Frontend Production Bundle
```bash
cd frontend
npm run build
```
*Validates zero TypeScript errors and compiles production distribution bundle in ~150ms.*

---

## 📡 API Endpoints Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/auth/signup` | Register new farmer account |
| `POST` | `/api/v1/auth/login` | JWT OAuth2 token acquisition |
| `POST` | `/api/v1/auth/refresh` | Refresh expired access token |
| `GET` | `/api/v1/crops` | List registered farm crops and varieties |
| `POST` | `/api/v1/crops` | Register new crop with sowing date & base temp |
| `GET` | `/api/v1/crops/{crop_id}/gdd` | Calculate cumulative GDD thermal units from Open-Meteo |
| `POST` | `/api/v1/drone/flights/start` | Initiate autonomous drone mission |
| `POST` | `/api/v1/drone/ingest` | Multipart upload of one drone frame — soybean disease classification + confidence + Gemini treatment advisory |
| `POST` | `/api/v1/drone/ingest-batch` | Multipart upload of a soybean flyover batch; each image is classified and paired with treatment/containment guidance, with a field-level summary |
| `GET` | `/api/v1/drone/flights/{flight_id}/summary` | Field-level rollup (dominant crop, severity distribution) for one flight |
| `GET` | `/api/v1/drone/scans/by-plot/{plot_id}` | Full scan history for a plot, including unmatched crop detections |
| `GET` | `/api/v1/drone/scans/{crop_id}` | Scan history matched to a specific registered crop |
| `GET` | `/api/v1/khata/summary` | Double-entry ledger income, expense, and net profit |
| `POST` | `/api/v1/khata/transactions` | Record farm expenditure or harvest revenue |
| `GET` | `/api/v1/khata/labor` | Fetch worker attendance and wage records |
| `POST` | `/api/v1/khata/labor` | Log worker hours and daily wages |
| `GET` | `/api/v1/khata/kcc-report/{crop_id}`| Generate Kisan Credit Card bank loan appraisal |
| `GET` | `/api/v1/market/prices` | Query APMC Mandi commodity rates and daily trends |
| `GET` | `/api/v1/weather/forecast` | 7-day agricultural spray feasibility advisory |
## Soybean UAV AI integration

Drone Studio now uses the bundled `backend/models/soya_final_best.keras` EfficientNetB0 artifact for image-level soybean UAV classification. The model predicts exactly four learned conditions: `Healthy`, `Mosaic`, `Rust`, and `Semilooper_Pest`. The batch endpoint returns a per-image ML diagnosis and confidence; that exact diagnosis/confidence is then passed to the agricultural Gemini advisory layer configured as `gemini-flash-latest`. The classifier does not perform pixel-level segmentation or invent treatment dosage.

For local diagnosis checks, authenticated clients can call `GET /api/v1/drone/ai/status` to confirm the model path and loaded state.
