from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field

class DroneFlightStartRequest(BaseModel):
    session_code: Optional[str] = None
    start_latitude: float = Field(..., json_schema_extra={"example": 21.1458})
    start_longitude: float = Field(..., json_schema_extra={"example": 79.0882})
    altitude_m: float = Field(15.0, json_schema_extra={"example": 15.0})

class DroneFlightResponse(BaseModel):
    id: str
    user_id: str
    session_code: str
    start_latitude: float
    start_longitude: float
    altitude_m: float
    status: str
    started_at: datetime
    ended_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class DiagnosisResponse(BaseModel):
    id: str
    scan_id: str
    disease_name: str
    confidence_score: float
    severity: str
    affected_quadrant: str
    estimated_growth_stage: Optional[str] = None
    growth_stage_confidence: Optional[float] = None
    organic_remedy: str
    chemical_remedy: str
    preventive_plan: str
    raw_inference_metadata: Dict[str, Any] = Field(default_factory=dict)
    diagnosed_at: datetime

    model_config = ConfigDict(from_attributes=True)

class DroneScanResponse(BaseModel):
    id: str
    flight_id: Optional[str] = None
    plot_id: str
    crop_id: Optional[str] = None
    detected_crop_name: Optional[str] = None
    detected_crop_confidence: Optional[float] = None
    latitude: float
    longitude: float
    gps_source: str
    altitude_m: float
    image_path: str
    captured_at: datetime
    diagnosis: Optional[DiagnosisResponse] = None

    model_config = ConfigDict(from_attributes=True)

class DroneIngestResponse(BaseModel):
    message: str = "Drone frame successfully ingested and analyzed by the AI field-vision pipeline"
    scan: DroneScanResponse
    diagnosis: DiagnosisResponse

class BatchIngestItemResult(BaseModel):
    """One image's result within a batch flyover submission."""
    filename: str
    status: str  # "OK" or "FAILED"
    error: Optional[str] = None
    scan: Optional[DroneScanResponse] = None
    diagnosis: Optional[DiagnosisResponse] = None

class BatchIngestSummary(BaseModel):
    """Field-level rollup across every image successfully processed in the batch."""
    total_images: int
    successful: int
    failed: int
    dominant_crop: Optional[str] = None
    crop_distribution: Dict[str, int] = Field(default_factory=dict)
    severity_distribution: Dict[str, int] = Field(default_factory=dict)
    most_severe: Optional[str] = None
    average_confidence: Optional[float] = None

class BatchIngestResponse(BaseModel):
    message: str = "Field flyover batch processed"
    flight_id: str
    results: List[BatchIngestItemResult]
    summary: BatchIngestSummary

class FlightSummaryPin(BaseModel):
    """One scan's result, positioned for a map/pin view of the flight."""
    scan_id: str
    latitude: float
    longitude: float
    detected_crop_name: Optional[str] = None
    disease_name: Optional[str] = None
    severity: Optional[str] = None
    confidence_score: Optional[float] = None

class FlightSummaryResponse(BaseModel):
    flight_id: str
    session_code: str
    status: str
    total_scans: int
    dominant_crop: Optional[str] = None
    crop_distribution: Dict[str, int] = Field(default_factory=dict)
    severity_distribution: Dict[str, int] = Field(default_factory=dict)
    most_severe: Optional[str] = None
    average_confidence: Optional[float] = None
    pins: List[FlightSummaryPin]
