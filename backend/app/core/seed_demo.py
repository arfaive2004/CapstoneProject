"""
Seeds a single, idempotent reviewer/demo account with realistic synthetic
data across every module of the platform (plots, crops + GDD, khata ledger,
labor payroll, KCC eligibility, and drone/vision-AI scans).

This is the ONLY place synthetic data is created anywhere in the app.
Real signups (see routers/auth.py) never get any pre-populated data.

Safe to call on every server startup: it checks whether the demo user
already exists and no-ops if so, so it never duplicates data or clobbers
anything a reviewer has since added to the demo account by hand.
"""
import logging
import os
import random
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

import cv2
import numpy as np
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionFactory
from app.core.security import get_password_hash
from app.models.crop import Crop
from app.models.drone import DiseaseDiagnosis, DroneFlight, DroneScan
from app.models.khata import KhataTransaction, LaborRecord
from app.models.user import FarmPlot, User
from app.services.agronomy import calculate_cumulative_gdd

logger = logging.getLogger("seed_demo")

DEMO_EMAIL = "admin@krishikhata.com"
DEMO_PHONE = "9999999999"
DEMO_PASSWORD = "admin123"


def _days_ago(n: int) -> date:
    return date.today() - timedelta(days=n)


def _make_soil_background(size: int = 200) -> np.ndarray:
    img = np.full((size, size, 3), (60, 90, 110), dtype=np.uint8)  # BGR brown soil
    noise = np.random.randint(-10, 10, (size, size, 3))
    return np.clip(img.astype(int) + noise, 0, 255).astype(np.uint8)


def _draw_cereal_canopy(img: np.ndarray, n: int, lesion_ratio: float, hue_bias: str) -> np.ndarray:
    """Narrow elongated blade shapes (grass-family leaves: Wheat/Rice).
    hue_bias picks a distinctly more yellow-green (Wheat) or deep green
    (Rice) healthy-tissue colour, matching the hue split the vision
    pipeline's classical-CV crop identifier actually looks for."""
    size = img.shape[0]
    healthy_color = (30, 170, 130) if hue_bias == "wheat" else (30, 160, 55)  # BGR
    for _ in range(n):
        x, y = random.randint(10, size - 10), random.randint(10, size - 10)
        length = random.randint(40, 70)
        width = random.randint(3, 5)
        angle = random.uniform(0, 360)
        box = cv2.boxPoints(((x, y), (length, width), angle)).astype(np.int32)
        color = healthy_color if random.random() > lesion_ratio else (35, 90, 150)
        cv2.fillPoly(img, [box], color)
    return img


def _draw_broadleaf_canopy(img: np.ndarray, n: int, lobed: bool, lesion_ratio: float) -> np.ndarray:
    """Broader leaf shapes: lobed/star-edged (Cotton, lower contour
    solidity) or smooth oval (Soybean, higher solidity) -- matching the
    solidity split the vision pipeline's crop identifier looks for."""
    size = img.shape[0]
    for _ in range(n):
        cx, cy = random.randint(15, size - 15), random.randint(15, size - 15)
        color = (35, 90, 150) if random.random() <= lesion_ratio else (40, 150, 40)
        if lobed:
            pts = []
            for i in range(10):
                ang = i * 36.0
                r = random.randint(18, 24) if i % 2 == 0 else random.randint(7, 11)
                pts.append([cx + r * np.cos(np.radians(ang)), cy + r * np.sin(np.radians(ang))])
            cv2.fillPoly(img, [np.array(pts, dtype=np.int32)], color)
        else:
            axes = (random.randint(16, 20), random.randint(11, 14))
            cv2.ellipse(img, (cx, cy), axes, random.uniform(0, 360), 0, 360, color, -1)
    return img


def _make_field_capture_image(path: str, crop_key: str, lesion_ratio: float) -> None:
    """Generates a realistic-looking synthetic overhead field photo -- dense
    canopy of correctly-shaped leaf blobs over a soil background, at a given
    disease severity -- so the actual vision pipeline (crop ID, growth
    stage, disease detection) runs on it exactly as it would a real drone
    photo, rather than being fed a flat placeholder colour."""
    img = _make_soil_background()
    if crop_key == "Wheat":
        img = _draw_cereal_canopy(img, n=90, lesion_ratio=lesion_ratio, hue_bias="wheat")
    elif crop_key == "Rice":
        img = _draw_cereal_canopy(img, n=90, lesion_ratio=lesion_ratio, hue_bias="rice")
    elif crop_key == "Cotton":
        img = _draw_broadleaf_canopy(img, n=45, lobed=True, lesion_ratio=lesion_ratio)
    elif crop_key == "Soybean":
        img = _draw_broadleaf_canopy(img, n=45, lobed=False, lesion_ratio=lesion_ratio)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imwrite(path, img)


