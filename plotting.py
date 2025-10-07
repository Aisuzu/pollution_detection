import rasterio
import numpy as np
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.manifold import TSNE
import matplotlib.pyplot as plt
import matplotlib.image as pltimg
import os
import time

with rasterio.open('wakashio_result/openEO_2020-07-17Z.tif') as src:
    data = src.read()   # shape: (bands, height, width)
    profile = src.profile

# Assume band order: [B02, B03, B04, B08, B11, SCL]
B02 = data[0].astype(float)  # Blue
B03 = data[1].astype(float)  # Green
B04 = data[2].astype(float)  # Red
B08 = data[3].astype(float)  # NIR

# --- Helper: normalize to [0,1] for plotting ---
def normalize(band):
    band_min, band_max = np.nanpercentile(band, (2, 98))  # stretch between 2-98%
    return np.clip((band - band_min) / (band_max - band_min), 0, 1)

# --- Create True Color (RGB) ---
rgb = np.dstack([normalize(B04), normalize(B03), normalize(B02)])

# --- Create False Color (NIR, Red, Green) ---
false_color = np.dstack([normalize(B08), normalize(B04), normalize(B03)])

# --- Plot ---
fig, axes = plt.subplots(1, 2, figsize=(14, 7))

axes[0].imshow(rgb)
axes[0].set_title("True Color (RGB)")
axes[0].axis("off")

axes[1].imshow(false_color)
axes[1].set_title("False Color (NIR-Red-Green)")
axes[1].axis("off")

plt.show()

'''
image_stack = []

for root, dirs, files in os.walk("classified_result"):
    for file in files:
        if file.endswith(".tif"):
            tiff_file = os.path.join(root, file)
            with rasterio.open(tiff_file) as src:
                image = src.read(1)
                image_stack.append(image)

image_stack = np.array(image_stack)

print("Stacked image shape:", image_stack.shape)

#Preprocessing
n_time, height, width = image_stack.shape

reshaped = image_stack.transpose(1, 2, 0).reshape(-1, n_time)

total_pixels = reshaped.shape[0]
nan_count_per_pixel = np.isnan(reshaped).sum(axis=1)
print("Total pixels:", total_pixels)
print("Pixels with 0 NaNs:", np.sum(nan_count_per_pixel == 0))
print("Pixels with at least 1 NaN:", np.sum(nan_count_per_pixel > 0))
print("Pixels fully NaN:", np.sum(nan_count_per_pixel == n_time))

max_nan_fraction = 0.6
max_nan_count = int(n_time * max_nan_fraction)
print(f"Allowing up to {max_nan_count} missing values per pixel")

valid_mask = (np.isnan(reshaped).sum(axis=1) <= max_nan_count)
clean_data = reshaped[valid_mask]

print("Clean data shape:", clean_data.shape)
print("Original reshaped shape:", reshaped.shape)
print("NaN count per pixel:", np.isnan(reshaped).sum(axis=1))
print("Valid pixels:", valid_mask.sum())

pixel_means = np.nanmean(clean_data, axis=1, keepdims=True)
clean_data_filled = np.where(np.isnan(clean_data), pixel_means, clean_data)

#Normalize the data
scaler = StandardScaler()
normalized_data = scaler.fit_transform(clean_data_filled)

start = time.perf_counter()
pca = PCA(n_components=2)
X_pca = pca.fit_transform(normalized_data)
end = time.perf_counter()

print(f"Time PCA in {end-start:0.4f} seconds")

start = time.perf_counter()
tsne = TSNE(n_components=2, perplexity=30, random_state=42)
X_tsne = tsne.fit_transform(X_pca)
end = time.perf_counter()

print(f"Time TSNE in {end-start:0.4f} seconds")

n_cluster = 4
kmeans = KMeans(n_clusters=n_cluster, random_state=42)
labels = kmeans.fit_predict(X_tsne)

plt.figure(figsize=(8, 6))
plt.scatter(X_pca[:, 0], X_pca[:, 1], c=labels, cmap='tab10', s=0.5)
plt.title("Clusters in PCA Space")
plt.xlabel("PC1")
plt.ylabel("PC2")
plt.colorbar(label="Cluster")
#plt.show()

plt.figure(figsize=(8, 6))
plt.scatter(X_tsne[:, 0], X_tsne[:, 1], c=labels, cmap='tab10', s=0.5)
plt.title("Clusters in t-SNE Space")
plt.xlabel("Dim 1")
plt.ylabel("Dim 2")
plt.colorbar(label="Cluster")
plt.show()

print("Cluster labels shape:", labels.shape)

cluster_map_flat = np.full((height*width), fill_value=-1, dtype=int)
cluster_map_flat[valid_mask] = labels
cluster_map = cluster_map_flat.reshape((height, width))

plt.figure(figsize=(10, 8))
plt.imshow(cluster_map, cmap="tab10")
plt.colorbar(label="Cluster")
plt.title("KMeans Clustering of NDWI/FAI Time Series")
plt.show()

tiff_file = None
for root, dirs, files in os.walk("wakashio_result"):
    for file in files:
        if file.endswith(".tif"):
            tiff_file = os.path.join(root, file)
            break

#Read and plot
if tiff_file:
    with rasterio.open(tiff_file) as src:
        data = src.read(1)  # Read single band
        plt.figure(figsize=(8, 6))
        plt.imshow(data, cmap="viridis", vmin=0.5, vmax=2.5, interpolation="none")
        plt.title("Turbidity Map")
        plt.colorbar(label="Turbidity Index (B08/B04)")
        plt.axis("off")
        plt.show()
else:
    print("GeoTIFF result not found.")
'''