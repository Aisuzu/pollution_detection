"""
analyse_s1.py – Oil film / dark spot detection with Sentinel-1 radar.

Imported by meer_gui.py, but can also be used standalone.

Background: oil films damp the capillary waves of the sea surface and
appear in radar (VV) as dark, smooth patches. The token-free RTC
collection on AWS covers LAND only, therefore this mode uses the CDSE
Process API (collection sentinel-1-grd).

Login (OAuth2 client credentials, the documented CDSE way):
  1. Cached access token (file, token + expiry only – NEVER secrets)
  2. CDSE_CLIENT_ID / CDSE_CLIENT_SECRET from the environment or .env
  3. Credentials passed in directly (the GUI shows an input dialog when
     nothing is configured or the token has expired)

Create the credentials once for free: dataspace.copernicus.eu account
-> dashboard -> "OAuth Clients". The token is cached locally until it
expires; a 401 from the API invalidates the cache automatically.

Important: this method yields SUSPECT AREAS, not proof – wind-poor
zones, biofilms or freshwater inflows also create dark spots.

Install:
  pip install requests rasterio matplotlib numpy
"""

import json
import os
import time

import requests
import numpy as np
import rasterio

TOKEN_URL = ("https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
             "protocol/openid-connect/token")
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"
CATALOG_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
WIND_MIN_MS = 3.0  # below this the sea is calm -> dark spots unreliable

# Cache for the access token (token + expiry ONLY – never secrets!)
TOKEN_CACHE_FILE = ".cdse_token_cache.json"


class LoginRequired(Exception):
    """No valid token and no credentials available – the GUI shows an
    input dialog so the user can enter Client-ID and Client-Secret."""


# ----------------------------------------------------------------------------
# Token handling (cache -> environment -> given credentials)
# ----------------------------------------------------------------------------

def load_cached_token():
    """Returns a still-valid cached token, or None."""
    try:
        with open(TOKEN_CACHE_FILE, encoding="utf-8") as f:
            cache = json.load(f)
        if cache.get("expiry", 0) > time.time() + 60:
            return cache["token"]
    except Exception:
        pass  # missing/corrupt cache -> fetch a new token
    return None


def save_cached_token(token, expires_in):
    expiry = time.time() + expires_in - 120  # small safety margin
    with open(TOKEN_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"token": token, "expiry": expiry}, f)


def invalidate_cached_token():
    """Called on 401: the cached token is no longer usable."""
    try:
        os.remove(TOKEN_CACHE_FILE)
    except OSError:
        pass


def request_client_credentials_token(client_id, client_secret):
    """Client-credentials grant (the documented CDSE way for OAuth clients).
    Returns and caches the access token."""
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Login at CDSE failed (HTTP {resp.status_code}) "
                           "– check Client-ID and Client-Secret.")
    answer = resp.json()
    save_cached_token(answer["access_token"], answer.get("expires_in", 3600))
    return answer["access_token"]


def get_access_token(credentials=None):
    """Returns a valid access token.

    Order: 1. cache, 2. environment / .env (CDSE_CLIENT_ID,
    CDSE_CLIENT_SECRET), 3. the 'credentials' dict given by the GUI.
    Raises LoginRequired if none are available.
    """
    token = load_cached_token()
    if token:
        return token

    client_id = os.getenv("CDSE_CLIENT_ID")
    client_secret = os.getenv("CDSE_CLIENT_SECRET")
    if client_id and client_secret:
        return request_client_credentials_token(client_id, client_secret)

    if credentials and credentials.get("client_id") and credentials.get("client_secret"):
        return request_client_credentials_token(credentials["client_id"],
                                                credentials["client_secret"])

    raise LoginRequired("No valid token and no credentials configured.")


