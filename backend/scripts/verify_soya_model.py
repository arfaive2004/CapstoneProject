"""Quick local smoke test for the bundled soybean UAV classifier.

Usage from backend/:
    python scripts/verify_soya_model.py path/to/image.jpg

This script loads the exact bundled .keras artifact, applies the same 224x224
RGB preprocessing used by the API, and prints all four class probabilities.
"""

from pathlib import Path
import argparse
import numpy as np
from PIL import Image

from app.core.config import BASE_DIR, settings

CLASSES = ["Healthy", "Mosaic", "Rust", "Semilooper_Pest"]


def resolve_model_path() -> Path:
    path = Path(settings.SOYA_MODEL_PATH)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path.resolve()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", help="Path to a soybean UAV image")
    args = parser.parse_args()

    try:
        import tensorflow as tf
    except Exception as exc:
        print(f"TensorFlow import failed: {exc}")
        return 2

    model_path = resolve_model_path()
    if not model_path.is_file():
        print(f"Model not found: {model_path}")
        return 2

    with Image.open(args.image) as img:
        img = img.convert("RGB").resize((224, 224), Image.Resampling.BILINEAR)
        batch = np.expand_dims(np.asarray(img, dtype=np.float32), axis=0)

    model = tf.keras.models.load_model(str(model_path), compile=False)
    probabilities = np.asarray(model(batch, training=False).numpy()[0], dtype=np.float32)
    probabilities = probabilities / float(probabilities.sum())

    predicted_id = int(np.argmax(probabilities))

    print(f"Model: {model_path}")
    print(f"Prediction: {CLASSES[predicted_id]}")
    print(f"Confidence: {probabilities[predicted_id] * 100:.2f}%")
    print("Probabilities:")
    for name, probability in zip(CLASSES, probabilities):
        print(f"  {name:18s}: {probability * 100:.2f}%")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
