"""
analyse_s1.py – Oelfilm-/dunkle-Flecken-Detektion mit Sentinel-1 Radar.

Wird von meer_gui.py importiert, kann auch standalone genutzt werden.

Hintergrund: Oelfilme daempfen die Kruemmungswellen der Meeresoberflaeche
und erscheinen im Radar (VV) als dunkle, glatte Flecken. Die token-freie
RTC-Kollektion auf AWS deckt nur LAND ab, deshalb laeuft dieser Modus
ueber die CDSE Process API (Kollektion sentinel-1-grd). Die Anmeldung
erfolgt per OAuth2-Passwort-Flow: hole_token() nimmt CDSE-Benutzername
und Passwort (inkl. optionalem 2FA-Code), cacht den Access-Token lokal
(ablaufbasiert, NIE die Passwoerter) und wirft LoginNoetig, wenn sich
der User anmelden muss (das GUI zeigt daraufhin einen Anmeldedialog).

Wichtig: Das Verfahren liefert VERDACHTSFLAECHEN, keine Beweise – auch
windarme Zonen, Biofilme oder Suesswassereintraege erzeugen dunkle Flecken.

Installation:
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
KATALOG_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
WIND_MIN_MS = 3.0  # darunter ist die See glatt -> dunkle Flecken unzuverlaessig

# Cache fuer den Access-Token (NUR Token + Ablaufzeit – keine Passwoerter!)
TOKEN_CACHE_DATEI = ".meer_token_cache.json"


class LoginNoetig(Exception):
    """Wird geworfen, wenn kein gueltiger Token vorliegt und sich
    der User (neu) anmelden muss – das GUI zeigt daraufhin den Dialog."""


def hole_token(login_daten=None):
    """Access-Token holen: 1. aus dem Cache, 2. per Passwort-Flow.

    login_daten: {"benutzer": ..., "passwort": ..., "totp": ... oder None}
    Ohne login_daten und ohne gueltigen Cache wird LoginNoetig geworfen.
    """
    # 1. Gueltigen Token aus dem Cache lesen
    if os.path.exists(TOKEN_CACHE_DATEI):
        try:
            with open(TOKEN_CACHE_DATEI, encoding="utf-8") as f:
                cache = json.load(f)
            if cache.get("ablauf", 0) > time.time() + 60:
                return cache["token"]
        except Exception:
            pass  # defekter Cache -> neu anmelden

    # 2. Passwort-Flow (client_id=cdse-public, offizieller CDSE-Weg)
    if not login_daten:
        raise LoginNoetig("Kein gueltiger Token – Anmeldung noetig.")
    daten = {
        "grant_type": "password",
        "client_id": "cdse-public",
        "username": login_daten["benutzer"],
        "password": login_daten["passwort"],
    }
    if login_daten.get("totp"):
        daten["totp"] = login_daten["totp"]
    resp = requests.post(TOKEN_URL, data=daten, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError("Anmeldung bei CDSE fehlgeschlagen "
                           f"(HTTP {resp.status_code}) – Benutzername, "
                           "Passwort und 2FA-Code pruefen.")
    antwort = resp.json()
    token = antwort["access_token"]
    ablauf = time.time() + antwort.get("expires_in", 3600) - 120
    with open(TOKEN_CACHE_DATEI, "w", encoding="utf-8") as f:
        json.dump({"token": token, "ablauf": ablauf}, f)
    return token


def neueste_s1_szene(bbox, von, bis):
    """Findet die neueste Sentinel-1-GRD-Szene im Gebiet/Zeitraum
    per CDSE-OData-Katalog (ohne Token). Liefert 'JJJJ-MM-TTTHH:MM'."""
    w, s, o, n = bbox
    polygon = f"POLYGON(({w} {s},{o} {s},{o} {n},{w} {n},{w} {s}))"
    filter_ausdruck = (
        "Collection/Name eq 'SENTINEL-1' "
        f"and OData.CSC.Intersects(area=geography'SRID=4326;{polygon}') "
        f"and ContentDate/Start ge {von}T00:00:00.000Z "
        f"and ContentDate/Start le {bis}T23:59:59.000Z "
        "and Attributes/OData.CSC.StringAttribute/any("
        "att:att/Name eq 'productType' and "
        "att/OData.CSC.StringAttribute/Value eq 'GRD')"
    )
    resp = requests.get(KATALOG_URL, params={
        "$filter": filter_ausdruck,
        "$orderby": "ContentDate/Start desc",
        "$top": 1,
    }, timeout=30)
    resp.raise_for_status()
    produkte = resp.json().get("value", [])
    if not produkte:
        raise RuntimeError("Keine Sentinel-1-Szene im Zeitraum/Gebiet gefunden.")
    return produkte[0]["ContentDate"]["Start"][:16]


def wind_geschwindigkeit(aufnahme_zeit, lat, lon):
    """Windgeschwindigkeit (m/s) zur Aufnahmezeit via Open-Meteo (frei, ohne Key).

    Liefert (wert_oder_None, tag). None heisst: keine Daten verfuegbar
    (z. B. Aufnahme weniger als ~5 Tage zurueck – ERA5-Archiv hat Verzoegerung).
    """
    tag = aufnahme_zeit[:10]
    stunde = int(aufnahme_zeit[11:13])
    try:
        resp = requests.get(
            "https://archive-api.open-meteo.com/v1/archive",
            params={"latitude": lat, "longitude": lon,
                    "start_date": tag, "end_date": tag,
                    "hourly": "wind_speed_10m"},
            timeout=30)
        stunden = resp.json().get("hourly", {}).get("wind_speed_10m", [])
        if stunde < len(stunden) and stunden[stunde] is not None:
            return float(stunden[stunde]), tag
    except Exception:
        pass
    return None, tag


def hole_s1_vv_cdse(bbox, von, bis):
    """Holt Sentinel-1 VV-Radar (dB, orthorektifiziert) via CDSE Process API.

    Meldet sich bei Bedarf selbst an (Passwort-Flow via hole_token);
    ohne Anmeldedaten wirft hole_token LoginNoetig.
    """
    token = hole_token()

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


def oel_analyse(bbox, von, bis, log, texts, fortschritt=None):
    """Dunkle-Flecken-Detektion auf Sentinel-1 VV.

    1. Schwellwert auf die dunkelsten 5 % der Pixel
    2. Rauschfilter: Pixel nur behalten, wenn mindestens 5 der 8
       Nachbarn ebenfalls Kandidaten sind (glatte Flecken statt
       vereinzelter Speckle-Stoerpixel)
    """
    log(texts["status_search"])
    if fortschritt:
        fortschritt(0.1)
    aufnahme = neueste_s1_szene(bbox, von, bis)
    lat = (bbox[1] + bbox[3]) / 2
    lon = (bbox[0] + bbox[2]) / 2
    wind, tag = wind_geschwindigkeit(aufnahme, lat, lon)
    log(f"S1-Aufnahme: {aufnahme}, "
        f"Wind: {f'{wind:.1f} m/s' if wind is not None else 'unbekannt'}")

    log(texts["status_load"])
    if fortschritt:
        fortschritt(0.3)
    vv, gueltig = hole_s1_vv_cdse(bbox, von, bis)

    log(texts["status_calc"])
    if fortschritt:
        fortschritt(0.85)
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

    # Wind-Korrektur: Bei zu wenig Wind ist die See von selbst glatt und
    # erzeugt die gleiche dunkle Signatur wie Oel -> Ergebnis unzuverlaessig
    if wind is None:
        urteil = f"{texts['verdict_ok']} ({texts['wind_unknown']})"
    elif wind < WIND_MIN_MS:
        urteil = texts["wind_calm"]
    else:
        urteil = (texts["verdict_high"] if quote > 1 else texts["verdict_ok"])

    wind_zeile = (f"{texts['wind']}: {wind:.1f} m/s"
                  if wind is not None else f"{texts['wind']}: -")
    zusammenfassung = (
        f"{texts['oil_summary']}: {quote:.1f} %\n"
        f"VV-Schwelle: {schwelle:.1f} (relativ, dunkelste 5 %)\n"
        f"Aufnahme: {aufnahme}, {wind_zeile}\n"
        f"--> {urteil}"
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
    # Standalone-Test ohne GUI: fragt interaktiv nach der CDSE-Anmeldung
    import getpass
    from analyse_s2 import REGIONEN
    TEXTS = {
        "status_load": "Lade Radar ...", "status_calc": "Berechne ...",
        "status_search": "Suche ...",
        "oil_summary": "Verdachtsflaechen", "verdict_high": "Auffaellig",
        "verdict_ok": "Unauffaellig",
        "wind": "Wind",
        "wind_calm": "Zu wenig Wind – dunkle Flecken wahrscheinlich kein Oel",
        "wind_unknown": "Wind unbekannt",
    }
    try:
        print(oel_analyse(REGIONEN["ostsee"], "2026-08-01", "2026-09-30",
                          print, TEXTS))
    except LoginNoetig:
        login = {"benutzer": input("CDSE-Benutzername/E-Mail: "),
                 "passwort": getpass.getpass("CDSE-Passwort: ")}
        hole_token(login)
        print(oel_analyse(REGIONEN["ostsee"], "2026-08-01", "2026-09-30",
                          print, TEXTS))