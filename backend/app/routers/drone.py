import os
import random
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from PIL import Image, ExifTags
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.crop import Crop
from app.models.drone import DiseaseDiagnosis, DroneFlight, DroneScan
from app.models.user import FarmPlot, User
from app.schemas.drone import (
    BatchIngestItemResult,
    BatchIngestResponse,
    BatchIngestSummary,
    DiagnosisResponse,
    DroneFlightResponse,
    DroneFlightStartRequest,
    DroneIngestResponse,
    DroneScanResponse,
    FlightSummaryPin,
    FlightSummaryResponse,
)
from app.services.vision_ai import ModelInferenceError, analyze_field_image, soybean_model_status

router = APIRouter(prefix="/drone", tags=["Drone Ingestion & Vision AI"])

# --- Flight Session Management ---

@router.post("/flights/start", response_model=DroneFlightResponse, status_code=status.HTTP_201_CREATED)
async def start_flight_session(
    payload: DroneFlightStartRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Initiate an aerial drone scanning flight session."""
    session_code = payload.session_code or f"FLIGHT-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"

    flight = DroneFlight(
        user_id=current_user.id,
        session_code=session_code,
        start_latitude=payload.start_latitude,
        start_longitude=payload.start_longitude,
        altitude_m=payload.altitude_m,
        status="IN_PROGRESS"
    )
    db.add(flight)
    await db.commit()
    await db.refresh(flight)
    return flight

@router.post("/flights/{flight_id}/end", response_model=DroneFlightResponse)
async def end_flight_session(
    flight_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Mark an aerial drone mission as completed."""
    stmt = select(DroneFlight).where(DroneFlight.id == flight_id, DroneFlight.user_id == current_user.id)
    result = await db.execute(stmt)
    flight = result.scalar_one_or_none()
    if not flight:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flight session not found")

    flight.status = "COMPLETED"
    flight.ended_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(flight)
    return flight

@router.get("/flights", response_model=List[DroneFlightResponse])
async def list_flight_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List recent drone flight missions."""
    stmt = select(DroneFlight).where(DroneFlight.user_id == current_user.id).order_by(desc(DroneFlight.started_at))
    result = await db.execute(stmt)
    return result.scalars().all()


# --- GPS extraction helpers ---

def _convert_exif_gps_to_degrees(value) -> float:
    d, m, s = value[0], value[1], value[2]
    return float(d) + float(m) / 60.0 + float(s) / 3600.0


def _extract_exif_gps(image_path: str) -> Optional[Tuple[float, float]]:
    """Reads GPS coordinates embedded in a photo's EXIF metadata, the way a
    real drone or phone geotags its captures. Returns None if the photo has
    no GPS tag at all (e.g. a synthetic/demo image), so the caller can fall
    back to the plot's known location."""
    try:
        with Image.open(image_path) as img:
            exif = img.getexif()
            if not exif:
                return None
            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            if not gps_ifd:
                return None
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}

            if "GPSLatitude" not in gps or "GPSLongitude" not in gps:
                return None

            lat = _convert_exif_gps_to_degrees(gps["GPSLatitude"])
            if gps.get("GPSLatitudeRef", "N") != "N":
                lat = -lat
            lon = _convert_exif_gps_to_degrees(gps["GPSLongitude"])
            if gps.get("GPSLongitudeRef", "E") != "E":
                lon = -lon
            return (lat, lon)
    except Exception:
        return None


def _resolve_capture_location(image_path: str, plot: FarmPlot) -> Tuple[float, float, str]:
    """EXIF GPS if the photo has it; otherwise the plot's own coordinates
    with a small deterministic-ish jitter so multiple fallback captures in
    one batch don't all land on the exact same point."""
    exif_gps = _extract_exif_gps(image_path)
    if exif_gps:
        return exif_gps[0], exif_gps[1], "EXIF"

    jitter_lat = random.uniform(-0.0008, 0.0008)
    jitter_lon = random.uniform(-0.0008, 0.0008)
    return plot.latitude + jitter_lat, plot.longitude + jitter_lon, "PLOT_FALLBACK"


