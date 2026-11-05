"""
Meer-Verschmutzungs-Detektor – TOKEN-FREIE VARIANTE.
Nutzt die offenen Sentinel-2-L2A COGs auf AWS (Open Data),
durchsuchbar ueber die earth-search STAC API – ganz OHNE Account,
Token oder Credentials.

Erkennt (identisch zur CDSE-Variante):
  - Algenbluete / Chlorophyll-Anomalien -> NDCI
  - Truebung / Schwebstoffe            -> NDTI
  - Wasser-Maske                       -> NDWI
  - Wolkenmaske                        -> SCL-Szenenklassifikation

Vorteile: null Geheimnisse, das Repo kann jeder klonen und starten.
Nachteil: die Banddaten liegen als grosse Kacheln auf AWS – GDAL
streamt aber nur die noetigen Bildfenster-Portionen (windowed read).

Installation:
  pip install requests rasterio matplotlib numpy

Ausgabe: result_tokenfrei.tif + karte_tokenfrei.png + Konsolen-Zusammenfassung
"""

import requests
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds

# ----------------------------------------------------------------------------
# Konfiguration
# ----------------------------------------------------------------------------

# Interessengebiet (WGS84): Westen, Sueden, Osten, Norden
BBOX = [9.83, 54.40, 9.95, 54.50]          # Ostsee / Eckernfoerde
# BBOX = [8.05, 53.85, 8.25, 53.95]       # Nordsee

ZEITRAUM = "2026-06-01T00:00:00Z/2026-09-30T23:59:59Z"  # von/bis (STAC-Format)
MAX_WOLKENDECKE = 20        # Prozent (fuer die Szenen-Suche)

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
BAND_ASSETS = {             # STAC-Asset-Name -> Sentinel-2-Band
    "B02": "blue",
    "B03": "green",
    "B04": "red",
    "B05": "rededge1",
    "B08": "nir",
}
# SCL-Szenenklassen, die als unbrauchbar gelten:
# 3=Wolkenschatten, 8=Wolkig, 9=Hoch bewoelkt, 10=Zirrus
SCL_UNGUELTIG = {3, 8, 9, 10}


# ----------------------------------------------------------------------------
# STAC-Suche (kein Token noetig)
# ----------------------------------------------------------------------------

def suche_besteszene(bbox, zeitraum, max_wolke=20):
    """Sucht in earth-search die Sentinel-2-L2A-Szene mit den wenigsten Wolken."""
    w, s, o, n = bbox
    body = {
        "collections": ["sentinel-2-l2a"],
        "intersects": {
            "type": "Polygon",
            "coordinates": [[
                [w, s], [o, s], [o, n], [w, n], [w, s]
            ]],
        },
        "datetime": zeitraum,
        "query": {"eo:cloud_cover": {"lt": max_wolke}},
        "limit": 100,
        "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
    }
    resp = requests.post(STAC_URL, json=body, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"STAC-Suche fehlgeschlagen ({resp.status_code}): {resp.text[:300]}")
    items = resp.json().get("features", [])
    if not items:
        raise RuntimeError("Keine Szene gefunden: Zeitraum, BBox oder MAX_WOLKENDECKE anpassen.")
    # Sicherheitshalber selbst nach Wolken sortieren
    best = min(items, key=lambda it: it["properties"].get("eo:cloud_cover", 100))
    wolken = best["properties"].get("eo:cloud_cover", "?")
    print(f"STAC: {len(items)} Szenen gefunden, beste: {best['id'][:40]}... "
          f"({best['properties'].get('datetime', '')[:10]}, {wolken} % Wolken)")
    return best


# ----------------------------------------------------------------------------
# Banddaten per COG-Streaming lesen
# ----------------------------------------------------------------------------

