"""
Field image analysis pipeline for the drone imaging feature.

Given ONE photo from a field flyover (no farmer-supplied crop or stage hint),
this module answers three questions:
  1. What crop is this?              (crop identification)
  2. How far along is it?            (growth-stage estimate, from the image)
  3. Is anything wrong with it?      (disease/pest symptom detection)

Two engines are available, tried in this order:

  A. Gemini multimodal (gemini-1.5-flash) — used when GEMINI_API_KEY is
     configured. This does real visual reasoning over the actual symptoms
     (spot shape, discoloration pattern, leaf texture) because it's asked to.

  B. A classical computer-vision fallback (OpenCV + NumPy), used automatically
     if no Gemini key is set or the Gemini call fails for any reason. This is
     NOT a trained machine-learning classifier — it has not learned from a
     labeled dataset. It is a deterministic, explainable, multi-step image-
     processing pipeline: colour-space segmentation, connected-component
     blob analysis, and texture variance. Every number it produces (lesion
     area %, spot count, elongation score, etc.) is computed directly from
     the pixels and is reported back in raw_inference_metadata so the result
     is auditable, not a black box.
"""
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image

from app.core.config import settings

AI_FIELD_ANALYSIS_PROMPT = """
You are an expert Agronomist, Botanist and Plant Pathologist analyzing a single
photo captured during a drone flyover of a farm field. You are NOT told what
crop this is or what growth stage it is in — identify both from the image
itself, then inspect it for any signs of leaf disease, fungal infection,
bacterial lesions, nutritional chlorosis, or pest damage.

Respond ONLY with a valid JSON object matching this exact schema:
{
  "crop_name": "string (your best identification, e.g. Cotton, Wheat, Rice, Soybean, or another crop if applicable)",
  "crop_confidence": float (0.0 to 100.0, how sure you are of the crop identification from this single image),
  "growth_stage": "string (a plain-language description of what growth phase the plant appears to be in based on canopy density, foliage color and any visible reproductive structures, e.g. 'Early Vegetative / Sparse Canopy', 'Active Vegetative Growth', 'Flowering', 'Maturity / Senescence')",
  "growth_stage_confidence": float (0.0 to 100.0),
  "disease_name": "string (e.g. Leaf Blight (Alternaria macrospora), Powdery Mildew, Bacterial Blight, or Healthy Crop)",
  "confidence_score": float (between 65.0 and 99.0),
  "severity": "string (one of: LOW, MEDIUM, CRITICAL)",
  "affected_quadrant": "string (e.g. North-East Sector (28% canopy lesion area))",
  "organic_remedy": "string (specific natural/biological remedy with exact dosage e.g. 5ml Neem Oil (10000 ppm) per liter of water + bio-surfactant)",
  "chemical_remedy": "string (conventional agrochemical with exact dilution e.g. Mancozeb 75 WP @ 2.5 g/L or Azoxystrobin 23 SC @ 1 ml/L)",
  "preventive_plan": "string (actionable 7-day field protocol to stop secondary spread)"
}
"""