async def _match_crop_on_plot(db: AsyncSession, plot_id: str, detected_crop_name: str) -> Optional[Crop]:
    """Links a scan to one of the farmer's own registered crops on this
    plot if the detected crop name matches, using the same loose
    bidirectional substring match the rest of the app uses for crop names
    (see services/agronomy.get_crop_spec). Returns None (not an error) if
    there's no registered crop yet or nothing matches -- the scan still
    carries detected_crop_name either way."""
    if not detected_crop_name or detected_crop_name in ("Unidentified Crop", "Undetermined"):
        return None
    stmt = select(Crop).where(Crop.plot_id == plot_id, Crop.status == "ACTIVE")
    result = await db.execute(stmt)
    for crop in result.scalars().all():
        if crop.name.lower() in detected_crop_name.lower() or detected_crop_name.lower() in crop.name.lower():
            return crop
    return None


async def _get_owned_plot(db: AsyncSession, plot_id: str, user_id: str) -> FarmPlot:
    stmt = select(FarmPlot).where(FarmPlot.id == plot_id, FarmPlot.user_id == user_id)
    result = await db.execute(stmt)
    plot = result.scalar_one_or_none()
    if not plot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Specified plot not found")
    return plot


async def _process_one_capture(
    db: AsyncSession, plot: FarmPlot, flight_session_id: Optional[str],
    altitude_m: float, filename: str, file_bytes: bytes,
) -> Tuple[DroneScan, DiseaseDiagnosis]:
    """Shared pipeline for a single captured image: save the file, resolve
    its GPS position, run the vision pipeline, and persist the scan +
    diagnosis rows. Used by both /ingest and /ingest-batch."""
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    file_ext = os.path.splitext(filename or "capture.jpg")[1] or ".jpg"
    unique_filename = f"drone_{plot.id}_{uuid.uuid4().hex[:8]}{file_ext}"
    saved_path = os.path.join(settings.UPLOAD_DIR, unique_filename)
    with open(saved_path, "wb") as f:
        f.write(file_bytes)
    relative_image_url = f"/uploads/drone_images/{unique_filename}"

    latitude, longitude, gps_source = _resolve_capture_location(saved_path, plot)

    ai_result = await analyze_field_image(saved_path)
    detected_crop_name = ai_result.get("crop_name", "Unidentified Crop")
    matched_crop = await _match_crop_on_plot(db, plot.id, detected_crop_name)

    scan = DroneScan(
        flight_id=flight_session_id,
        plot_id=plot.id,
        crop_id=matched_crop.id if matched_crop else None,
        detected_crop_name=detected_crop_name,
        detected_crop_confidence=float(ai_result.get("crop_confidence", 0.0)),
        latitude=latitude,
        longitude=longitude,
        gps_source=gps_source,
        altitude_m=altitude_m,
        image_path=relative_image_url,
        captured_at=datetime.now(timezone.utc),
    )
    db.add(scan)
    await db.flush()

    diagnosis = DiseaseDiagnosis(
        scan_id=scan.id,
        disease_name=ai_result.get("disease_name", "Undetermined Condition"),
        confidence_score=float(ai_result.get("confidence_score", 0.0)),
        severity=ai_result.get("severity", "LOW"),
        affected_quadrant=ai_result.get("affected_quadrant", "Central Canopy"),
        estimated_growth_stage=ai_result.get("growth_stage"),
        growth_stage_confidence=ai_result.get("growth_stage_confidence"),
        organic_remedy=ai_result.get("organic_remedy", "Apply 5ml neem oil solution per liter."),
        chemical_remedy=ai_result.get("chemical_remedy", "Consult local Krishi Vigyan Kendra for recommended fungicide."),
        preventive_plan=ai_result.get("preventive_plan", "Monitor crop leaf margins closely over the next 7 days."),
        raw_inference_metadata=ai_result.get("raw_inference_metadata", {}),
    )
    db.add(diagnosis)
    await db.flush()
    return scan, diagnosis