def lese_bandfenster(href, bbox, zielform=None, interpolation="bilinear"):
    """Oeffnet ein COG remote (GDAL /vsicurl/) und liest nur das AOI-Fenster.

    GDAL laedt dabei ausschliesslich die benoetigten Bildbereiche,
    nicht die ganze 100x100-km-Kachel.
    """
    from rasterio.enums import Resampling
    methode = Resampling.bilinear if interpolation == "bilinear" else Resampling.nearest
    with rasterio.open(f"/vsicurl/{href}") as src:
        epsg = src.crs.to_epsg()
        # BBox von WGS84 ins Kachel-CRS (i.d.R. UTM) umrechnen
        # Rueckgabe-Reihenfolge: (links, unten, rechts, oben)
        l, b, r, t = transform_bounds("EPSG:4326", src.crs,
                                       bbox[0], bbox[1], bbox[2], bbox[3],
                                       densify_pts=21)
        fenster = from_bounds(l, b, r, t, transform=src.transform)
        if zielform is None:
            daten = src.read(1, window=fenster).astype("float32")
        else:
            daten = src.read(1, window=fenster, out_shape=zielform,
                             resampling=methode).astype("float32")
        transform = src.window_transform(fenster)
    return daten, transform, epsg


def hole_baender(item, bbox):
    """Laedt alle noetigen Baender + SCL-Wolkenmaske fuer das AOI.

    Das erste Band (B02, 10 m) legt die Zielform fest; alle anderen
    Baelde werden darauf resampelt. SCL nutzt nearest (Klassencodes!).
    """
    baender = {}
    zielform = None
    transform = None
    epsg = None
    for band, asset in BAND_ASSETS.items():
        href = item["assets"][asset]["href"]
        daten, transform, epsg = lese_bandfenster(href, bbox, zielform)
        if zielform is None:
            zielform = daten.shape   # Referenzform aus dem 10-m-Band
        baender[band] = daten / 10000.0  # Reflexion 0..1
    # SCL fuer Wolkenmaske (nearest, keine Interpolation von Klassencodes)
    scl_href = item["assets"]["scl"]["href"]
    baender["SCL"], _, _ = lese_bandfenster(scl_href, bbox, zielform,
                                            interpolation="nearest")
    return baender, transform, epsg


# ----------------------------------------------------------------------------
# Indizes, Klassifikation und Ausgabe
# ----------------------------------------------------------------------------

def klassifiziere(ndwi, ndci, ndti, gueltig):
    """0=Land, 1=klares Wasser, 2=Truebung, 3=Algen, 4=stark belastet."""
    karte = np.zeros(ndwi.shape, dtype=np.uint8)
    wasser = (ndwi > 0.0) & gueltig
    karte[wasser] = 1
    karte[wasser & (ndti > 0.05)] = 2
    karte[wasser & (ndci > 0.05) & ~(ndti > 0.05)] = 3
    karte[wasser & (ndci > 0.05) & (ndti > 0.05)] = 4
    return karte


KLASSEN = {
    0: ("Land", (0.55, 0.5, 0.45)),
    1: ("Klares Wasser", (0.1, 0.3, 0.6)),
    2: ("Truebung / Schwebstoffe", (0.85, 0.7, 0.3)),
    3: ("Algenbluete (Verdaechtig)", (0.4, 0.75, 0.3)),
    4: ("Stark belastet", (0.85, 0.2, 0.2)),
}


