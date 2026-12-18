"""Soybean UAV disease inference and agricultural advisory pipeline.

Production flow:

    uploaded aerial image
        -> EfficientNetB0 classifier trained on MH-SoyaHealthVision UAV data
        -> disease + real model confidence
        -> Gemini agricultural advisory using ``gemini-flash-latest``
        -> treatment / containment / prevention guidance for the UI

The classifier is scoped to the four conditions it learned:
Healthy, Mosaic, Rust and Semilooper_Pest.
"""

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

import numpy as np
from PIL import Image

from app.core.config import BASE_DIR, settings

SOYBEAN_CLASSES = [
    "Healthy",
    "Mosaic",
    "Rust",
    "Semilooper_Pest",
]

_MODEL = None
_MODEL_LOCK = threading.Lock()
_MODEL_PATH = None


class ModelInferenceError(RuntimeError):
    """Raised when the trained soybean model cannot be loaded or used."""


def _resolved_model_path() -> Path:
    """Resolve SOYA_MODEL_PATH predictably, including relative .env values."""
    configured = Path(settings.SOYA_MODEL_PATH)
    if not configured.is_absolute():
        configured = BASE_DIR / configured
    return configured.resolve()


def _get_soybean_model():
    """Load the trained Keras model once per backend process."""
    global _MODEL, _MODEL_PATH

    if _MODEL is not None:
        return _MODEL

    model_path = _resolved_model_path()
    _MODEL_PATH = str(model_path)

    if not model_path.is_file():
        raise ModelInferenceError(
            f"Soybean model not found at '{model_path}'. "
            "Expected backend/models/soya_final_best.keras or a valid SOYA_MODEL_PATH."
        )

    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL

        try:
            import tensorflow as tf
        except Exception as exc:
            raise ModelInferenceError(
                "TensorFlow is required for soybean UAV inference. "
                "Install the backend requirements before using Drone Studio."
            ) from exc

        try:
            model = tf.keras.models.load_model(
                str(model_path),
                compile=False,
            )
        except Exception as exc:
            raise ModelInferenceError(
                f"Unable to load soybean model '{model_path}': {exc}"
            ) from exc

        # Hard safety check: the trained artifact must be a 4-class classifier.
        try:
            output_units = int(model.output_shape[-1])
        except Exception as exc:
            raise ModelInferenceError(
                "Loaded soybean model has an unreadable output shape."
            ) from exc

        if output_units != len(SOYBEAN_CLASSES):
            raise ModelInferenceError(
                f"Loaded soybean model outputs {output_units} classes, "
                f"but this application expects {len(SOYBEAN_CLASSES)}: {SOYBEAN_CLASSES}."
            )

        _MODEL = model
        _MODEL_PATH = str(model_path)
        return _MODEL


def _prepare_image(image_path: str) -> np.ndarray:
    """Prepare a single UAV image for the exact 224x224 RGB model input contract."""
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            img = img.resize((224, 224), Image.Resampling.BILINEAR)
            array = np.asarray(img, dtype=np.float32)
    except Exception as exc:
        raise ModelInferenceError(
            f"Unable to read drone image '{image_path}': {exc}"
        ) from exc

    # The saved EfficientNetB0 artifact contains its own /1-255 rescaling
    # layer, so inference must receive float RGB pixels in the 0-255 range.
    return np.expand_dims(array, axis=0)



# Confidence below this threshold is flagged so the farmer rescans the area
# instead of acting on an uncertain prediction.
LOW_CONFIDENCE_THRESHOLD = 60.0

# Longest we wait for the LLM advisory before using the built-in advisory.
ADVISORY_TIMEOUT_S = float(os.environ.get("ADVISORY_TIMEOUT_S", "20"))


def _find_backbone(model):
    """Return the nested EfficientNet backbone if the model wraps one."""
    for layer in model.layers:
        if hasattr(layer, "layers") and any(
            getattr(sub, "name", "") == "top_activation" for sub in layer.layers
        ):
            return layer
    return None


