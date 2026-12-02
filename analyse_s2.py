"""
analyse_s2.py – Sentinel-2 L2A Analysen (token-frei, AWS STAC).

Wird von meer_gui.py importiert, kann aber auch standalone
genutzt werden (siehe Beispiel unten).

Analysen:
  - overview : Gesamtuebersicht (NDCI + NDTI)
  - algae    : Algenbluete (NDCI)
  - turbidity: Truebung / Schwebstoffe (NDTI)

Installation:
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
SCL_UNGUELTIG = {3, 8, 9, 10}

# Gebiets-Presets (W, S, O, N – koennen vom GUI genutzt werden)
REGIONEN = {
    "ostsee": [9.83, 54.40, 9.95, 54.50],
    "nordsee": [8.05, 53.85, 8.25, 53.95],
}


def suche_besteszene(bbox, zeitraum, max_wolke, log=lambda m: print(m)):
    """Sucht in earth-search die Sentinel-2-Szene mit den wenigsten Wolken."""
    w, s, o, n = bbox
    body = {
        "collections": ["sentinel-2-l2a"],
        "intersects": {"type": "Polygon", "coordinates":
                       [[[w, s], [o, s], [o, n], [w, n], [w, s]]]},
        "datetime": zeitraum,
        "query": {"eo:cloud_cover": {"lt": max_wolke}},
        "limit": 100,
    }
    resp = requests.post(STAC_URL, json=body, timeout=60)
    resp.raise_for_status()
    items = resp.json().get("features", [])
    if not items:
        raise RuntimeError("Keine Sentinel-2-Szene gefunden "
                           "(Zeitraum/Wolken anpassen).")
    best = min(items, key=lambda it: it["properties"].get("eo:cloud_cover", 100))
    log(f"S2: {len(items)} Szenen, beste: "
        f"{best['properties'].get('datetime', '')[:10]} "
        f"({best['properties'].get('eo:cloud_cover', '?')} % Wolken)")
    return best


def lese_bandfenster(href, bbox, zielform=None, nearest=False):
    """Oeffnet ein COG remote (/vsicurl/) und liest nur das AOI-Fenster.

    zielform: (hoehe, breite) – resampelt Baelde mit anderer
    Aufloesung (Sentinel-2: 10 m vs. 20 m) auf eine gemeinsame Form.
    """
    methode = Resampling.nearest if nearest else Resampling.bilinear
    with rasterio.open(f"/vsicurl/{href}") as src:
        epsg = src.crs.to_epsg()
        l, b_, r, u_ = transform_bounds("EPSG:4326", src.crs,
                                       bbox[0], bbox[1], bbox[2], bbox[3])
        fenster = from_bounds(l, b_, r, u_, transform=src.transform)
        if zielform is None:
            daten = src.read(1, window=fenster).astype("float32")
        else:
            daten = src.read(1, window=fenster, out_shape=zielform,
                             resampling=methode).astype("float32")
        transform = src.window_transform(fenster)
    return daten, transform, epsg


def hole_baender(item, bbox, log=lambda m: print(m), fortschritt=None):
    """Laedt B02-B08 + SCL-Wolkenmaske, alles auf 10-m-Form resampelt.

    fortschritt: optionaler Callback (0..1), meldet den Stand je Band.
    """
    baender, zielform, transform, epsg = {}, None, None, None
    gesamt = len(BAND_ASSETS) + 1  # + SCL
    for nr, (band, asset) in enumerate(BAND_ASSETS.items(), 1):
        daten, transform, epsg = lese_bandfenster(
            item["assets"][asset]["href"], bbox, zielform)
        if zielform is None:
            zielform = daten.shape  # Referenzform aus dem 10-m-Band
        baender[band] = daten / 10000.0
        if fortschritt:
            fortschritt(0.2 + 0.6 * nr / gesamt)
    baender["SCL"], _, _ = lese_bandfenster(
        item["assets"]["scl"]["href"], bbox, zielform, nearest=True)
    if fortschritt:
        fortschritt(0.85)
    return baender, transform, epsg


def analysiere_s2(bbox, von, bis, wolke, modus, log, texts, fortschritt=None):
    """Sentinel-2-Analyse. Liefert (zusammenfassung, png_pfad).

    modus: "overview" | "algae" | "turbidity"
    fortschritt: optionaler Callback (0..1) fuer einen Fortschrittsbalken.
    """
    log(texts["status_search"])
    if fortschritt:
        fortschritt(0.05)
    item = suche_besteszene(bbox, f"{von}T00:00:00Z/{bis}T23:59:59Z",
                            wolke, log)
    if fortschritt:
        fortschritt(0.2)

    log(texts["status_load"])
    baender, _, _ = hole_baender(item, bbox, log, fortschritt)

    log(texts["status_calc"])
    if fortschritt:
        fortschritt(0.9)
    rot, gruen = baender["B04"], baender["B03"]
    b05, b08 = baender["B05"], baender["B08"]
    eps = 1e-9
    ndwi = (gruen - b08) / (gruen + b08 + eps)   # Wasser-Maske
    ndci = (b05 - rot) / (b05 + rot + eps)       # Algen/Chlorophyll
    ndti = (rot - gruen) / (rot + gruen + eps)    # Truebung

    gueltig = ~np.isin(baender["SCL"], list(SCL_UNGUELTIG))
    wasser = (ndwi > 0.0) & gueltig

    algen = wasser & (ndci > 0.05)
    truebung = wasser & (ndti > 0.05)

    if modus == "algae":
        betroffen = algen
    elif modus == "turbidity":
        betroffen = truebung
    else:  # overview
        betroffen = algen | truebung

    wasser_px = wasser.sum()
    if wasser_px == 0:
        raise RuntimeError("Kein Wasser im Gebiet erkannt.")

    quote = 100 * betroffen.sum() / wasser_px
    if quote > 30:
        urteil = texts["verdict_high"]
    elif quote > 10:
        urteil = texts["verdict_medium"]
    elif quote > 3:
        urteil = texts["verdict_low"]
    else:
        urteil = texts["verdict_ok"]

    zusammenfassung = (
        f"{texts['water_area']}: {100 * wasser_px / (gueltig.sum() or 1):.1f} %\n"
        f"{texts['pollution']}: {quote:.1f} %\n"
        f"--> {urteil}"
    )

    # Karte erzeugen
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axen = plt.subplots(1, 2, figsize=(14, 6))
    tc = np.clip(np.stack([rot, gruen, baender["B02"]], axis=-1) * 3.5, 0, 1)
    tc[~gueltig] = 1.0
    axen[0].imshow(tc)
    axen[0].set_title("True Color (Sentinel-2)")
    axen[0].set_axis_off()

    karte = np.zeros((*ndwi.shape, 3))
    karte[wasser] = (0.1, 0.3, 0.6)
    karte[betroffen] = (0.9, 0.3, 0.2)
    karte[~gueltig] = (1, 1, 1)
    axen[1].imshow(karte)
    axen[1].set_title(texts["pollution"])
    axen[1].set_axis_off()
    plt.tight_layout()

    png_pfad = "karte_s2.png"
    plt.savefig(png_pfad, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return zusammenfassung, png_pfad


if __name__ == "__main__":
    # Standalone-Test ohne GUI
    TEXTS = {
        "status_search": "Suche ...", "status_load": "Lade ...",
        "status_calc": "Berechne ...", "water_area": "Wasser",
        "pollution": "Indikatoren", "verdict_high": "stark",
        "verdict_medium": "mittel", "verdict_low": "leicht",
        "verdict_ok": "ok",
    }
    print(analysiere_s2(REGIONEN["ostsee"], "2026-06-01", "2026-09-30",
                        20, "overview", print, TEXTS))