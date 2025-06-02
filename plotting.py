import rasterio
import matplotlib.pyplot as plt
import os

tiff_file = None
for root, dirs, files in os.walk("classified_result"):
    for file in files:
        if file.endswith(".tif"):
            tiff_file = os.path.join(root, file)
            break

# Read and plot
if tiff_file:
    with rasterio.open(tiff_file) as src:
        data = src.read(1)  # Read single band
        plt.figure(figsize=(8, 6))
        plt.imshow(data, cmap="viridis", vmin=0.5, vmax=2.5, interpolation="none")
        plt.title("Turbidity Map – Helsinki Summer 2023")
        plt.colorbar(label="Turbidity Index (B08/B04)")
        plt.axis("off")
        plt.show()
else:
    print("GeoTIFF result not found.")

