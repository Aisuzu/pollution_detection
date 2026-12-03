"""
analyse_s2.py – Sentinel-2 L2A analyses (token-free, AWS STAC).

Imported by meer_gui.py, but can also be used standalone
(see the example at the bottom).

Analyses:
  - overview : combined view (NDCI + NDTI)
  - algae    : algae blooms (NDCI)
  - turbidity: turbidity / suspended matter (NDTI)

Install:
  pip install requests rasterio matplotlib numpy
"""

import requests
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds
from rasterio.enums import Resampling

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
BAND_ASSETS = {"B02": "blue", "B03": "green", "B04": "red",
               "B05": "rededge1", "B08": "nir"}
# Sentinel-2 Scene Classification classes treated as unusable:
# 3 = cloud shadow, 8 = cloud medium, 9 = cloud high, 10 = cirrus
SCL_INVALID = {3, 8, 9, 10}

# Region presets (W, S, E, N – used by the GUI as well)
REGIONS = {
    "baltic": [9.83, 54.40, 9.95, 54.50],     # Baltic Sea / Eckernfoerde
    "north_sea": [8.05, 53.85, 8.25, 53.95],  # North Sea / Jadebusen
}


def find_best_scene(bbox, time_range, max_cloud, log=lambda m: print(m)):
    """Finds the Sentinel-2 scene with the least clouds in earth-search."""
    w, s, e, n = bbox
    body = {
        "collections": ["sentinel-2-l2a"],
        "intersects": {"type": "Polygon", "coordinates":
                       [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
        "datetime": time_range,
        "query": {"eo:cloud_cover": {"lt": max_cloud}},
        "limit": 100,
    }
    resp = requests.post(STAC_URL, json=body, timeout=60)
    resp.raise_for_status()
    items = resp.json().get("features", [])
    if not items:
        raise RuntimeError("No Sentinel-2 scene found "
                           "(adjust time range / cloud limit).")
    best = min(items, key=lambda it: it["properties"].get("eo:cloud_cover", 100))
    log(f"S2: {len(items)} scenes, best: "
        f"{best['properties'].get('datetime', '')[:10]} "
        f"({best['properties'].get('eo:cloud_cover', '?')} % clouds)")
    return best


def read_band_window(href, bbox, target_shape=None, nearest=False):
    """Opens a COG remotely (/vsicurl/) and reads only the AOI window.

    target_shape: (height, width) – resamples bands with a different
    resolution (Sentinel-2: 10 m vs. 20 m) onto a common shape.
    """
    method = Resampling.nearest if nearest else Resampling.bilinear
    with rasterio.open(f"/vsicurl/{href}") as src:
        epsg = src.crs.to_epsg()
        # Reproject the bbox from WGS84 to the tile CRS (usually UTM).
        # transform_bounds returns (left, bottom, right, top).
        l, b_, r, t_ = transform_bounds("EPSG:4326", src.crs,
                                       bbox[0], bbox[1], bbox[2], bbox[3])
        window = from_bounds(l, b_, r, t_, transform=src.transform)
        if target_shape is None:
            data = src.read(1, window=window).astype("float32")
        else:
            data = src.read(1, window=window, out_shape=target_shape,
                            resampling=method).astype("float32")
        transform = src.window_transform(window)
    return data, transform, epsg


def fetch_bands(item, bbox, log=lambda m: print(m), progress=None):
    """Loads B02-B08 + the SCL cloud mask, all resampled to 10 m shape.

    progress: optional callback (0..1), reported after each band.
    """
    bands, target_shape, transform, epsg = {}, None, None, None
    total = len(BAND_ASSETS) + 1  # + SCL
    for count, (band, asset) in enumerate(BAND_ASSETS.items(), 1):
        data, transform, epsg = read_band_window(
            item["assets"][asset]["href"], bbox, target_shape)
        if target_shape is None:
            target_shape = data.shape  # reference shape from the 10 m band
        bands[band] = data / 10000.0  # reflectance 0..1
        if progress:
            progress(0.2 + 0.6 * count / total)
    # SCL cloud mask (nearest: never interpolate class codes!)
    bands["SCL"], _, _ = read_band_window(
        item["assets"]["scl"]["href"], bbox, target_shape, nearest=True)
    if progress:
        progress(0.85)
    return bands, transform, epsg


def analyse_s2(bbox, date_from, date_to, max_cloud, mode, log, texts,
               progress=None):
    """Sentinel-2 analysis. Returns (summary, png_path).

    mode: "overview" | "algae" | "turbidity"
    progress: optional callback (0..1) for a progress bar.
    """
    log(texts["status_search"])
    if progress:
        progress(0.05)
    item = find_best_scene(bbox, f"{date_from}T00:00:00Z/{date_to}T23:59:59Z",
                           max_cloud, log)
    if progress:
        progress(0.2)

    log(texts["status_load"])
    bands, _, _ = fetch_bands(item, bbox, log, progress)

    log(texts["status_calc"])
    if progress:
        progress(0.9)
    red, green = bands["B04"], bands["B03"]
    b05, b08 = bands["B05"], bands["B08"]
    eps = 1e-9
    ndwi = (green - b08) / (green + b08 + eps)   # water mask
    ndci = (b05 - red) / (b05 + red + eps)       # algae / chlorophyll
    ndti = (red - green) / (red + green + eps)   # turbidity

    valid = ~np.isin(bands["SCL"], list(SCL_INVALID))
    water = (ndwi > 0.0) & valid

    algae = water & (ndci > 0.05)
    turbid = water & (ndti > 0.05)

    if mode == "algae":
        affected = algae
    elif mode == "turbidity":
        affected = turbid
    else:  # overview
        affected = algae | turbid

    water_px = water.sum()
    if water_px == 0:
        raise RuntimeError("No water detected in the region.")

    share = 100 * affected.sum() / water_px
    if share > 30:
        verdict = texts["verdict_high"]
    elif share > 10:
        verdict = texts["verdict_medium"]
    elif share > 3:
        verdict = texts["verdict_low"]
    else:
        verdict = texts["verdict_ok"]

    summary = (
        f"{texts['water_area']}: {100 * water_px / (valid.sum() or 1):.1f} %\n"
        f"{texts['pollution']}: {share:.1f} %\n"
        f"--> {verdict}"
    )

    # Create the map
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    true_color = np.clip(np.stack([red, green, bands["B02"]], axis=-1) * 3.5, 0, 1)
    true_color[~valid] = 1.0
    axes[0].imshow(true_color)
    axes[0].set_title("True Color (Sentinel-2)")
    axes[0].set_axis_off()

    class_map = np.zeros((*ndwi.shape, 3))
    class_map[water] = (0.1, 0.3, 0.6)
    class_map[affected] = (0.9, 0.3, 0.2)
    class_map[~valid] = (1, 1, 1)
    axes[1].imshow(class_map)
    axes[1].set_title(texts["pollution"])
    axes[1].set_axis_off()
    plt.tight_layout()

    png_path = "map_s2.png"
    plt.savefig(png_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return summary, png_path


if __name__ == "__main__":
    # Standalone test without a GUI
    TEXTS = {
        "status_search": "Searching ...", "status_load": "Loading ...",
        "status_calc": "Computing ...", "water_area": "Water",
        "pollution": "Indicators", "verdict_high": "high",
        "verdict_medium": "medium", "verdict_low": "low",
        "verdict_ok": "ok",
    }
    print(analyse_s2(REGIONS["baltic"], "2026-06-01", "2026-09-30",
                     20, "overview", print, TEXTS))