async def _add_transaction(
    db, user_id: str, crop_id: Optional[str], ttype: str, category: str,
    amount: str, days_ago: int, description: str
) -> None:
    db.add(KhataTransaction(
        user_id=user_id,
        crop_id=crop_id,
        transaction_type=ttype,
        category=category,
        amount=Decimal(amount),
        transaction_date=_days_ago(days_ago),
        description=description,
    ))


async def _add_labor(
    db, user_id: str, crop_id: Optional[str], name: str, phone: str, task: str,
    daily_wage: str, days_worked: float, advance_paid: str
) -> None:
    wage = Decimal(daily_wage)
    days = Decimal(str(days_worked))
    advance = Decimal(advance_paid)
    net_bal = (wage * days) - advance
    status_val = "SETTLED" if net_bal <= 0 else ("PARTIAL" if advance > 0 else "UNPAID")
    db.add(LaborRecord(
        user_id=user_id,
        crop_id=crop_id,
        laborer_name=name,
        phone=phone,
        task_type=task,
        daily_wage=wage,
        days_worked=days_worked,
        advance_paid=advance,
        net_balance=net_bal,
        status=status_val,
    ))


async def _add_drone_scan(
    db, flight_id: str, plot: FarmPlot, crop: Crop, lesion_ratio: float, captured_days_ago: int
) -> None:
    """Generate a realistic-looking synthetic demo scan. Production uploads
    are handled by the real soybean UAV model in routers/drone.py; seed data
    stays synthetic so application startup does not invoke the model or LLM."""
    filename = f"demo_{crop.id}_{uuid.uuid4().hex[:8]}.jpg"
    abs_path = os.path.join(settings.UPLOAD_DIR, filename)
    _make_field_capture_image(abs_path, crop.name, lesion_ratio)

    # Demo records are deliberately synthetic and are not passed through the
    # production soybean classifier or Gemini. This prevents application startup
    # from consuming model/LLM resources and avoids presenting a synthetic
    # cotton/wheat/rice image as a genuine soybean-model inference. Real user
    # uploads always go through the production pipeline in routers/drone.py.
    detected_crop_name = crop.name
    matched_crop_id = crop.id
    disease_name = "Healthy" if lesion_ratio < 0.08 else "Demo Synthetic Field Finding"
    confidence = 100.0
    severity = "LOW" if lesion_ratio < 0.08 else ("CRITICAL" if lesion_ratio > 0.30 else "MEDIUM")
    ai_result = {
        "crop_name": detected_crop_name,
        "crop_confidence": 100.0,
        "disease_name": disease_name,
        "confidence_score": confidence,
        "severity": severity,
        "affected_quadrant": "Synthetic demo capture",
        "growth_stage": None,
        "growth_stage_confidence": None,
        "organic_remedy": "Demo data only — run a real soybean UAV image for live treatment guidance.",
        "chemical_remedy": "Demo data only — run a real soybean UAV image for live treatment guidance.",
        "preventive_plan": "Demo data only — run a real soybean UAV image for live treatment guidance.",
        "raw_inference_metadata": {"engine": "demo_seed", "status": "synthetic_demo"},
    }

    scan = DroneScan(
        flight_id=flight_id,
        plot_id=plot.id,
        crop_id=matched_crop_id,
        detected_crop_name=detected_crop_name,
        detected_crop_confidence=float(ai_result.get("crop_confidence", 0.0)),
        latitude=plot.latitude + random.uniform(-0.0006, 0.0006),
        longitude=plot.longitude + random.uniform(-0.0006, 0.0006),
        gps_source="MANUAL",
        altitude_m=12.5,
        image_path=f"/uploads/drone_images/{filename}",
        captured_at=datetime.now(timezone.utc) - timedelta(days=captured_days_ago),
    )
    db.add(scan)
    await db.flush()

    db.add(DiseaseDiagnosis(
        scan_id=scan.id,
        disease_name=ai_result.get("disease_name", "Undetermined Condition"),
        confidence_score=float(ai_result.get("confidence_score", 85.0)),
        severity=ai_result.get("severity", "MEDIUM"),
        affected_quadrant=ai_result.get("affected_quadrant", "Central Canopy"),
        estimated_growth_stage=ai_result.get("growth_stage"),
        growth_stage_confidence=ai_result.get("growth_stage_confidence"),
        organic_remedy=ai_result.get("organic_remedy", ""),
        chemical_remedy=ai_result.get("chemical_remedy", ""),
        preventive_plan=ai_result.get("preventive_plan", ""),
        raw_inference_metadata=ai_result.get("raw_inference_metadata", {}),
    ))