def ausgabe(baender, transform, epsg):
    red, green, blue = baender["B04"], baender["B03"], baender["B02"]
    b05, b08 = baender["B05"], baender["B08"]
    eps = 1e-9

    ndwi = (green - b08) / (green + b08 + eps)   # Wasser-Maske
    ndci = (b05 - red) / (b05 + red + eps)       # Algen/Chlorophyll
    ndti = (red - green) / (red + green + eps)    # Truebung

    # Wolkenmaske aus SCL
    wolke = np.isin(baender["SCL"], list(SCL_UNGUELTIG))
    gueltig = ~wolke

    karte = klassifiziere(ndwi, ndci, ndti, gueltig)

    # GeoTIFF speichern
    hoehe, breite = red.shape
    profil = {"driver": "GTiff", "height": hoehe, "width": breite,
              "count": 6, "dtype": "float32",
              "crs": f"EPSG:{epsg}", "transform": transform}
    with rasterio.open("result_tokenfrei.tif", "w", **profil) as dst:
        for i, b in enumerate([red, green, blue, ndwi, ndci, ndti], 1):
            dst.write(b.astype("float32"), i)

    gesamt = gueltig.sum() or 1
    print("\n=== Zusammenfassung ===")
    for idx, (name, _) in KLASSEN.items():
        anteil = 100 * ((karte == idx) & gueltig).sum() / gesamt
        print(f"{name:28s}: {anteil:5.1f} %")

    wasser_px = ((karte >= 1) & gueltig).sum()
    if wasser_px == 0:
        print("Kein Wasser erkannt (BBox/Zeitraum/Wolken pruefen).")
        return

    quote = 100 * (((karte >= 2) & gueltig).sum()) / wasser_px
    if quote > 30:
        urteil = "STARKE VERSCHMUTZUNG im Wasserbereich erkannt"
    elif quote > 10:
        urteil = "Erhoehte Verschmutzungsanzeichen erkannt"
    elif quote > 3:
        urteil = "Leichte lokale Anomalien"
    else:
        urteil = "Wasser erscheint weitgehend unauffaellig"
    print(f"\n--> {urteil} ({quote:.1f} % des Wassers mit Anomalie-Index)")

    # Plot
    import matplotlib.pyplot as plt
    fig, axen = plt.subplots(2, 2, figsize=(14, 12))

    tc = np.clip(np.stack([red, green, blue], axis=-1) * 3.5, 0, 1)
    tc[~gueltig] = 1.0  # Wolken weiss darstellen
    axen[0, 0].imshow(tc)
    axen[0, 0].set_title("True Color (AWS Sentinel-2 L2A)")

    rgb = np.zeros((*karte.shape, 3))
    for idx, (_, farbe) in KLASSEN.items():
        rgb[karte == idx] = farbe
    axen[0, 1].imshow(rgb)
    axen[0, 1].set_title("Verschmutzungsklassen")

    im2 = axen[1, 0].imshow(np.where(gueltig, ndci, np.nan), cmap="RdYlGn_r", vmin=-0.2, vmax=0.4)
    axen[1, 0].set_title("NDCI (Algen/Chlorophyll)")
    plt.colorbar(im2, ax=axen[1, 0], fraction=0.046)

    im3 = axen[1, 1].imshow(np.where(gueltig, ndti, np.nan), cmap="viridis", vmin=-0.2, vmax=0.4)
    axen[1, 1].set_title("NDTI (Truebung)")
    plt.colorbar(im3, ax=axen[1, 1], fraction=0.046)

    for a in axen.flat:
        a.set_axis_off()

    handles = [plt.Rectangle((0, 0), 1, 1, color=f) for _, f in KLASSEN.values()]
    fig.legend(handles, [n for n, _ in KLASSEN.values()],
               loc="lower center", ncol=5, frameon=False)
    plt.tight_layout(rect=[0, 0.04, 1, 1])
    plt.savefig("karte_tokenfrei.png", dpi=150, bbox_inches="tight")
    print("\nGespeichert: result_tokenfrei.tif und karte_tokenfrei.png")


def main():
    print("Suche beste Szene (earth-search STAC, kein Login noetig) ...")
    item = suche_besteszene(BBOX, ZEITRAUM, MAX_WOLKENDECKE)

    print("Lese Bandfenster aus den COGs auf AWS ...")
    baender, transform, epsg = hole_baender(item, BBOX)

    ausgabe(baender, transform, epsg)


if __name__ == "__main__":
    main()