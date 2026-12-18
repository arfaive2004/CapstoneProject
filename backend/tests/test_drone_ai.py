import io
from PIL import Image
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from app.main import app
from app.core.database import init_db

@pytest_asyncio.fixture(autouse=True)
async def setup_database():
    await init_db()

async def get_farmer_token(client: AsyncClient, email: str):
    phone_suffix = abs(hash(email)) % 90000 + 10000
    res = await client.post("/api/v1/auth/signup", json={
        "full_name": "Drone Pilot Farmer",
        "email": email,
        "phone": f"98765{phone_suffix}",
        "password": "PilotPassword123!",
        "state": "Maharashtra",
        "district": "Nagpur"
    })
    if res.status_code == 201:
        return res.json()["access_token"]
    login_res = await client.post("/api/v1/auth/login", json={
        "email_or_phone": email,
        "password": "PilotPassword123!"
    })
    return login_res.json()["access_token"]

def create_mock_leaf_image(lesion: bool = True) -> bytes:
    """Creates a sample canopy-like image: solid green background, with an
    optional yellow-brown lesion block, large enough for the vegetation
    segmentation step to have real plant material to work with."""
    img = Image.new("RGB", (200, 200), color=(34, 139, 34))  # Forest Green
    if lesion:
        for x in range(60, 140):
            for y in range(60, 140):
                img.putpixel((x, y), (180, 115, 35))  # Brownish-yellow necrotic spot
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def fake_soybean_analysis(image_path: str):
    """Test double for the production ML + advisory service."""
    async def _result():
        return {
            "crop_name": "Soybean",
            "crop_confidence": 100.0,
            "growth_stage": None,
            "growth_stage_confidence": None,
            "disease_name": "Rust",
            "confidence_score": 94.2,
            "severity": "MEDIUM",
            "affected_quadrant": "Whole captured frame (test double)",
            "organic_remedy": "Use integrated crop-health management and consult local agricultural guidance.",
            "chemical_remedy": "Use only locally registered treatment according to the current product label.",
            "preventive_plan": "Scout surrounding canopy and rescan for new symptoms.",
            "raw_inference_metadata": {
                "ml_engine": "EfficientNetB0",
                "advisory_engine": "gemini-flash-latest",
                "status": "test_double",
            },
        }
    return _result()

async def _setup_plot(client: AsyncClient, headers: dict) -> str:
    p_res = await client.post("/api/v1/crops/plots", headers=headers, json={
        "name": "Drone Surveillance Plot",
        "area_acres": 5.0,
        "latitude": 21.1458,
        "longitude": 79.0882
    })
    assert p_res.status_code == 201
    return p_res.json()["id"]

@pytest.mark.asyncio
async def test_drone_flight_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        token = await get_farmer_token(client, "drone.pilot1@agro.com")
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Start flight mission
        start_res = await client.post("/api/v1/drone/flights/start", headers=headers, json={
            "start_latitude": 21.1458,
            "start_longitude": 79.0882,
            "altitude_m": 18.0
        })
        assert start_res.status_code == 201
        flight = start_res.json()
        assert flight["status"] == "IN_PROGRESS"
        assert flight["altitude_m"] == 18.0
        flight_id = flight["id"]

        # 2. List flights
        list_res = await client.get("/api/v1/drone/flights", headers=headers)
        assert list_res.status_code == 200
        assert len(list_res.json()) >= 1

        # 3. End flight mission
        end_res = await client.post(f"/api/v1/drone/flights/{flight_id}/end", headers=headers)
        assert end_res.status_code == 200
        assert end_res.json()["status"] == "COMPLETED"
        assert end_res.json()["ended_at"] is not None