def _summarize(diagnoses: List[DiseaseDiagnosis], detected_names: List[str]) -> Dict[str, Any]:
    crop_counts: Dict[str, int] = {}
    for name in detected_names:
        crop_counts[name] = crop_counts.get(name, 0) + 1

    severity_counts: Dict[str, int] = {}
    for d in diagnoses:
        severity_counts[d.severity] = severity_counts.get(d.severity, 0) + 1

    severity_rank = {"CRITICAL": 3, "MEDIUM": 2, "LOW": 1}
    most_severe = max(diagnoses, key=lambda d: severity_rank.get(d.severity, 0)).severity if diagnoses else None
    dominant_crop = max(crop_counts, key=crop_counts.get) if crop_counts else None
    avg_confidence = round(sum(d.confidence_score for d in diagnoses) / len(diagnoses), 1) if diagnoses else None

    return {
        "dominant_crop": dominant_crop,
        "crop_distribution": crop_counts,
        "severity_distribution": severity_counts,
        "most_severe": most_severe,
        "average_confidence": avg_confidence,
    }


# --- Drone Image Ingestion & AI Vision Pipeline ---

@router.get("/ai/status")
async def soybean_ai_status(current_user: User = Depends(get_current_user)):
    """Return model-path and loaded-state diagnostics for Drone Studio.

    This endpoint never calls Gemini and never performs an image inference.
    It exists so a local deployment can distinguish a model/runtime problem
    from a frontend display problem.
    """
    del current_user
    return soybean_model_status()

