"""
analyse_s1.py – Oelfilm-/dunkle-Flecken-Detektion mit Sentinel-1 Radar.

Wird von meer_gui.py importiert, kann auch standalone genutzt werden.

Hintergrund: Oelfilme daempfen die Kruemmungswellen der Meeresoberflaeche
und erscheinen im Radar (VV) als dunkle, glatte Flecken. Die token-freie
RTC-Kollektion auf AWS deckt nur LAND ab, deshalb laeuft dieser Modus
ueber die CDSE Process API (Kollektion sentinel-1-grd) – benoetigt also
CDSE_CLIENT_ID und CDSE_CLIENT_SECRET als Umgebungsvariablen (.env).

Wichtig: Das Verfahren liefert VERDACHTSFLAECHEN, keine Beweise – auch
windarme Zonen, Biofilme oder Suesswassereintraege erzeugen dunkle Flecken.

Installation:
  pip install requests rasterio matplotlib numpy
"""

import os

import requests
import numpy as np
import rasterio

TOKEN_URL = ("https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
             "protocol/openid-connect/token")
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"


def hole_s1_vv_cdse(bbox, von, bis):
    """Holt Sentinel-1 VV-Radar (dB, orthorektifiziert) via CDSE Process API."""
    client_id = os.getenv("CDSE_CLIENT_ID")
    client_secret = os.getenv("CDSE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError(
            "Die Oel-Detektion auf See benoetigt Sentinel-1-GRD via CDSE. "
            "Bitte CDSE_CLIENT_ID und CDSE_CLIENT_SECRET setzen "
            "(Umgebungsvariablen oder .env-Datei).")

    token_resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials",
              "client_id": client_id, "client_secret": client_secret},
        timeout=30)
    token_resp.raise_for_status()
    token = token_resp.json()["access_token"]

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
    breite = 1024
    hoehe = round(breite * (bbox[3] - bbox[1]) / (bbox[2] - bbox[0]))
    body = {
        "input": {
            "bounds": {"bbox": list(bbox), "properties": {
                "crs": "http://www.opengis.net/def/crs/EPSG/0/4326"}},
            "data": [{
                "dataFilter": {"timeRange": {
                    "from": f"{von}T00:00:00Z", "to": f"{bis}T23:59:59Z"}},
                "processing": {"orthorectify": "true"},
                "type": "sentinel-1-grd",
            }],
        },
        "output": {"width": breite, "height": hoehe, "responses": [
            {"identifier": "default", "format": {"type": "image/tiff"}}]},
        "evalscript": evalscript,
    }
    resp = requests.post(
        PROCESS_URL, json=body,
        headers={"Authorization": f"Bearer {token}"}, timeout=120)
    if resp.status_code != 200:
        raise RuntimeError(f"CDSE Process API Fehler {resp.status_code}: "
                           f"{resp.text[:300]}")

    with rasterio.MemoryFile(resp.content) as mem:
        with mem.open() as src:
            baender = src.read()
    return baender[0], baender[1] == 1  # VV (dB), Gueltigkeitsmaske


def oel_analyse(bbox, von, bis, log, texts):
    """Dunkle-Flecken-Detektion auf Sentinel-1 VV.

    1. Schwellwert auf die dunkelsten 5 % der Pixel
    2. Rauschfilter: Pixel nur behalten, wenn mindestens 5 der 8
       Nachbarn ebenfalls Kandidaten sind (glatte Flecken statt
       vereinzelter Speckle-Stoerpixel)
    """
    log(texts["status_load"])
    vv, gueltig = hole_s1_vv_cdse(bbox, von, bis)

    log(texts["status_calc"])
    schwelle = np.percentile(vv[gueltig], 5)
    kandidaten = (vv < schwelle) & gueltig

    nachbarn = np.zeros(vv.shape, dtype=np.uint8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                verschoben = np.roll(np.roll(kandidaten, dy, axis=0), dx, axis=1)
                nachbarn += verschoben.astype(np.uint8)
    flecken = kandidaten & (nachbarn >= 5)

    quote = 100 * flecken.sum() / (gueltig.sum() or 1)
    zusammenfassung = (
        f"{texts['oil_summary']}: {quote:.1f} %\n"
        f"VV-Schwelle: {schwelle:.1f} (relativ, dunkelste 5 %)\n"
        f"--> {texts['verdict_high'] if quote > 1 else texts['verdict_ok']}"
    )

    # Karte: Radar grau + Verdachtsflaechen rot
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axen = plt.subplots(1, 2, figsize=(14, 6))
    lo, hi = np.percentile(vv[gueltig], [2, 98])
    grau = np.clip((vv - lo) / (hi - lo + 1e-9), 0, 1)
    axen[0].imshow(grau, cmap="gray")
    axen[0].set_title("Sentinel-1 VV (Radar)")
    axen[0].set_axis_off()

    overlay = np.dstack([grau, grau, grau])
    overlay[flecken] = (0.9, 0.2, 0.2)
    axen[1].imshow(overlay)
    axen[1].set_title(texts["oil_summary"])
    axen[1].set_axis_off()
    plt.tight_layout()

    png_pfad = "karte_oel.png"
    plt.savefig(png_pfad, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return zusammenfassung, png_pfad


if __name__ == "__main__":
    # Standalone-Test ohne GUI (benoetigt CDSE-Credentials)
    from analyse_s2 import REGIONEN
    TEXTS = {
        "status_load": "Lade Radar ...", "status_calc": "Berechne ...",
        "oil_summary": "Verdachtsflaechen", "verdict_high": "Auffaellig",
        "verdict_ok": "Unauffaellig",
    }
    print(oel_analyse(REGIONEN["ostsee"], "2026-08-01", "2026-09-30",
                      print, TEXTS))