@pytest.mark.asyncio
async def test_drone_ingest_auto_detects_crop_and_diagnosis(monkeypatch):
    """/ingest no longer takes a crop_id -- the crop, growth stage, and
    disease are all auto-detected from the image against a plot_id."""
    monkeypatch.setattr("app.routers.drone.analyze_field_image", fake_soybean_analysis)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        token = await get_farmer_token(client, "drone.pilot2@agro.com")
        headers = {"Authorization": f"Bearer {token}"}
        plot_id = await _setup_plot(client, headers)

        f_res = await client.post("/api/v1/drone/flights/start", headers=headers, json={
            "start_latitude": 21.1458,
            "start_longitude": 79.0882
        })
        flight_id = f_res.json()["id"]

        image_bytes = create_mock_leaf_image(lesion=True)
        files = {"image": ("drone_capture_001.jpg", image_bytes, "image/jpeg")}
        data = {
            "plot_id": plot_id,
            "altitude_m": "14.5",
            "flight_session_id": flight_id
        }

        ingest_res = await client.post("/api/v1/drone/ingest", headers=headers, data=data, files=files)
        assert ingest_res.status_code == 201
        res_data = ingest_res.json()
        assert "scan" in res_data
        assert "diagnosis" in res_data

        scan = res_data["scan"]
        assert scan["plot_id"] == plot_id
        assert scan["detected_crop_name"] is not None
        # No EXIF on a PIL-generated test image -- must fall back to the plot's own coordinates.
        assert scan["gps_source"] == "PLOT_FALLBACK"

        diag = res_data["diagnosis"]
        assert diag["disease_name"] is not None
        assert diag["severity"] in ["LOW", "MEDIUM", "CRITICAL"]
        assert diag["confidence_score"] > 50.0
        # The soybean UAV classifier does not estimate growth stage.
        assert diag["estimated_growth_stage"] is None
        assert len(diag["organic_remedy"]) > 10
        assert len(diag["chemical_remedy"]) > 10

        # Full plot scan history (works regardless of crop match)
        scans_res = await client.get(f"/api/v1/drone/scans/by-plot/{plot_id}", headers=headers)
        assert scans_res.status_code == 200
        scans = scans_res.json()
        assert len(scans) >= 1
        assert scans[0]["diagnosis"] is not None

@pytest.mark.asyncio
async def test_drone_ingest_batch_and_flight_summary(monkeypatch):
    """A whole field flyover -- multiple images in one call -- gets rolled
    up into a field-level summary, and the same summary is retrievable
    later from the flight itself."""
    monkeypatch.setattr("app.routers.drone.analyze_field_image", fake_soybean_analysis)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        token = await get_farmer_token(client, "drone.pilot3@agro.com")
        headers = {"Authorization": f"Bearer {token}"}
        plot_id = await _setup_plot(client, headers)

        files = [
            ("images", ("shot1.jpg", create_mock_leaf_image(lesion=True), "image/jpeg")),
            ("images", ("shot2.jpg", create_mock_leaf_image(lesion=False), "image/jpeg")),
            ("images", ("shot3.jpg", create_mock_leaf_image(lesion=True), "image/jpeg")),
        ]
        data = {"plot_id": plot_id, "altitude_m": "13.0"}

        batch_res = await client.post("/api/v1/drone/ingest-batch", headers=headers, data=data, files=files)
        assert batch_res.status_code == 201
        batch_data = batch_res.json()

        assert batch_data["summary"]["total_images"] == 3
        assert batch_data["summary"]["successful"] == 3
        assert batch_data["summary"]["failed"] == 0
        assert len(batch_data["results"]) == 3
        assert all(r["status"] == "OK" for r in batch_data["results"])

        flight_id = batch_data["flight_id"]
        # A flight was auto-created (none was supplied) and should already be COMPLETED.
        flights_res = await client.get("/api/v1/drone/flights", headers=headers)
        matching = [f for f in flights_res.json() if f["id"] == flight_id]
        assert len(matching) == 1
        assert matching[0]["status"] == "COMPLETED"

        summary_res = await client.get(f"/api/v1/drone/flights/{flight_id}/summary", headers=headers)
        assert summary_res.status_code == 200
        summary = summary_res.json()
        assert summary["total_scans"] == 3
        assert len(summary["pins"]) == 3
        assert summary["most_severe"] in ["LOW", "MEDIUM", "CRITICAL"]

@pytest.mark.asyncio
async def test_drone_ingest_batch_rejects_empty_plot_of_someone_else():
    """A farmer can't batch-ingest against a plot they don't own."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        owner_token = await get_farmer_token(client, "drone.owner@agro.com")
        other_token = await get_farmer_token(client, "drone.intruder@agro.com")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}
        other_headers = {"Authorization": f"Bearer {other_token}"}

        plot_id = await _setup_plot(client, owner_headers)

        files = [("images", ("shot1.jpg", create_mock_leaf_image(), "image/jpeg"))]
        res = await client.post(
            "/api/v1/drone/ingest-batch", headers=other_headers,
            data={"plot_id": plot_id}, files=files,
        )
        assert res.status_code == 404


def test_gradcam_overlay_is_saved_next_to_image(tmp_path):
    """The explainability overlay is written beside the original capture."""
    import numpy as np
    from PIL import Image
    from app.services.vision_ai import save_gradcam_overlay, _jet

    image_path = tmp_path / "capture.jpg"
    Image.new("RGB", (1200, 675), (40, 120, 40)).save(image_path)
    heatmap = np.zeros((7, 7), dtype=np.float32)
    heatmap[3, 3] = 1.0

    name = save_gradcam_overlay(str(image_path), heatmap)

    assert name == "capture_gradcam.jpg"
    with Image.open(tmp_path / name) as overlay:
        assert overlay.size == (960, 540)
    assert _jet(np.array([0.0, 1.0])).shape == (2, 3)