@router.post("/ingest", response_model=DroneIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_drone_frame(
    plot_id: str = Form(...),
    altitude_m: float = Form(12.5),
    flight_session_id: Optional[str] = Form(None),
    image: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Ingest one aerial/macro drone capture over a plot. The crop, its growth
    stage, and any disease/pest symptoms are all identified from the image
    itself -- no crop selection is required from the farmer. GPS position is
    read from the photo's own EXIF metadata when present, falling back to
    the plot's recorded coordinates otherwise.
    """
    plot = await _get_owned_plot(db, plot_id, current_user.id)

    if flight_session_id:
        f_stmt = select(DroneFlight).where(DroneFlight.id == flight_session_id, DroneFlight.user_id == current_user.id)
        f_res = await db.execute(f_stmt)
        if not f_res.scalar_one_or_none():
            flight_session_id = None

    file_bytes = await image.read()
    try:
        scan, diagnosis = await _process_one_capture(
            db, plot, flight_session_id, altitude_m, image.filename or "capture.jpg", file_bytes
        )
    except ModelInferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    await db.commit()
    await db.refresh(scan)
    await db.refresh(diagnosis)

    return DroneIngestResponse(
        scan=DroneScanResponse.model_validate(scan),
        diagnosis=DiagnosisResponse.model_validate(diagnosis)
    )


@router.post("/ingest-batch", response_model=BatchIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_drone_batch(
    plot_id: str = Form(...),
    altitude_m: float = Form(12.5),
    flight_session_id: Optional[str] = Form(None),
    images: List[UploadFile] = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Ingest an entire field flyover in one call. Each uploaded image is saved,
    classified by the trained soybean UAV model, and paired with the Gemini
    agricultural advisory. Results are returned per image and rolled up into
    a field-level summary. If no flight_session_id is supplied, a new flight
    is created automatically and marked COMPLETED after processing.
    """
    plot = await _get_owned_plot(db, plot_id, current_user.id)

    if not images:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one image is required")

    auto_created_flight = False
    if flight_session_id:
        f_stmt = select(DroneFlight).where(DroneFlight.id == flight_session_id, DroneFlight.user_id == current_user.id)
        f_res = await db.execute(f_stmt)
        flight = f_res.scalar_one_or_none()
        if not flight:
            flight_session_id = None

    if not flight_session_id:
        flight = DroneFlight(
            user_id=current_user.id,
            session_code=f"FLIGHT-BATCH-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
            start_latitude=plot.latitude,
            start_longitude=plot.longitude,
            altitude_m=altitude_m,
            status="IN_PROGRESS",
        )
        db.add(flight)
        await db.flush()
        flight_session_id = flight.id
        auto_created_flight = True

    results: List[BatchIngestItemResult] = []
    successful_diagnoses: List[DiseaseDiagnosis] = []
    successful_crop_names: List[str] = []

    for upload in images:
        try:
            file_bytes = await upload.read()
            scan, diagnosis = await _process_one_capture(
                db, plot, flight_session_id, altitude_m, upload.filename or "capture.jpg", file_bytes
            )
            await db.flush()
            await db.refresh(scan)
            await db.refresh(diagnosis)
            results.append(BatchIngestItemResult(
                filename=upload.filename or "capture.jpg",
                status="OK",
                scan=DroneScanResponse.model_validate(scan),
                diagnosis=DiagnosisResponse.model_validate(diagnosis),
            ))
            successful_diagnoses.append(diagnosis)
            successful_crop_names.append(scan.detected_crop_name or "Unidentified Crop")
        except ModelInferenceError as exc:
            # Surface ML loading/inference failures to the caller instead of
            # silently returning a failed item and leaving the UI showing an
            # older diagnosis from the plot history.
            results.append(BatchIngestItemResult(
                filename=upload.filename or "capture.jpg",
                status="FAILED",
                error=str(exc),
            ))
        except Exception as exc:
            results.append(BatchIngestItemResult(
                filename=upload.filename or "capture.jpg",
                status="FAILED",
                error=str(exc),
            ))

    if auto_created_flight:
        flight.status = "COMPLETED"
        flight.ended_at = datetime.now(timezone.utc)

    await db.commit()

    summary_data = _summarize(successful_diagnoses, successful_crop_names)
    summary = BatchIngestSummary(
        total_images=len(images),
        successful=len(successful_diagnoses),
        failed=len(images) - len(successful_diagnoses),
        **summary_data,
    )

    return BatchIngestResponse(flight_id=flight_session_id, results=results, summary=summary)


@router.get("/flights/{flight_id}/summary", response_model=FlightSummaryResponse)
async def get_flight_summary(
    flight_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Field-level rollup of every scan captured during one flight session."""
    f_stmt = select(DroneFlight).where(DroneFlight.id == flight_id, DroneFlight.user_id == current_user.id)
    f_res = await db.execute(f_stmt)
    flight = f_res.scalar_one_or_none()
    if not flight:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flight session not found")

    scan_stmt = select(DroneScan).where(DroneScan.flight_id == flight_id).order_by(DroneScan.captured_at)
    scan_result = await db.execute(scan_stmt)
    scans = scan_result.scalars().all()

    diagnoses = [s.diagnosis for s in scans if s.diagnosis is not None]
    crop_names = [s.detected_crop_name or "Unidentified Crop" for s in scans]
    summary_data = _summarize(diagnoses, crop_names)

    pins = [
        FlightSummaryPin(
            scan_id=s.id,
            latitude=s.latitude,
            longitude=s.longitude,
            detected_crop_name=s.detected_crop_name,
            disease_name=s.diagnosis.disease_name if s.diagnosis else None,
            severity=s.diagnosis.severity if s.diagnosis else None,
            confidence_score=s.diagnosis.confidence_score if s.diagnosis else None,
        )
        for s in scans
    ]

    return FlightSummaryResponse(
        flight_id=flight.id,
        session_code=flight.session_code,
        status=flight.status,
        total_scans=len(scans),
        pins=pins,
        **summary_data,
    )


@router.get("/scans/by-plot/{plot_id}", response_model=List[DroneScanResponse])
async def list_plot_scans(
    plot_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Full timeline of every drone scan captured over a plot, regardless of
    whether the detected crop matched one of the farmer's registered crops."""
    await _get_owned_plot(db, plot_id, current_user.id)
    stmt = select(DroneScan).where(DroneScan.plot_id == plot_id).order_by(desc(DroneScan.captured_at))
    scan_result = await db.execute(stmt)
    return scan_result.scalars().all()


@router.get("/scans/{crop_id}", response_model=List[DroneScanResponse])
async def list_crop_scans(
    crop_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Timeline of drone scans that were auto-matched to a specific
    registered crop. Scans whose detected crop didn't match any registered
    crop won't appear here -- use /scans/by-plot/{plot_id} for the full
    unfiltered history of a plot."""
    crop_stmt = (
        select(Crop)
        .join(FarmPlot, Crop.plot_id == FarmPlot.id)
        .where(Crop.id == crop_id, FarmPlot.user_id == current_user.id)
    )
    result = await db.execute(crop_stmt)
    crop = result.scalar_one_or_none()
    if not crop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crop not found")

    stmt = select(DroneScan).where(DroneScan.crop_id == crop_id).order_by(desc(DroneScan.captured_at))
    scan_result = await db.execute(stmt)
    return scan_result.scalars().all()
