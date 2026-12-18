import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from app.main import app
from app.core.database import Base, async_engine
from app.core.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, seed_demo_account
from app.core.database import AsyncSessionFactory
from app.models.user import FarmPlot, User
from app.models.crop import Crop
from app.models.khata import KhataTransaction, LaborRecord
from app.models.drone import DroneScan, DiseaseDiagnosis


@pytest_asyncio.fixture(autouse=True)
async def setup_database():
    """Ensure a clean, isolated database for each test."""
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)


@pytest.mark.asyncio
async def test_demo_account_seeds_every_module():
    await seed_demo_account()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login_res = await client.post("/api/v1/auth/login", json={
            "email_or_phone": DEMO_EMAIL,
            "password": DEMO_PASSWORD,
        })
        assert login_res.status_code == 200
        token = login_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        plots_res = await client.get("/api/v1/crops/plots", headers=headers)
        assert len(plots_res.json()) == 4

        crops = (await client.get("/api/v1/crops", headers=headers)).json()
        assert len(crops) == 4
        assert all(c["current_gdd"] > 0 for c in crops)

        summary = (await client.get("/api/v1/khata/summary", headers=headers)).json()
        assert summary["transaction_count"] > 0
        assert float(summary["total_expense"]) > 0

        labor = (await client.get("/api/v1/khata/labor", headers=headers)).json()
        assert len(labor) == 4

        cotton_crop_id = next(c["id"] for c in crops if c["name"] == "Cotton")
        scans = (await client.get(f"/api/v1/drone/scans/{cotton_crop_id}", headers=headers)).json()
        assert len(scans) == 2
        assert all(s["diagnosis"] is not None for s in scans)

        kcc = await client.get(f"/api/v1/khata/kcc-report/{cotton_crop_id}", headers=headers)
        assert kcc.status_code == 200
        assert float(kcc.json()["eligible_kcc_credit_limit"]) > 0


@pytest.mark.asyncio
async def test_demo_seeding_is_idempotent():
    await seed_demo_account()
    await seed_demo_account()  # second call must be a no-op, not a duplicate

    async with AsyncSessionFactory() as db:
        users = (await db.execute(select(User).where(User.email == DEMO_EMAIL))).scalars().all()
        assert len(users) == 1

        plots = (await db.execute(select(FarmPlot).where(FarmPlot.user_id == users[0].id))).scalars().all()
        assert len(plots) == 4


@pytest.mark.asyncio
async def test_regular_signup_never_touches_demo_account():
    """A real farmer signing up must never see or inherit demo data,
    and seeding the demo account must never contaminate real accounts."""
    await seed_demo_account()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/auth/signup", json={
            "full_name": "Priya Sharma",
            "email": "priya.sharma@example.com",
            "phone": "9123456789",
            "password": "RealFarmerPass123!",
        })
        assert res.status_code == 201
        token = res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        assert (await client.get("/api/v1/crops/plots", headers=headers)).json() == []
        assert (await client.get("/api/v1/crops", headers=headers)).json() == []
        summary = (await client.get("/api/v1/khata/summary", headers=headers)).json()
        assert summary["transaction_count"] == 0
