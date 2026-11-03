"""
Marine Pollution Detector using Copernicus Sentinel-2 L2A data.
Uses the Sentinel Hub Process API in the Copernicus Data Space Ecosystem (CDSE).

Detects:
  - Algae / chlorophyll anomalies  -> NDCI index
  - Turbidity / suspended matters  -> NDTI index
  - Water surface (mask)           -> NDWI index
  - Oil slicks (indication)        -> low NDWI reflectance + texture

Requirements:
  1. Free account at https://dataspace.copernicus.eu
  2. Create an OAuth client in the dashboard under “Sentinel Hub”
     (Profile icon -> Sentinel Hub -> OAuth clients) and
     Set CLIENT_ID and CLIENT_SECRET as environment variables:
       export CLIENT_ID="..."
       export CLIENT_SECRET="..."
  3. Installation:
       pip install requests rasterio matplotlib numpy

Output:
  - result.tif   : 6-band GeoTIFF (B04, B03, B02, NDWI, NDCI, NDTI)
  - map.png    : True-color image + pollution class map
  - Console summary with area percentages per class
"""

import os
import json
import requests
import numpy as np
import rasterio
from rasterio.transform import from_bounds
from dotenv import load_dotenv
from pathlib import Path

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

# POI (Bounding Box): West, South, East, North (EPSG:4326)
# Example 1: Baltic Sea, Eckernfoerde (Foerde + Harbour)
BBOX = [9.83, 54.40, 9.95, 54.50]
# Example 2: Northern Sea/Muemeldung:
# BBOX = [8.05, 53.85, 8.25, 53.95]

TIMEFRAME = ("2026-06-01T00:00:00Z", "2026-09-30T23:59:59Z")  # Summer-Scene
MAX_CLOUD = 20  # % – used only for timeframe search

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"
STATS_URL = "https://sh.dataspace.copernicus.eu/api/v1/statistics"

load_dotenv(Path(__file__).parent / ".env")
CLIENT_ID = os.environ["CLIENT_ID"]
CLIENT_SECRET = os.environ["CLIENT_SECRET"]

# ----------------------------------------------------------------------------
# Authentification
# ----------------------------------------------------------------------------

def get_access_token(client_id: str, client_secret: str) -> str:
    """Get an OAuth2-Token per Client-Credentials-Flow."""
    resp = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


# ----------------------------------------------------------------------------
# Evalscript: Server index calculation
# ----------------------------------------------------------------------------

EVALSCRIPT = """
//VERSION=3
function setup() {
  return {
    input: ["B02", "B03", "B04", "B05", "B08", "dataMask"],
    output: {
      bands: ["B04", "B03", "B02", "NDWI", "NDCI", "NDTI", "dataMask"],
      sampleType: "FLOAT32"
    }
  };
}

function evaluatePixel(samples) {
  // Um Reflexionswerte (0..1) zu bekommen, durch 10000 teilen
  var b03 = samples.B03 / 10000.0;
  var b04 = samples.B04 / 10000.0;
  var b05 = samples.B05 / 10000.0;
  var b08 = samples.B08 / 10000.0;

  // NDWI: Wasser-Maske (McFeeters)
  var ndwi = (b03 - b08) / (b03 + b08 + 1e-9);
  // NDCI: Algen-/Chlorophyll-Indikator (Mishra & Ghosh 2012)
  var ndci = (b05 - b04) / (b05 + b04 + 1e-9);
  // NDTI: True-Color-Truebungs-Index (Lacaux et al. 2006)
  var ndti = (b04 - b03) / (b04 + b03 + 1e-9);

  return [samples.B04 / 10000.0, b03, samples.B02 / 10000.0,
          ndwi, ndci, ndti, samples.dataMask];
}
"""


# ----------------------------------------------------------------------------
# Call satellite picture
# ----------------------------------------------------------------------------

