import os
import rasterio
import numpy as np
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
import matplotlib.pyplot as plt
import time

image_stack = []

for root, dirs, files in os.walk("wakashio_result"):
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
max_nan_fraction = 0.6
max_nan_count = int(n_time * max_nan_fraction)

total_pixels = reshaped.shape[0]
nan_count_per_pixel = np.isnan(reshaped).sum(axis=1)
valid_mask = (np.isnan(reshaped).sum(axis=1) <= max_nan_count)

pixel_means = np.nanmean(reshaped, axis=1, keepdims=True)


print("Total pixels:", total_pixels)
print("Pixels with 0 NaNs:", np.sum(nan_count_per_pixel == 0))
print("Pixels with at least 1 NaN:", np.sum(nan_count_per_pixel > 0))
print("Pixels fully NaN:", np.sum(nan_count_per_pixel == n_time))
print("Pixel mean:", pixel_means.shape)

mask = np.all(np.isfinite(reshaped), axis=1) & np.all(reshaped > 0, axis=1)
X = reshaped[mask]

print("Valid samples:", X.shape[0])

#Normalize the data
scaler = StandardScaler()
normalized_data = scaler.fit_transform(X)

start = time.perf_counter()
pca = PCA(n_components=2)
X_pca = pca.fit_transform(normalized_data)
end = time.perf_counter()

print(f"Time PCA in {end-start:0.4f} seconds")


n_cluster = 4
kmeans = KMeans(n_clusters=n_cluster, random_state=42)
labels = kmeans.fit_predict(normalized_data)

print("Cluster labels shape:", labels.shape)

cluster_map_flat = np.full((height*width), fill_value=-1, dtype=int)
cluster_map_flat[mask] = labels
cluster_map = cluster_map_flat.reshape((height, width))

plt.figure(figsize=(10, 8))
plt.imshow(cluster_map, cmap="tab10")
plt.colorbar(label="Cluster")
plt.title("KMeans Clustering of NDWI/FAI Time Series")
plt.show()
