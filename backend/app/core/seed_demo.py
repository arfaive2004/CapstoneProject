"""
Seeds a single, idempotent reviewer/demo account with realistic synthetic
data across every module of the platform (plots, crops + GDD, khata ledger,
labor payroll, KCC eligibility and a drone flight). It is soybean-only and
contains no synthetic diagnoses: every scan comes from a real upload.

This is the ONLY place synthetic data is created anywhere in the app.
Real signups (see routers/auth.py) never get any pre-populated data.

Safe to call on every server startup: it checks whether the demo user
already exists and no-ops if so, so it never duplicates data or clobbers
anything a reviewer has since added to the demo account by hand.
"""
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select

from app.core.database import AsyncSessionFactory
from app.core.security import get_password_hash
from app.models.crop import Crop
from app.models.drone import DroneFlight
from app.models.khata import KhataTransaction, LaborRecord
from app.models.user import FarmPlot, User
from app.services.agronomy import calculate_cumulative_gdd

logger = logging.getLogger("seed_demo")

DEMO_EMAIL = "admin@krishikhata.com"
DEMO_PHONE = "9999999999"
DEMO_PASSWORD = "admin123"


def _days_ago(n: int) -> date:
    return date.today() - timedelta(days=n)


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
            district="Sangli",
            preferred_language="en",
            is_active=True,
        )
        db.add(demo_user)
        await db.flush()

        # --- Farm plots (soybean belt of western Maharashtra) ---
        plot_main = FarmPlot(
            user_id=demo_user.id, name="Sangli Soybean Field", area_acres=4.0,
            latitude=16.8524, longitude=74.5815, soil_type="Black (Regur)",
        )
        plot_second = FarmPlot(
            user_id=demo_user.id, name="Satara Soybean Block", area_acres=2.5,
            latitude=17.6805, longitude=74.0183, soil_type="Red Loam",
        )
        db.add_all([plot_main, plot_second])
        await db.flush()

        # --- Crops (staggered sowing dates so GDD stages differ) ---
        async def _make_crop(plot: FarmPlot, variety: str, sown_days_ago: int) -> Crop:
            sowing = _days_ago(sown_days_ago)
            gdd_val, stage, _, _ = await calculate_cumulative_gdd(
                crop_name="Soybean", sowing_date=sowing,
                latitude=plot.latitude, longitude=plot.longitude,
            )
            crop = Crop(
                plot_id=plot.id, name="Soybean", variety=variety, sowing_date=sowing,
                base_temperature_c=10.0, target_gdd=1400.0,
                current_gdd=gdd_val, current_stage=stage, status="ACTIVE",
            )
            db.add(crop)
            await db.flush()
            return crop

        crop_main = await _make_crop(plot_main, "JS-335", 70)
        crop_second = await _make_crop(plot_second, "JS-9560", 45)

        # --- Khata ledger transactions ---
        main_tx = [
            ("EXPENSE", "Seeds", "6400.00", 70, "JS-335 certified seed (4 acres)"),
            ("EXPENSE", "Fertilizer", "5200.00", 66, "DAP + potash basal dose"),
            ("EXPENSE", "Labor", "8000.00", 45, "Hand weeding crew"),
            ("EXPENSE", "Pesticide", "3100.00", 30, "Semilooper control spray"),
            ("EXPENSE", "Fuel", "2600.00", 20, "Tractor diesel for spraying pass"),
            ("INCOME", "Subsidy", "4000.00", 50, "State soybean input subsidy"),
        ]
        second_tx = [
            ("EXPENSE", "Seeds", "4100.00", 45, "JS-9560 certified seed (2.5 acres)"),
            ("EXPENSE", "Fertilizer", "2900.00", 40, "Basal NPK dose"),
            ("EXPENSE", "Irrigation", "1500.00", 15, "Protective irrigation"),
        ]
        for crop, tx_list in ((crop_main, main_tx), (crop_second, second_tx)):
            for ttype, category, amount, days_ago, desc in tx_list:
                await _add_transaction(db, demo_user.id, crop.id, ttype, category, amount, days_ago, desc)

        # --- Labor payroll sub-ledger ---
        await _add_labor(db, demo_user.id, crop_main.id, "Kailash Patil", "9876543210", "Weeding", "450.00", 10, "0.00")
        await _add_labor(db, demo_user.id, crop_main.id, "Sunita Jadhav", "9823456781", "Spraying", "500.00", 6, "1000.00")
        await _add_labor(db, demo_user.id, crop_second.id, "Gopal Shinde", "9834567812", "Weeding", "450.00", 8, "3600.00")

        await db.flush()

        # --- Drone flight history ---
        # No synthetic scans: every diagnosis shown in the app comes from the
        # trained model on a real uploaded image.
        db.add(DroneFlight(
            user_id=demo_user.id,
            session_code=f"FLIGHT-DEMO-{uuid.uuid4().hex[:6].upper()}",
            start_latitude=plot_main.latitude, start_longitude=plot_main.longitude,
            altitude_m=15.0, status="COMPLETED",
            started_at=datetime.now(timezone.utc) - timedelta(days=5),
            ended_at=datetime.now(timezone.utc) - timedelta(days=5) + timedelta(minutes=20),
        ))

        await db.commit()
        logger.info("Demo account seeded: 2 soybean plots, 2 crops, %d khata transactions, 3 labor records, 1 flight.", len(main_tx) + len(second_tx))