def save_credentials_to_env(client_id, client_secret, path=".env"):
    """Appends/updates the credentials in a local .env file.

    Only ever called when the user ticks 'save in .env' in the GUI dialog.
    Remind users to keep .env out of version control (.gitignore).
    """
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = [line for line in f.readlines()
                     if not line.startswith(("CDSE_CLIENT_ID",
                                             "CDSE_CLIENT_SECRET"))]
    lines.append(f"CDSE_CLIENT_ID={client_id}\n")
    lines.append(f"CDSE_CLIENT_SECRET={client_secret}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


# ----------------------------------------------------------------------------
# Scene search (catalog, token-free) and wind data
# ----------------------------------------------------------------------------

def latest_s1_scene(bbox, date_from, date_to):
    """Finds the newest Sentinel-1-GRD scene in region/time range via the
    CDSE OData catalog (no token). Returns 'YYYY-MM-DDTHH:MM'."""
    w, s, e, n = bbox
    polygon = f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"
    filter_expr = (
        "Collection/Name eq 'SENTINEL-1' "
        f"and OData.CSC.Intersects(area=geography'SRID=4326;{polygon}') "
        f"and ContentDate/Start ge {date_from}T00:00:00.000Z "
        f"and ContentDate/Start le {date_to}T23:59:59.000Z "
        "and Attributes/OData.CSC.StringAttribute/any("
        "att:att/Name eq 'productType' and "
        "att/OData.CSC.StringAttribute/Value eq 'GRD')"
    )
    resp = requests.get(CATALOG_URL, params={
        "$filter": filter_expr,
        "$orderby": "ContentDate/Start desc",
        "$top": 1,
    }, timeout=30)
    resp.raise_for_status()
    products = resp.json().get("value", [])
    if not products:
        raise RuntimeError("No Sentinel-1 scene found in the time range/region.")
    return products[0]["ContentDate"]["Start"][:16]


def wind_speed(acquisition_time, lat, lon):
    """Wind speed (m/s) at acquisition time via Open-Meteo (free, no key).

    Returns (value_or_None, day). None means: no data available yet
    (e.g. acquisition less than ~5 days ago – ERA5 archive lags behind).
    """
    day = acquisition_time[:10]
    hour = int(acquisition_time[11:13])
    try:
        resp = requests.get(
            "https://archive-api.open-meteo.com/v1/archive",
            params={"latitude": lat, "longitude": lon,
                    "start_date": day, "end_date": day,
                    "hourly": "wind_speed_10m"},
            timeout=30)
        hourly = resp.json().get("hourly", {}).get("wind_speed_10m", [])
        if hour < len(hourly) and hourly[hour] is not None:
            return float(hourly[hour]), day
    except Exception:
        pass
    return None, day


# ----------------------------------------------------------------------------
# Radar data and oil detection
# ----------------------------------------------------------------------------

def fetch_s1_vv(bbox, date_from, date_to):
    """Fetches Sentinel-1 VV radar (dB, orthorectified) via the Process API.

    Gets a token automatically (cache -> .env -> GUI credentials);
    raises LoginRequired if nothing is configured or the token expired.
    """
    token = get_access_token()

    evalscript = """
    //VERSION=3
    function setup() {
      return { input: ["VV", "dataMask"],
               output: { bands: 2, sampleType: "FLOAT32" } };
    }
    function evaluatePixel(s) {
      return [s.VV, s.dataMask];
    }
    """
    width = 1024
    height = round(width * (bbox[3] - bbox[1]) / (bbox[2] - bbox[0]))
    body = {
        "input": {
            "bounds": {"bbox": list(bbox), "properties": {
                "crs": "http://www.opengis.net/def/crs/EPSG/0/4326"}},
            "data": [{
                "dataFilter": {"timeRange": {
                    "from": f"{date_from}T00:00:00Z",
                    "to": f"{date_to}T23:59:59Z"}},
                "processing": {"orthorectify": "true"},
                "type": "sentinel-1-grd",
            }],
        },
        "output": {"width": width, "height": height, "responses": [
            {"identifier": "default", "format": {"type": "image/tiff"}}]},
        "evalscript": evalscript,
    }
    resp = requests.post(
        PROCESS_URL, json=body,
        headers={"Authorization": f"Bearer {token}"}, timeout=120)
    if resp.status_code == 401:
        # Token no longer accepted -> drop the cache, ask for a login
        invalidate_cached_token()
        raise LoginRequired("Token expired – credentials required.")
    if resp.status_code != 200:
        raise RuntimeError(f"CDSE Process API error {resp.status_code}: "
                           f"{resp.text[:300]}")

    with rasterio.MemoryFile(resp.content) as mem:
        with mem.open() as src:
            bands = src.read()
    return bands[0], bands[1] == 1  # VV (dB), validity mask


def oil_analyse(bbox, date_from, date_to, log, texts, progress=None):
    """Dark-spot detection on Sentinel-1 VV.

    1. Threshold on the darkest 5 % of pixels
    2. Noise filter: keep a pixel only if at least 5 of its 8
       neighbours are candidates too (smooth patches instead of
       isolated speckle pixels)
    """
    log(texts["status_search"])
    if progress:
        progress(0.1)
    acquisition = latest_s1_scene(bbox, date_from, date_to)
    lat = (bbox[1] + bbox[3]) / 2
    lon = (bbox[0] + bbox[2]) / 2
    wind, day = wind_speed(acquisition, lat, lon)
    log(f"S1 acquisition: {acquisition}, "
        f"wind: {f'{wind:.1f} m/s' if wind is not None else 'unknown'}")

    log(texts["status_load"])
    if progress:
        progress(0.3)
    vv, valid = fetch_s1_vv(bbox, date_from, date_to)

    log(texts["status_calc"])
    if progress:
        progress(0.85)
    threshold = np.percentile(vv[valid], 5)
    candidates = (vv < threshold) & valid

    neighbours = np.zeros(vv.shape, dtype=np.uint8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                shifted = np.roll(np.roll(candidates, dy, axis=0), dx, axis=1)
                neighbours += shifted.astype(np.uint8)
    patches = candidates & (neighbours >= 5)

    share = 100 * patches.sum() / (valid.sum() or 1)

    # Wind correction: with too little wind the sea is calm on its own and
    # creates the same dark signature as oil -> result unreliable
    if wind is None:
        verdict = f"{texts['verdict_ok']} ({texts['wind_unknown']})"
    elif wind < WIND_MIN_MS:
        verdict = texts["wind_calm"]
    else:
        verdict = (texts["verdict_high"] if share > 1 else texts["verdict_ok"])

    wind_line = (f"{texts['wind']}: {wind:.1f} m/s"
                 if wind is not None else f"{texts['wind']}: -")
    summary = (
        f"{texts['oil_summary']}: {share:.1f} %\n"
        f"VV threshold: {threshold:.1f} (relative, darkest 5 %)\n"
        f"Acquisition: {acquisition}, {wind_line}\n"
        f"--> {verdict}"
    )

    # Map: radar in greyscale + suspect areas in red
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    lo, hi = np.percentile(vv[valid], [2, 98])
    grey = np.clip((vv - lo) / (hi - lo + 1e-9), 0, 1)
    axes[0].imshow(grey, cmap="gray")
    axes[0].set_title("Sentinel-1 VV (radar)")
    axes[0].set_axis_off()

    overlay = np.dstack([grey, grey, grey])
    overlay[patches] = (0.9, 0.2, 0.2)
    axes[1].imshow(overlay)
    axes[1].set_title(texts["oil_summary"])
    axes[1].set_axis_off()
    plt.tight_layout()

    png_path = "map_oil.png"
    plt.savefig(png_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return summary, png_path


if __name__ == "__main__":
    # Standalone test without a GUI: asks for the CDSE credentials
    import getpass
    from analyse_s2 import REGIONS
    TEXTS = {
        "status_load": "Loading radar ...", "status_calc": "Computing ...",
        "status_search": "Searching ...",
        "oil_summary": "Suspect areas", "verdict_high": "Notable",
        "verdict_ok": "Unremarkable",
        "wind": "Wind",
        "wind_calm": "Too little wind – dark spots probably not oil",
        "wind_unknown": "Wind unknown",
    }
    try:
        print(oil_analyse(REGIONS["baltic"], "2026-08-01", "2026-09-30",
                          print, TEXTS))
    except LoginRequired:
        client_id = input("CDSE Client-ID: ")
        client_secret = getpass.getpass("CDSE Client-Secret: ")
        get_access_token({"client_id": client_id, "client_secret": client_secret})
        print(oil_analyse(REGIONS["baltic"], "2026-08-01", "2026-09-30",
                          print, TEXTS))