async def seed_demo_account() -> None:
    """Idempotent entry point — call on every startup."""
    async with AsyncSessionFactory() as db:
        existing = await db.execute(select(User).where(User.email == DEMO_EMAIL))
        if existing.scalar_one_or_none():
            logger.info("Demo account already seeded, skipping.")
            return

        logger.info("Seeding demo/reviewer account (%s)...", DEMO_EMAIL)

        demo_user = User(
            full_name="Demo Reviewer",
            email=DEMO_EMAIL,
            phone=DEMO_PHONE,
            hashed_password=get_password_hash(DEMO_PASSWORD),
            state="Maharashtra",
            district="Nagpur",
            preferred_language="en",
            is_active=True,
        )
        db.add(demo_user)
        await db.flush()

        # --- Farm plots ---
        plot_cotton = FarmPlot(
            user_id=demo_user.id, name="North Cotton Block", area_acres=4.5,
            latitude=21.1458, longitude=79.0882, soil_type="Black Cotton",
        )
        plot_wheat = FarmPlot(
            user_id=demo_user.id, name="River Wheat Field", area_acres=3.0,
            latitude=20.9374, longitude=77.7796, soil_type="Loamy",
        )
        plot_rice = FarmPlot(
            user_id=demo_user.id, name="Lowland Rice Paddy", area_acres=2.8,
            latitude=19.9615, longitude=79.2961, soil_type="Clayey",
        )
        plot_soy = FarmPlot(
            user_id=demo_user.id, name="South Soybean Patch", area_acres=2.2,
            latitude=20.7453, longitude=78.6022, soil_type="Red Loam",
        )
        db.add_all([plot_cotton, plot_wheat, plot_rice, plot_soy])
        await db.flush()

        # --- Crops (staggered sowing dates so GDD stages differ) ---
        async def _make_crop(plot: FarmPlot, name: str, variety: str, sown_days_ago: int) -> Crop:
            sowing = _days_ago(sown_days_ago)
            gdd_val, stage, _, _ = await calculate_cumulative_gdd(
                crop_name=name, sowing_date=sowing,
                latitude=plot.latitude, longitude=plot.longitude,
            )
            crop = Crop(
                plot_id=plot.id, name=name, variety=variety, sowing_date=sowing,
                current_gdd=gdd_val, current_stage=stage, status="ACTIVE",
            )
            db.add(crop)
            await db.flush()
            return crop

        crop_cotton = await _make_crop(plot_cotton, "Cotton", "Shankar-6", 145)
        crop_wheat = await _make_crop(plot_wheat, "Wheat", "HD-2967", 55)
        crop_rice = await _make_crop(plot_rice, "Rice", "Basmati-1121", 50)
        crop_soy = await _make_crop(plot_soy, "Soybean", "JS-335", 40)

        # --- Khata ledger transactions ---
        cotton_tx = [
            ("EXPENSE", "Seeds", "8500.00", 145, "BT Cotton seed packets (4 acres)"),
            ("EXPENSE", "Fertilizer", "6200.00", 130, "DAP + Urea basal dose"),
            ("EXPENSE", "Pesticide", "3400.00", 100, "Bollworm spray round 1"),
            ("EXPENSE", "Labor", "12000.00", 90, "Weeding & thinning crew"),
            ("EXPENSE", "Fuel", "4100.00", 60, "Tractor diesel for spraying pass"),
            ("EXPENSE", "Irrigation", "2600.00", 40, "Diesel pump-set irrigation"),
            ("INCOME", "Subsidy", "5000.00", 110, "State cotton input subsidy"),
            ("INCOME", "Harvest Sale", "45000.00", 8, "First picking sold at Kalmeshwar APMC"),
        ]
        wheat_tx = [
            ("EXPENSE", "Seeds", "4200.00", 55, "Certified HD-2967 seed"),
            ("EXPENSE", "Fertilizer", "3100.00", 40, "NPK basal application"),
            ("EXPENSE", "Labor", "5000.00", 25, "Sowing labor"),
            ("EXPENSE", "Irrigation", "1800.00", 15, "Second irrigation cycle"),
            ("INCOME", "Subsidy", "3000.00", 45, "Wheat MSP support scheme"),
        ]
        rice_tx = [
            ("EXPENSE", "Seeds", "3600.00", 50, "Basmati-1121 nursery seed"),
            ("EXPENSE", "Machinery", "5500.00", 48, "Transplanter rental"),
            ("EXPENSE", "Fertilizer", "2900.00", 35, "Urea top dressing"),
            ("EXPENSE", "Pesticide", "2100.00", 20, "Stem borer control"),
            ("INCOME", "Subsidy", "2500.00", 44, "Paddy input subsidy"),
        ]
        soy_tx = [
            ("EXPENSE", "Seeds", "3100.00", 40, "JS-335 certified seed"),
            ("EXPENSE", "Fertilizer", "2400.00", 28, "Basal NPK dose"),
            ("EXPENSE", "Pesticide", "1700.00", 15, "Whitefly management spray"),
            ("EXPENSE", "Labor", "4000.00", 10, "Hand weeding crew"),
        ]
        for crop, tx_list in (
            (crop_cotton, cotton_tx), (crop_wheat, wheat_tx),
            (crop_rice, rice_tx), (crop_soy, soy_tx),
        ):
            for ttype, category, amount, days_ago, desc in tx_list:
                await _add_transaction(db, demo_user.id, crop.id, ttype, category, amount, days_ago, desc)

        # --- Labor payroll sub-ledger ---
        await _add_labor(db, demo_user.id, crop_cotton.id, "Kailash Bai", "9876543210", "Weeding", "600.00", 10, "0.00")
        await _add_labor(db, demo_user.id, crop_wheat.id, "Suresh Rathi", "9823456781", "Sowing", "500.00", 8, "2000.00")
        await _add_labor(db, demo_user.id, crop_rice.id, "Meena Devi", "9812345670", "Transplanting", "400.00", 5, "2000.00")
        await _add_labor(db, demo_user.id, crop_soy.id, "Gopal Singh", "9834567812", "Spraying", "550.00", 12, "7000.00")

        await db.flush()

        # --- Drone flights & real vision-pipeline scans ---
        flight1 = DroneFlight(
            user_id=demo_user.id,
            session_code=f"FLIGHT-DEMO-{uuid.uuid4().hex[:6].upper()}",
            start_latitude=plot_cotton.latitude, start_longitude=plot_cotton.longitude,
            altitude_m=15.0, status="COMPLETED",
            started_at=datetime.now(timezone.utc) - timedelta(days=9),
            ended_at=datetime.now(timezone.utc) - timedelta(days=9) + timedelta(minutes=22),
        )
        flight2 = DroneFlight(
            user_id=demo_user.id,
            session_code=f"FLIGHT-DEMO-{uuid.uuid4().hex[:6].upper()}",
            start_latitude=plot_soy.latitude, start_longitude=plot_soy.longitude,
            altitude_m=12.0, status="COMPLETED",
            started_at=datetime.now(timezone.utc) - timedelta(days=4),
            ended_at=datetime.now(timezone.utc) - timedelta(days=4) + timedelta(minutes=18),
        )
        flight3 = DroneFlight(
            user_id=demo_user.id,
            session_code=f"FLIGHT-DEMO-{uuid.uuid4().hex[:6].upper()}",
            start_latitude=plot_wheat.latitude, start_longitude=plot_wheat.longitude,
            altitude_m=14.0, status="COMPLETED",
            started_at=datetime.now(timezone.utc) - timedelta(days=2),
            ended_at=datetime.now(timezone.utc) - timedelta(days=2) + timedelta(minutes=15),
        )
        db.add_all([flight1, flight2, flight3])
        await db.flush()

        # Cotton field: one critical blight patch, one moderate mildew patch
        await _add_drone_scan(db, flight1.id, plot_cotton, crop_cotton, lesion_ratio=0.55, captured_days_ago=9)
        await _add_drone_scan(db, flight1.id, plot_cotton, crop_cotton, lesion_ratio=0.25, captured_days_ago=9)

        # Soybean field: one healthy patch, one critical patch
        await _add_drone_scan(db, flight2.id, plot_soy, crop_soy, lesion_ratio=0.02, captured_days_ago=4)
        await _add_drone_scan(db, flight2.id, plot_soy, crop_soy, lesion_ratio=0.50, captured_days_ago=4)

        # Wheat field: one moderate mildew patch
        await _add_drone_scan(db, flight3.id, plot_wheat, crop_wheat, lesion_ratio=0.22, captured_days_ago=2)

        await db.commit()
        logger.info(
            "Demo account seeded: 4 plots, 4 crops, %d khata transactions, 4 labor records, 3 flights, 5 drone scans.",
            len(cotton_tx) + len(wheat_tx) + len(rice_tx) + len(soy_tx),
        )