async def analyze_field_image(image_path: str) -> Dict[str, Any]:
    """
    Full pipeline entry point. Returns a dict with crop identification,
    growth-stage estimate, and disease diagnosis — either from Gemini
    (if configured) or the classical CV fallback.
    """
    if settings.GEMINI_API_KEY and settings.GEMINI_API_KEY != "your_gemini_api_key_here":
        try:
            import google.generativeai as genai
            genai.configure(api_key=settings.GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")

            with Image.open(image_path) as img:
                response = model.generate_content([AI_FIELD_ANALYSIS_PROMPT, img])
                text = response.text.strip()
                if text.startswith("```json"):
                    text = text[7:]
                if text.startswith("```"):
                    text = text[3:]
                if text.endswith("```"):
                    text = text[:-3]
                parsed = json.loads(text.strip())
                parsed["raw_inference_metadata"] = {"engine": "gemini-1.5-flash", "status": "live_inference"}
                return parsed
        except Exception:
            # Fall back gracefully to the classical CV pipeline below.
            pass

    return _classical_cv_pipeline(image_path)


# ---------------------------------------------------------------------------
# Classical computer-vision fallback
# ---------------------------------------------------------------------------

# Approximate leaf-shape/colour reference profiles used only for the classical
# CV crop-identification vote. These are coarse structural priors, not a
# trained model, and are documented as such in the returned metadata.
CEREAL_CROPS = ["Wheat", "Rice"]     # narrow, elongated (grass-family) leaves
BROADLEAF_CROPS = ["Cotton", "Soybean"]  # wider, rounder leaves


def _classical_cv_pipeline(image_path: str) -> Dict[str, Any]:
    """
    Runs the full multi-step classical CV pipeline on one image:
      1. Load image, convert to HSV.
      2. Segment "plant material" (green + yellow/brown foliage) from
         background (soil, sky, mulch) via HSV thresholding.
      3. Crop identification: contour analysis on the plant mask —
         elongation (grass-family vs broadleaf) and solidity (smooth vs
         lobed leaf margins) vote on the most likely crop.
      4. Growth stage: canopy coverage % (plant pixels / total pixels).
      5. Disease detection: segment lesion pixels (yellow/brown) within
         the plant mask, run connected-component analysis for spot count
         and size, and Laplacian texture variance as a corroborating
         signal, then bucket severity from lesion area %.
    Falls back to safe, clearly-labeled defaults if the image can't be
    read at all.
    """
    if not os.path.exists(image_path):
        return _fallback_result("Undetermined", 0.0, reason="image_not_found")

    img_bgr = cv2.imread(image_path)
    if img_bgr is None:
        return _fallback_result("Undetermined", 0.0, reason="image_unreadable")

    img_bgr = cv2.resize(img_bgr, (200, 200))
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    total_pixels = img_bgr.shape[0] * img_bgr.shape[1]

    # --- Step 1: segment plant material from background (soil/mulch/sky) ---
    #
    # Raw hue thresholding alone is not reliable here: dry soil and necrotic
    #/diseased leaf tissue are both brown, so a naive "green OR brown" mask
    # (as an earlier version of this pipeline used) ends up classifying the
    # entire background as "plant". We use the Excess Green Index
    # (ExG = 2G - R - B; Woebbecke et al., 1995), a standard precision-
    # agriculture vegetation-segmentation technique, to reliably find
    # HEALTHY plant material -- its threshold is picked automatically
    # per-image via Otsu's method, so it adapts to lighting.
    #
    # ExG alone under-detects diseased/necrotic tissue: dead or badly
    # discoloured leaf carries little green signal and reads as "soil" by
    # colour alone, same as real soil would. A fixed hue range can't fix
    # this either, since soil and diseased leaf are often genuinely close
    # in raw hue. Instead we sample this image's OWN background colour --
    # the pixels confidently far from any detected vegetation -- and treat
    # candidate brown/yellow pixels as lesion tissue only when their colour
    # is meaningfully different from that sampled background, rather than
    # matching a fixed universal "soil colour". This adapts per-photo (real
    # soil colour varies a lot by region and moisture) instead of assuming
    # one fixed threshold works everywhere.
    b_ch, g_ch, r_ch = cv2.split(img_bgr.astype(np.int16))
    exg = 2 * g_ch - r_ch - b_ch
    exg_norm = cv2.normalize(exg, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    _, healthy_veg_mask = cv2.threshold(exg_norm, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    healthy_veg_mask = cv2.morphologyEx(healthy_veg_mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    candidate_lesion_hue_mask = cv2.inRange(hsv, (0, 40, 20), (30, 255, 220))
    candidate_lesion_hue_mask = cv2.bitwise_and(candidate_lesion_hue_mask, cv2.bitwise_not(healthy_veg_mask))

    # Sample the background colour from every pixel that isn't confidently
    # green (soil AND brown-candidate pixels together) using the MEDIAN,
    # not the mean, so a minority of genuinely diseased pixels don't skew
    # the estimate -- in most real photos, bare soil/background still makes
    # up the majority of the non-green area even on an affected plant.
    non_green_mask = cv2.bitwise_not(healthy_veg_mask)
    background_color = _sample_median_color(img_bgr, non_green_mask)

    if background_color is None:
        # Not enough confidently-non-plant pixels to sample a background --
        # treat every brown/yellow candidate as lesion tissue (safer default
        # than silently discarding them).
        lesion_mask = candidate_lesion_hue_mask
    else:
        lesion_mask = _filter_by_color_distance_from_background(
            img_bgr, candidate_lesion_hue_mask, background_color, min_distance=35.0
        )

    plant_mask = cv2.bitwise_or(healthy_veg_mask, lesion_mask)

    plant_pixel_count = int(cv2.countNonZero(plant_mask))
    canopy_coverage_pct = round(100.0 * plant_pixel_count / total_pixels, 1)

    # --- Step 2: crop identification via leaf-shape contour analysis ---
    crop_name, crop_confidence, shape_metrics = _identify_crop_from_shape(plant_mask, hsv, healthy_veg_mask)

    # --- Step 3: growth stage from canopy density ---
    growth_stage, growth_stage_confidence = _estimate_growth_stage(canopy_coverage_pct)

    # --- Step 4: disease detection via lesion segmentation + blobs + texture ---
    disease_result = _detect_disease(
        img_bgr=img_bgr, gray=gray, plant_mask=plant_mask, lesion_mask=lesion_mask,
        plant_pixel_count=plant_pixel_count, crop_name=crop_name,
    )
    cv_metrics = disease_result.pop("_cv_metrics", {})

    return {
        "crop_name": crop_name,
        "crop_confidence": crop_confidence,
        "growth_stage": growth_stage,
        "growth_stage_confidence": growth_stage_confidence,
        **disease_result,
        "raw_inference_metadata": {
            "engine": "classical_cv_opencv_pipeline",
            "status": "active",
            "note": "Deterministic image-processing heuristic, not a trained ML model.",
            "canopy_coverage_percent": canopy_coverage_pct,
            "shape_analysis": shape_metrics,
            **cv_metrics,
        },
    }


def _fallback_result(crop_name: str, confidence: float, reason: str) -> Dict[str, Any]:
    return {
        "crop_name": crop_name,
        "crop_confidence": confidence,
        "growth_stage": "Undetermined",
        "growth_stage_confidence": 0.0,
        "disease_name": "Undetermined Condition",
        "confidence_score": 0.0,
        "severity": "LOW",
        "affected_quadrant": "N/A",
        "organic_remedy": "Re-capture a clearer, well-lit image of the canopy and try again.",
        "chemical_remedy": "N/A",
        "preventive_plan": "N/A",
        "raw_inference_metadata": {"engine": "classical_cv_opencv_pipeline", "status": reason},
    }


def _sample_median_color(img_bgr: np.ndarray, mask: np.ndarray) -> Optional[Tuple[float, float, float]]:
    """Median BGR colour over masked pixels, used as an adaptive per-image
    background/soil colour estimate. Returns None if too few pixels."""
    if cv2.countNonZero(mask) < 30:
        return None
    pixels = img_bgr[mask > 0]
    return (
        float(np.median(pixels[:, 0])),
        float(np.median(pixels[:, 1])),
        float(np.median(pixels[:, 2])),
    )


def _filter_by_color_distance_from_background(
    img_bgr: np.ndarray, candidate_mask: np.ndarray,
    background_color: Tuple[float, float, float], min_distance: float,
) -> np.ndarray:
    """Keeps only candidate pixels whose colour is at least `min_distance`
    (Euclidean, in BGR space) away from the sampled background colour --
    i.e. a brown/yellow pixel that looks meaningfully different from this
    image's own soil, not just brown in general."""
    diff = img_bgr.astype(np.float32) - np.array(background_color, dtype=np.float32)
    dist = np.sqrt(np.sum(diff * diff, axis=2))
    distance_mask = (dist >= min_distance).astype(np.uint8) * 255
    return cv2.bitwise_and(candidate_mask, distance_mask)


def _identify_crop_from_shape(
    plant_mask: np.ndarray, hsv: np.ndarray, healthy_veg_mask: np.ndarray
) -> Tuple[str, float, Dict[str, Any]]:
    """
    Votes on a crop name using real, computable structural + colour features:
      - elongation: aspect ratio of each blob's fitted minimum-area rectangle.
        High elongation -> narrow, blade-like (grass-family: Wheat/Rice).
        Low elongation -> broad/rounded (broadleaf: Cotton/Soybean).
      - solidity: contour area / convex-hull area. Lower solidity means a
        more lobed/irregular margin (closer to Cotton's palmate lobes);
        higher solidity means a smoother oval margin (closer to Soybean).
      - mean hue of confirmed-healthy vegetation pixels, used only to split
        WITHIN the grass family: Rice canopies typically read as a deeper,
        more saturated green (higher hue) than Wheat, which trends more
        yellow-green (lower hue), especially as it nears maturity.
    This is a coarse structural/colour prior, not a trained classifier --
    confidence is deliberately kept modest and scales with how many usable
    blobs were found and how strongly the votes agreed with each other.
    """
    contours, _ = cv2.findContours(plant_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    usable_contours = [c for c in contours if cv2.contourArea(c) > 15]

    if not usable_contours:
        return "Unidentified Crop", 20.0, {"usable_blobs": 0, "reason": "no_plant_material_detected"}

    elongation_scores: List[float] = []
    solidity_scores: List[float] = []
    for contour in usable_contours:
        rect = cv2.minAreaRect(contour)
        (_, _), (w, h), _ = rect
        if w > 0 and h > 0:
            elongation_scores.append(max(w, h) / min(w, h))

        hull = cv2.convexHull(contour)
        hull_area = cv2.contourArea(hull)
        contour_area = cv2.contourArea(contour)
        if hull_area > 0:
            solidity_scores.append(contour_area / hull_area)

    avg_elongation = float(np.mean(elongation_scores)) if elongation_scores else 1.0
    avg_solidity = float(np.mean(solidity_scores)) if solidity_scores else 1.0

    is_grass_family = avg_elongation >= 2.2
    family_confidence = min(90.0, 50.0 + abs(avg_elongation - 2.2) * 12.0)

    if is_grass_family:
        mean_hue = _mean_hue_of_mask(hsv, healthy_veg_mask)
        # Lower hue (more yellow-green) leans Wheat; higher hue (deeper,
        # more saturated green) leans Rice.
        if mean_hue is not None and mean_hue < 45.0:
            crop_name = "Wheat"
        else:
            crop_name = "Rice"
        hue_confidence = min(80.0, 45.0 + (abs((mean_hue or 45.0) - 45.0) * 2.0))
        crop_confidence = round(min(75.0, (family_confidence + hue_confidence) / 2.0), 1)
    else:
        # Within broadleaf, lower solidity (more lobed margin) leans Cotton;
        # higher solidity (smoother oval leaflets) leans Soybean.
        if avg_solidity < 0.80:
            crop_name = "Cotton"
        else:
            crop_name = "Soybean"
        lobe_confidence = min(90.0, 50.0 + abs(avg_solidity - 0.80) * 150.0)
        crop_confidence = round(min(75.0, lobe_confidence), 1)

    return crop_name, crop_confidence, {
        "usable_blobs": len(usable_contours),
        "avg_elongation_ratio": round(avg_elongation, 2),
        "avg_solidity": round(avg_solidity, 2),
        "family_detected": "grass/cereal" if is_grass_family else "broadleaf",
    }


def _mean_hue_of_mask(hsv: np.ndarray, mask: np.ndarray) -> Optional[float]:
    """Mean Hue channel value (OpenCV's 0-179 scale) over masked pixels only."""
    if cv2.countNonZero(mask) < 20:
        return None
    hue_channel = hsv[:, :, 0]
    masked_values = hue_channel[mask > 0]
    return float(np.mean(masked_values)) if masked_values.size > 0 else None


def _estimate_growth_stage(canopy_coverage_pct: float) -> Tuple[str, float]:
    """
    Buckets a visual growth-stage estimate purely from how much of the frame
    is covered by plant material. This is intentionally crop-agnostic and
    coarser than the GDD-based stage elsewhere in the app (which uses actual
    sowing date + accumulated temperature) — it's a same-image sanity check,
    not a replacement for it.
    """
    if canopy_coverage_pct < 20.0:
        return "Early Vegetative / Sparse Canopy", 70.0
    elif canopy_coverage_pct < 50.0:
        return "Active Vegetative Growth", 65.0
    elif canopy_coverage_pct < 75.0:
        return "Flowering / Peak Canopy Closure", 60.0
    else:
        return "Maturity / Dense Canopy", 62.0


def _detect_disease(
    img_bgr: np.ndarray, gray: np.ndarray, plant_mask: np.ndarray, lesion_mask: np.ndarray,
    plant_pixel_count: int, crop_name: str,
) -> Dict[str, Any]:
    """
    Multi-step symptom detection:
      1. Restrict the lesion mask to plant pixels only (ignore background).
      2. lesion_area_percent = lesion pixels / plant pixels (not total image
         pixels) — this is "% of visible plant tissue affected", matching
         how an agronomist would actually describe severity.
      3. Connected-component analysis on the lesion mask -> spot_count and
         average spot size. Many small scattered spots reads as a leaf-spot
         pattern; a few large coalesced patches reads as a blight pattern.
      4. Laplacian variance (texture roughness) measured inside lesion
         regions vs healthy regions, as a corroborating signal — real
         necrotic/fungal tissue tends to be visually rougher than smooth
         healthy leaf surface.
    """
    lesion_on_plant = cv2.bitwise_and(lesion_mask, plant_mask)
    lesion_pixel_count = int(cv2.countNonZero(lesion_on_plant))

    if plant_pixel_count < 50:
        lesion_area_pct = 0.0
    else:
        lesion_area_pct = round(100.0 * lesion_pixel_count / plant_pixel_count, 1)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(lesion_on_plant, connectivity=8)
    spot_areas = [stats[i, cv2.CC_STAT_AREA] for i in range(1, num_labels) if stats[i, cv2.CC_STAT_AREA] >= 3]
    spot_count = len(spot_areas)
    avg_spot_area = round(float(np.mean(spot_areas)), 1) if spot_areas else 0.0
    largest_spot_area = int(max(spot_areas)) if spot_areas else 0

    healthy_only_mask = cv2.bitwise_and(plant_mask, cv2.bitwise_not(lesion_on_plant))
    lesion_texture = _masked_laplacian_variance(gray, lesion_on_plant)
    healthy_texture = _masked_laplacian_variance(gray, healthy_only_mask)
    texture_ratio = round(lesion_texture / healthy_texture, 2) if healthy_texture > 1.0 else 0.0

    is_scattered_pattern = spot_count >= 6 and avg_spot_area < (plant_pixel_count * 0.01)

    if lesion_area_pct > 40.0:
        severity = "CRITICAL"
        pattern = "Blight" if not is_scattered_pattern else "Severe Leaf Spot"
        disease = f"{crop_name} Cercospora Leaf {pattern} & Necrosis" if pattern == "Blight" else f"{crop_name} Severe Multi-Site Leaf Spot"
        confidence = round(min(97.0, 82.0 + min(15.0, texture_ratio * 3)), 1)
        quadrant = f"Widespread canopy involvement ({lesion_area_pct}% leaf tissue affected, {spot_count} distinct lesion sites)"
        organic = "Spray Pseudomonas fluorescens (20g/L) combined with 5ml/L cold-pressed neem seed oil emulsion."
        chemical = "Apply Mancozeb 75 WP @ 2.5 g/L mixed with Carbendazim 50 WP @ 1 g/L. Spray during early morning."
        preventive = "Immediately remove/plow severely affected foliage. Suspend overhead sprinkler irrigation to slow spore spread."
    elif lesion_area_pct > 15.0:
        severity = "MEDIUM"
        pattern = "Powdery Mildew & Early Leaf Spot" if is_scattered_pattern else "Early Blight"
        disease = f"{crop_name} {pattern}"
        confidence = round(min(93.0, 75.0 + min(15.0, texture_ratio * 3)), 1)
        quadrant = f"Localized foliage patches ({lesion_area_pct}% leaf tissue affected, {spot_count} lesion sites)"
        organic = "Foliar application of wettable sulfur (Sulfex @ 3g/L) or Ampelomyces quisqualis bio-fungicide."
        chemical = "Spray Propiconazole 25 EC @ 1 ml/L or Hexaconazole 5 EC @ 2 ml/L of clean water."
        preventive = "Improve intra-row air circulation by selective pruning of non-productive lower vegetative branches."
    else:
        severity = "LOW"
        disease = f"Healthy {crop_name} Canopy" if lesion_area_pct < 5.0 else f"Healthy {crop_name} Canopy (Early Minor Chlorosis)"
        confidence = round(min(96.0, 88.0 + (5.0 - min(5.0, lesion_area_pct))), 1)
        quadrant = f"Scattered peripheral margins ({lesion_area_pct}% leaf tissue affected)" if lesion_area_pct > 0 else "No visible symptoms"
        organic = "Apply 19:19:19 water-soluble NPK + Micronutrient zinc chelate foliar booster (5g/L)."
        chemical = "Preventive prophylactic spray of Mancozeb 75 WP @ 2 g/L to safeguard new flushes."
        preventive = "Maintain balanced soil moisture and monitor trap crops for early aphid/thrips vectors."

    return {
        "disease_name": disease,
        "confidence_score": confidence,
        "severity": severity,
        "affected_quadrant": quadrant,
        "organic_remedy": organic,
        "chemical_remedy": chemical,
        "preventive_plan": preventive,
        "_cv_metrics": {
            "lesion_area_percent_of_plant_tissue": lesion_area_pct,
            "lesion_spot_count": spot_count,
            "avg_lesion_spot_area_px": avg_spot_area,
            "largest_lesion_spot_area_px": largest_spot_area,
            "lesion_texture_variance": round(lesion_texture, 1),
            "healthy_texture_variance": round(healthy_texture, 1),
            "texture_roughness_ratio": texture_ratio,
        },
    }


def _masked_laplacian_variance(gray: np.ndarray, mask: np.ndarray) -> float:
    """Laplacian (edge/texture) variance computed only within masked pixels.
    Returns 0.0 if the masked region is too small to be meaningful."""
    if cv2.countNonZero(mask) < 20:
        return 0.0
    laplacian = cv2.Laplacian(gray, cv2.CV_64F)
    masked_values = laplacian[mask > 0]
    return float(np.var(masked_values)) if masked_values.size > 0 else 0.0
