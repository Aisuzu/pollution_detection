import openeo
import time

connection = openeo.connect("openeo.dataspace.copernicus.eu")
list_id = connection.list_collection_ids()
sentinel2_l2a = connection.describe_collection("SENTINEL2_L2A")

print(list_id)

connection.authenticate_oidc()

datacube = connection.load_collection(
    "SENTINEL2_L2A",
    #spatial_extent={"west": 24.5, "east": 25.0, "south": 60.0, "north": 60.2},
    spatial_extent={"west": 57.5, "east": 58.0, "south": -21.0, "north": -20.0},
    temporal_extent = ["2020-07-15", "2020-09-15"],
    bands=["B02", "B03", "B04", "B08", "B11", "SCL"],
    #max_cloud_cover=85,
)

epsilon = 0.0001
green = datacube.band("B03")
red = datacube.band("B04")
nir = datacube.band("B08")
swir1 = datacube.band("B11")
scl = datacube.band("SCL")

water_mask = scl == 6
nir_wl = 842
red_wl = 665
swir_wl = 1610

turbidity_nir = (nir / (red+epsilon)).mask(~water_mask)
turbidity_coast = (green/(red+epsilon))
ndwi = (green-nir) / (green+nir)
ndwi_masked = ndwi.mask(~water_mask)
fai = nir-(red+(swir1-red)*((nir_wl - red_wl) / (swir_wl - red_wl)))
fai_masked = fai.mask(~water_mask)

turbidity_median = turbidity_nir.reduce_dimension(dimension="t", reducer="median")
turbidity_coast_median = turbidity_coast.reduce_dimension(dimension="t", reducer="median")
ndwi_median = ndwi_masked.reduce_dimension("t", "median")
fai_median = fai_masked.reduce_dimension("t", "median")

stacked = ndwi_masked.merge_cubes(fai_masked).merge_cubes(turbidity_median).merge_cubes(turbidity_coast_median)

is_water = ndwi > 0

result = is_water.reduce_dimension(dimension="t", reducer="mean") > 0.5

#output = result.save_result(format="GTiff")
#output = turbidity_median.save_result(format="GTiff")
output = stacked.save_result(format="GTiff")
job = output.execute_batch()


print(job.status())

jobs = job.get_results().get_assets()
print(jobs)

print("Starting download...")
start = time.time()

download_path = job.get_results().download_files(target="wakashio_result")

print("Download complete.")
print(f"Took {time.time() - start:.2f} seconds")