def _gradcam_heatmap(model, batch: np.ndarray, class_id: int) -> np.ndarray:
    """Grad-CAM over the last convolutional block of EfficientNetB0.

    Returns a heatmap in [0, 1] at the resolution of the final feature map
    (7x7 for a 224x224 input). It shows which regions of the image pushed
    the model towards the predicted class; it is an explanation aid, not a
    lesion segmentation.
    """
    import tensorflow as tf

    inputs = tf.convert_to_tensor(batch)
    backbone = _find_backbone(model)

    if backbone is None:
        # Flat functional model: the conv layer is reachable directly.
        conv_layer = model.get_layer("top_activation")
        grad_model = tf.keras.Model(model.inputs, [conv_layer.output, model.output])
        with tf.GradientTape() as tape:
            conv_out, preds = grad_model(inputs, training=False)
            score = preds[:, class_id]
    else:
        # Nested backbone: run the outer layers in order and expose the
        # backbone's last conv activation to the tape.
        inner = tf.keras.Model(
            backbone.inputs,
            [backbone.get_layer("top_activation").output, backbone.output],
        )
        with tf.GradientTape() as tape:
            x = inputs
            conv_out = None
            for layer in model.layers:
                if isinstance(layer, tf.keras.layers.InputLayer):
                    continue
                if layer is backbone:
                    conv_out, x = inner(x, training=False)
                else:
                    x = layer(x, training=False)
            score = x[:, class_id]

    grads = tape.gradient(score, conv_out)
    weights = tf.reduce_mean(grads, axis=(0, 1, 2))
    cam = tf.reduce_sum(conv_out[0] * weights, axis=-1)
    cam = tf.nn.relu(cam).numpy()
    peak = float(cam.max())
    return cam / peak if peak > 0 else cam


def _jet(values: np.ndarray) -> np.ndarray:
    """Map [0, 1] values to an RGB 'jet' colour ramp (uint8)."""
    v = np.clip(values, 0.0, 1.0)
    r = np.clip(1.5 - np.abs(4.0 * v - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * v - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * v - 1.0), 0.0, 1.0)
    return (np.stack([r, g, b], axis=-1) * 255).astype(np.uint8)


def save_gradcam_overlay(image_path: str, heatmap: np.ndarray, max_width: int = 960) -> str:
    """Blend the heatmap over the original image and save it next to it.

    Returns the overlay's file name.
    """
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        if img.width > max_width:
            img = img.resize((max_width, round(img.height * max_width / img.width)), Image.Resampling.BILINEAR)
        heat = Image.fromarray((np.clip(heatmap, 0, 1) * 255).astype(np.uint8)).resize(
            img.size, Image.Resampling.BICUBIC
        )
        heat_arr = np.asarray(heat, dtype=np.float32) / 255.0
        colour = _jet(heat_arr).astype(np.float32)
        base = np.asarray(img, dtype=np.float32)
        alpha = (0.15 + 0.45 * heat_arr)[..., None]
        blended = (base * (1 - alpha) + colour * alpha).clip(0, 255).astype(np.uint8)

    stem = Path(image_path).stem
    out_name = f"{stem}_gradcam.jpg"
    Image.fromarray(blended).save(Path(image_path).with_name(out_name), quality=88)
    return out_name


def _predict_sync(image_path: str) -> Dict[str, Any]:
    """Run the trained model and return its actual probability vector."""
    model = _get_soybean_model()
    batch = _prepare_image(image_path)

    try:
        # Calling the model directly avoids any generator/fit state and gives
        # us the exact softmax vector emitted by the loaded artifact.
        probabilities = model(batch, training=False).numpy()[0]
    except Exception as exc:
        raise ModelInferenceError(
            f"Soybean model inference failed for '{image_path}': {exc}"
        ) from exc

    probabilities = np.asarray(probabilities, dtype=np.float32).reshape(-1)

    if probabilities.shape[0] != len(SOYBEAN_CLASSES):
        raise ModelInferenceError(
            f"Unexpected model output size {probabilities.shape[0]}; "
            f"expected {len(SOYBEAN_CLASSES)}."
        )

    # Basic numerical guard. The model ends in softmax, but normalize tiny
    # floating-point drift defensively before reporting percentages.
    total = float(probabilities.sum())
    if total <= 0 or not np.isfinite(total):
        raise ModelInferenceError("Model returned an invalid probability vector.")

    probabilities = probabilities / total
    predicted_id = int(np.argmax(probabilities))
    confidence = float(probabilities[predicted_id] * 100.0)

    class_probabilities = {
        SOYBEAN_CLASSES[i]: round(float(probabilities[i] * 100.0), 2)
        for i in range(len(SOYBEAN_CLASSES))
    }

    result = {
        "crop_name": "Soybean",
        "crop_confidence": 100.0,
        "disease_name": SOYBEAN_CLASSES[predicted_id],
        "confidence_score": round(confidence, 2),
        "predicted_class_id": predicted_id,
        "class_probabilities": class_probabilities,
        "engine": "EfficientNetB0",
        "model_file": Path(_MODEL_PATH or _resolved_model_path()).name,
        "low_confidence": confidence < LOW_CONFIDENCE_THRESHOLD,
        "gradcam_url": None,
    }

    # Explainability is best-effort: a failure here must never block the
    # diagnosis itself.
    try:
        heatmap = _gradcam_heatmap(model, batch, predicted_id)
        overlay_name = save_gradcam_overlay(image_path, heatmap)
        result["gradcam_url"] = f"/uploads/drone_images/{overlay_name}"
    except Exception as exc:
        print(f"[SOYBEAN-ML] Grad-CAM unavailable for {Path(image_path).name}: {exc}")

    print(
        "[SOYBEAN-ML] "
        f"image={Path(image_path).name} "
        f"prediction={result['disease_name']} "
        f"confidence={result['confidence_score']:.2f}% "
        f"probabilities={json.dumps(class_probabilities, sort_keys=True)}"
    )
    return result


