"""
Manual CLI for the demo/reviewer account.

The account is also auto-seeded on every server startup (see
app/main.py -> app.core.seed_demo.seed_demo_account), so you normally
don't need this. Use it when you want to force a clean reset right
before a live demo/review:

    cd backend
    python -m scripts.seed_demo            # seed if missing (no-op otherwise)
    python -m scripts.seed_demo --reset     # wipe demo account and reseed fresh
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select

from app.core.database import AsyncSessionFactory
from app.core.seed_demo import DEMO_EMAIL, seed_demo_account
from app.models.crop import Crop
from app.models.drone import DiseaseDiagnosis, DroneFlight, DroneScan
from app.models.khata import KhataTransaction, LaborRecord
from app.models.user import FarmPlot, User


async def _reset_demo_account() -> None:
    async with AsyncSessionFactory() as db:
        result = await db.execute(select(User).where(User.email == DEMO_EMAIL))
        user = result.scalar_one_or_none()
        if not user:
            print("No existing demo account found — nothing to reset.")
            return

        plot_ids = [p.id for p in (
            await db.execute(select(FarmPlot.id).where(FarmPlot.user_id == user.id))
        ).all()]
        crop_ids = [c.id for c in (
            await db.execute(select(Crop.id).where(Crop.plot_id.in_(plot_ids)))
        ).all()] if plot_ids else []
        scan_ids = [s.id for s in (
            await db.execute(select(DroneScan.id).where(DroneScan.crop_id.in_(crop_ids)))
        ).all()] if crop_ids else []

        if scan_ids:
            await db.execute(delete(DiseaseDiagnosis).where(DiseaseDiagnosis.scan_id.in_(scan_ids)))
            await db.execute(delete(DroneScan).where(DroneScan.id.in_(scan_ids)))
        await db.execute(delete(DroneFlight).where(DroneFlight.user_id == user.id))
        await db.execute(delete(LaborRecord).where(LaborRecord.user_id == user.id))
        await db.execute(delete(KhataTransaction).where(KhataTransaction.user_id == user.id))
        if crop_ids:
            await db.execute(delete(Crop).where(Crop.id.in_(crop_ids)))
        if plot_ids:
            await db.execute(delete(FarmPlot).where(FarmPlot.id.in_(plot_ids)))
        await db.execute(delete(User).where(User.id == user.id))
        await db.commit()
        print(f"Wiped existing demo account ({DEMO_EMAIL}) and all its data.")


async def main() -> None:
    if "--reset" in sys.argv:
        await _reset_demo_account()
    await seed_demo_account()
    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