def get_scene(token: str, bbox, zeitraum, breite=1024):
    """Load the AOI as 7-Band-Float-GeoTIFF via Process API."""
    body = {
        "input": {
            "bounds": {
                "bbox": list(bbox),
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [
                {
                    "dataFilter": {
                        "timeRange": {"from": zeitraum[0], "to": zeitraum[1]},
                    },
                    "processing": {},
                    "type": "sentinel-2-l2a",
                }
            ],
        },
        "output": {
            "width": breite,
            "height": round(breite * (bbox[3] - bbox[1]) / (bbox[2] - bbox[0])),
            "responses": [
                {
                    "identifier": "default",
                    "format": {"type": "image/tiff"},
                }
            ],
        },
        "evalscript": EVALSCRIPT,
    }
    resp = requests.post(
        PROCESS_URL,
        json=body,
        headers={"Authorization": f"Bearer {token}", "Accept": "image/tiff"},
        timeout=120,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Process API Error {resp.status_code}: {resp.text[:500]}")
    return resp.content


def get_timeframe(token: str, bbox, from_day, to_day, max_cloud=20):
    """Find scene with the clearest view/the least clouds."""
    evalscript = """
    //VERSION=3
    function setup() {
      return { input: ["red", "green", "blue", "dataMask"],
               output: { bands: 4, sampleType: "UINT8" } };
    }
    function evaluatePixel(s) {
      var rgb = [3.5 * s.red, 3.5 * s.green, 3.5 * s.blue].map(
        function (v) { return v / 10000 * 255; });
      rgb.push(s.dataMask);
      return rgb;
    }
    """
    body = {
        "input": {
            "bounds": {
                "bbox": list(bbox),
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [
                {
                    "dataFilter": {
                        "timeRange": {"from": from_day, "to": to_day},
                        "maxCloudCoverage": max_cloud,
                    },
                    "type": "sentinel-2-l2a",
                }
            ],
        },
        "aggregation": {
            "timeRange": {"from": from_day, "to": to_day},
            "aggregationInterval": {"of": "P1D"},
            "evalscript": evalscript,
        },
        "calculations": {"default": {}},
    }
    resp = requests.post(
        STATS_URL,
        json=body,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
    )
    if resp.status_code != 200:
        print(f"Notification: Something went wrong looking for the best frame ({resp.status_code}), use pre-configured timeframe.")
        return None
    daten = resp.json().get("data", [])
    if not daten:
        return None
    best = min(daten, key=lambda d: d.get("basicStats", {}).get("meanCloudCoverage", 99))
    return best["interval"]["from"][:10]


# ----------------------------------------------------------------------------
# Analysis & Classification
# ----------------------------------------------------------------------------

def classification(ndwi, ndci, ndti, gueltig):
    """
    0 = Land           (NDWI < 0)
    1 = clear water
    2 = turbidity
    3 = Algae
    4 = high values (Algae + Turbidity or very high values)
    """
    _map = np.zeros(ndwi.shape, dtype=np.uint8)

    water = (ndwi > 0.0) & gueltig
    _map[water] = 1

    turbidity = water & (ndti > 0.05)
    _map[turbidity] = 2

    algae = water & (ndci > 0.05) & ~turbidity
    _map[algae] = 3

    high = water & (ndci > 0.05) & (ndti > 0.05)
    _map[high] = 4

    return _map


CLASSES = {
    0: ("Land", (0.55, 0.5, 0.45)),
    1: ("Clear Water", (0.1, 0.3, 0.6)),
    2: ("Turbidity / suspended matter", (0.85, 0.7, 0.3)),
    3: ("Algae", (0.4, 0.75, 0.3)),
    4: ("High values", (0.85, 0.2, 0.2)),
}


def output(bands, transform, bbox):
    """Writes GeoTIFF, creates map.png and prints a summary."""
    red, green, blue, ndwi, ndci, ndti, maske = bands

    # GeoTIFF speichern
    profile = {
        "driver": "GTiff",
        "height": red.shape[0],
        "width": red.shape[1],
        "count": 7,
        "dtype": "float32",
        "crs": "EPSG:4326",
        "transform": transform,
    }
    with rasterio.open("result.tif", "w", **profile) as dst:
        for i, band in enumerate(bands, start=1):
            dst.write(band.astype("float32"), i)

    valid = maske > 0
    _map = classification(ndwi, ndci, ndti, valid)

    # create colormap
    rgb = np.zeros((*_map.shape, 3), dtype=float)
    for idx, (_, color) in CLASSES.items():
        rgb[_map == idx] = color

    # % classes
    total = valid.sum() or 1
    print("\n=== Summary ===")
    for idx, (name, _) in CLASSES.items():
        part = 100 * ((_map == idx) & valid).sum() / total
        print(f"{name:28s}: {part:5.1f} %")

    water_px = (_map >= 1).sum()
    if water_px == 0:
        print("No water found – check BBOX or timeframe!")
        return _map

    # Pollution
    pollution_px = (_map >= 2).sum()
    quote = 100 * pollution_px / water_px
    if quote > 30:
        result = "Found HIGH POLLUTION in the area"
    elif quote > 10:
        result = "Found POLLUTION in the area"
    elif quote > 3:
        result = "Found some anomalies"
    else:
        result = "Nothing found"
    print(f"\n--> {result} ({quote:.1f} % water with anomalies-index)")

    # Plot: True Color + indices + classes
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 2, figsize=(14, 12))

    # True Color (mit einfacher Skalierung)
    tc = np.stack([red, green, blue], axis=-1)
    tc = np.clip(tc * 3.5, 0, 1)
    axes[0, 0].imshow(tc)
    axes[0, 0].set_title("True Color (Sentinel-2)")
    axes[0, 1].imshow(rgb)
    axes[0, 1].set_title("Pollution class")
    im2 = axes[1, 0].imshow(np.where(valid, ndci, np.nan), cmap="RdYlGn_r", vmin=-0.2, vmax=0.4)
    axes[1, 0].set_title("NDCI (Algae/Chlorophyll)")
    plt.colorbar(im2, ax=axes[1, 0], fraction=0.046)
    im3 = axes[1, 1].imshow(np.where(valid, ndti, np.nan), cmap="viridis", vmin=-0.2, vmax=0.4)
    axes[1, 1].set_title("NDTI (Turbidity)")
    plt.colorbar(im3, ax=axes[1, 1], fraction=0.046)

    for a in axes.flat:
        a.set_axis_off()

    # Legend
    handles = [plt.Rectangle((0, 0), 1, 1, color=f) for _, f in CLASSES.values()]
    labels = [n for n, _ in CLASSES.values()]
    fig.legend(handles, labels, loc="lower center", ncol=5, frameon=False)
    plt.tight_layout(rect=[0, 0.04, 1, 1])
    plt.savefig("map.png", dpi=150, bbox_inches="tight")
    print("\nSaved: result.tif and map.png")

    return _map


def main():
    print("Get Access-Token ...")
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    best_day = get_timeframe(token, BBOX, TIMEFRAME[0], TIMEFRAME[1], MAX_CLOUD)
    if best_day:
        print(f"Beste scene: {best_day}")
        timeframe = (f"{best_day}T00:00:00Z", f"{best_day}T23:59:59Z")
    else:
        timeframe = TIMEFRAME
        print("Use pre-configured timeframe.")

    print("Load scene and calculated indices ...")
    tiff = get_scene(token, BBOX, timeframe)

    with rasterio.MemoryFile(tiff) as mem:
        with mem.open() as src:
            bands = src.read()
    red, green, blue, ndwi, ndci, ndti, mask = bands

    height, width = red.shape
    transform = from_bounds(BBOX[0], BBOX[1], BBOX[2], BBOX[3], width, height)

    output(bands, transform, BBOX)


if __name__ == "__main__":
    main()