async def classify_soybean_image(image_path: str) -> Dict[str, Any]:
    """Run the trained classifier without blocking the FastAPI event loop."""
    return await asyncio.to_thread(_predict_sync, image_path)


def soybean_model_status() -> Dict[str, Any]:
    """Return a small diagnostic payload useful for local deployment checks."""
    model_path = _resolved_model_path()
    payload: Dict[str, Any] = {
        "model_file": model_path.name,
        "model_path": str(model_path),
        "model_exists": model_path.is_file(),
        "classes": SOYBEAN_CLASSES,
        "engine": "EfficientNetB0",
        "loaded": _MODEL is not None,
    }

    if _MODEL is not None:
        try:
            payload["input_shape"] = tuple(_MODEL.input_shape)
            payload["output_shape"] = tuple(_MODEL.output_shape)
        except Exception:
            pass

    return payload


# Conservative fallback is used only when Gemini is unavailable. It never
# changes the ML diagnosis or confidence, and it does not invent a pesticide dose.
FALLBACK_ADVISORIES: Dict[str, Dict[str, str]] = {
    "Healthy": {
        "severity": "LOW",
        "organic_remedy": "No disease treatment is indicated by this classification. Continue field scouting and maintain balanced irrigation and nutrition.",
        "chemical_remedy": "No pesticide application is indicated solely from a Healthy classification. Do not spray preventively without an agronomic reason and an approved label.",
        "preventive_plan": "Continue routine scouting and rescan areas showing discoloration, insect pressure, or canopy decline.",
    },
    "Mosaic": {
        "severity": "MEDIUM",
        "organic_remedy": "Mosaic disease has no curative spray. Focus on sanitation, removal of severely affected plants where practical, and integrated management of insect vectors.",
        "chemical_remedy": "Do not claim a fungicide cures a viral mosaic infection. If vector control is required, use only locally registered products and follow the current product label.",
        "preventive_plan": "Remove heavily symptomatic plants where permitted, control known insect vectors, manage weeds that can host vectors, and monitor surrounding canopy.",
    },
    "Rust": {
        "severity": "MEDIUM",
        "organic_remedy": "Prioritize early scouting, sanitation where practical, canopy management, and locally approved biological disease-management options.",
        "chemical_remedy": "For confirmed soybean rust, use a fungicide program based on a locally registered and agronomist-approved active ingredient. Follow the current product label for dose, timing, re-entry and pre-harvest requirements.",
        "preventive_plan": "Scout neighboring canopy, monitor weather conditions favorable to rust, and rescan the field after the locally recommended intervention interval.",
    },
    "Semilooper_Pest": {
        "severity": "MEDIUM",
        "organic_remedy": "Use integrated pest management, conserve natural enemies, and consider an appropriate locally approved biological control when suited to the pest stage.",
        "chemical_remedy": "For confirmed damaging semilooper pressure, use only a locally registered insecticide effective against the identified larval pest and follow the product label.",
        "preventive_plan": "Scout leaf undersides and tender growth, monitor pest pressure, conserve beneficial insects, and rescan hotspots.",
    },
}


ADVISORY_PROMPT_TEMPLATE = """
You are the agricultural advisory layer of a soybean crop-health application.

A trained computer-vision model has ALREADY analyzed one soybean UAV image.
Do not change the supplied ML diagnosis or ML confidence. Your job is to turn
that diagnosis into practical agricultural guidance.

Crop: Soybean
ML diagnosis: {disease}
ML confidence: {confidence:.2f}%
Spatial limitation: the classifier is image-level only. It does NOT localize
infected pixels or provide a reliable infected-area percentage. Do not invent
spatial coordinates, quadrants, or percentages.

Return ONLY valid JSON with exactly these fields:
{{
  "severity": "LOW | MEDIUM | CRITICAL",
  "affected_quadrant": "Whole captured frame (not spatially localized by this classifier)",
  "organic_remedy": "plain-language non-chemical management advice",
  "chemical_remedy": "chemical/insecticide/fungicide guidance only when appropriate; never invent a dose",
  "preventive_plan": "clear containment and monitoring procedure",
  "advisory_note": "brief explanation and limitations"
}}

Rules:
- For Healthy, do not recommend pesticide treatment.
- For Mosaic, do not claim a fungicide cures the virus.
- Do not fabricate product brands, formulations, rates, mixing instructions,
  harvest intervals, or legal approvals.
- Chemical recommendations must be framed as verification against the current
  locally registered product label and agricultural guidance.
- Distinguish model confidence from disease severity.
- Do not pretend that the classifier performs segmentation.
"""


