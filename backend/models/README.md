# Trained Drone Model

`soya_final_best.keras` is the trained EfficientNetB0 soybean UAV classifier used by Drone Studio.

Classes (exact order):

1. Healthy
2. Mosaic
3. Rust
4. Semilooper_Pest

Input: RGB image resized to 224x224.
Best held-out validation accuracy reported from the training run: 92.09%.

The model provides image-level classification and confidence; it does not provide a pixel-wise disease mask or medication knowledge.