def _clean_json_text(text: str) -> str:
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def _generate_advisory_sync(disease: str, confidence: float) -> Dict[str, Any]:
    """Call Gemini only for advisory generation, never for visual diagnosis."""
    api_key = settings.GEMINI_API_KEY
    if not api_key or api_key == "your_gemini_api_key_here":
        raise RuntimeError("GEMINI_API_KEY is not configured")

    from google import genai
    from google.genai import types

    # Hard HTTP timeout so a slow Gemini response cannot stall a diagnosis.
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(ADVISORY_TIMEOUT_S * 1000)),
    )
    prompt = ADVISORY_PROMPT_TEMPLATE.format(
        disease=disease,
        confidence=confidence,
    )

    response = client.models.generate_content(
        model=settings.GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.2,
            response_mime_type="application/json",
        ),
    )

    parsed = json.loads(_clean_json_text(response.text or "{}"))
    severity = str(parsed.get("severity", "MEDIUM")).upper()
    if severity not in {"LOW", "MEDIUM", "CRITICAL"}:
        severity = "MEDIUM"

    return {
        "severity": severity,
        "affected_quadrant": parsed.get(
            "affected_quadrant",
            "Whole captured frame (not spatially localized by this classifier)",
        ),
        "organic_remedy": str(parsed.get("organic_remedy", "Consult a local agronomist.")),
        "chemical_remedy": str(parsed.get("chemical_remedy", "Verify locally registered treatment options and follow the product label.")),
        "preventive_plan": str(parsed.get("preventive_plan", "Continue scouting and rescan the field.")),
        "advisory_note": str(parsed.get("advisory_note", "Advisory generated from the ML diagnosis; verify locally before treatment.")),
        "engine": settings.GEMINI_MODEL,
        "status": "live_advisory",
    }


async def get_agricultural_advisory(disease: str, confidence: float) -> Dict[str, Any]:
    """Generate a fresh advisory for the supplied ML result."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_generate_advisory_sync, disease, confidence),
            timeout=ADVISORY_TIMEOUT_S + 5,
        )
    except Exception as exc:
        fallback = FALLBACK_ADVISORIES.get(disease, {
            "severity": "MEDIUM",
            "organic_remedy": "Seek local agricultural guidance and continue field scouting.",
            "chemical_remedy": "Do not apply an unverified chemical treatment. Consult local agricultural guidance and the current product label.",
            "preventive_plan": "Continue scouting and rescan after the recommended monitoring interval.",
        })
        return {
            **fallback,
            "affected_quadrant": "Whole captured frame (not spatially localized by this classifier)",
            "advisory_note": "Gemini advisory was unavailable; a conservative built-in advisory was used. Verify treatment locally.",
            "engine": settings.GEMINI_MODEL,
            "status": "fallback_advisory",
            "error": str(exc),
        }


async def analyze_field_image(image_path: str) -> Dict[str, Any]:
    """Run ML first, then pass that exact diagnosis/confidence to the advisory layer."""
    ml = await classify_soybean_image(image_path)
    advisory = await get_agricultural_advisory(
        ml["disease_name"],
        ml["confidence_score"],
    )

    return {
        "crop_name": ml["crop_name"],
        "crop_confidence": ml["crop_confidence"],
        "growth_stage": None,
        "growth_stage_confidence": None,
        "disease_name": ml["disease_name"],
        "confidence_score": ml["confidence_score"],
        "severity": advisory["severity"],
        "affected_quadrant": advisory["affected_quadrant"],
        "organic_remedy": advisory["organic_remedy"],
        "chemical_remedy": advisory["chemical_remedy"],
        "preventive_plan": advisory["preventive_plan"],
        "raw_inference_metadata": {
            "ml_engine": ml["engine"],
            "ml_model_file": ml["model_file"],
            "ml_predicted_class_id": ml["predicted_class_id"],
            "ml_class_probabilities": ml["class_probabilities"],
            "ml_low_confidence": ml["low_confidence"],
            "ml_low_confidence_threshold": LOW_CONFIDENCE_THRESHOLD,
            "gradcam_url": ml["gradcam_url"],
            "advisory_engine": advisory["engine"],
            "advisory_status": advisory["status"],
            "advisory_note": advisory["advisory_note"],
        },
    }
