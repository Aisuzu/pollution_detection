"""
GUI fuer den Meer-Verschmutzungs-Detektor (token-frei, AWS STAC).

Auswahlmoeglichkeiten:
  1. Analyse-Algorithmus (Gesamtuebersicht / Algen NDCI / Truebung NDTI)
  2. Gebiet (Ostsee- / Nordsee-Preset oder eigene BBox)
  3. Sprache (DE/EN) – alle Texte liegen in ui_texts.json

Die Sprachdatei ui_texts.json wird beim ersten Start automatisch
aus DEFAULT_TEXTS erzeugt und kann frei editiert/erweitert werden.
Neue Sprachen: einfach einen neuen Schluessel (z.B. "fr") ergaenzen.

Installation:
  pip install requests rasterio matplotlib numpy
Start:
  python meer_gui.py
"""

import json
import os
import threading
import traceback
import tkinter as tk
from tkinter import ttk, messagebox

import requests
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds
from rasterio.enums import Resampling

# ----------------------------------------------------------------------------
# Sprachdatei (i18n)
# ----------------------------------------------------------------------------

TEXT_DATEI = "ui_texts.json"

DEFAULT_TEXTS = {
    "de": {
        "title": "Meer-Verschmutzungs-Detektor",
        "language": "Sprache",
        "algorithm": "Algorithmus",
        "region": "Gebiet",
        "mode_overview": "Gesamtuebersicht (alle Indizes)",
        "mode_algae": "Algenbluete (NDCI)",
        "mode_turbidity": "Truebung (NDTI)",
        "region_ostsee": "Ostsee / Eckernfoerde",
        "region_nordsee": "Nordsee / Jadebusen",
        "region_custom": "Eigene BBox",
        "bbox_hint": "W, S, O, N (Längen-/Breitengrad, kommagetrennt)",
        "date_from": "Von (JJJJ-MM-TT)",
        "date_to": "Bis (JJJJ-MM-TT)",
        "clouds": "Max. Bewölkung (%)",
        "start": "Analyse starten",
        "status_search": "Suche beste Szene ...",
        "status_load": "Lese Banddaten (AWS COGs) ...",
        "status_calc": "Berechne Indizes ...",
        "status_done": "Fertig!",
        "status_error": "Fehler",
        "summary": "Zusammenfassung",
        "water_area": "Wasser-Anteil",
        "pollution": "Verschmutzungs-Anzeigeichen",
        "verdict_high": "STARKE VERSCHMUTZUNG erkannt",
        "verdict_medium": "Erhoehte Verschmutzungsanzeichen",
        "verdict_low": "Leichte lokale Anomalien",
        "verdict_ok": "Wasser weitgehend unauffaellig",
        "hint": "Hinweis",
        "hint_running": "Analyse laeuft bereits."
    },
    "en": {
        "title": "Marine Pollution Detector",
        "language": "Language",
        "algorithm": "Algorithm",
        "region": "Region",
        "mode_overview": "Overview (all indices)",
        "mode_algae": "Algae bloom (NDCI)",
        "mode_turbidity": "Turbidity (NDTI)",
        "region_ostsee": "Baltic Sea / Eckernfoerde",
        "region_nordsee": "North Sea / Jadebusen",
        "region_custom": "Custom BBox",
        "bbox_hint": "W, S, E, N (lon/lat, comma separated)",
        "date_from": "From (YYYY-MM-DD)",
        "date_to": "To (YYYY-MM-DD)",
        "clouds": "Max cloud cover (%)",
        "start": "Start analysis",
        "status_search": "Searching best scene ...",
        "status_load": "Reading band data (AWS COGs) ...",
        "status_calc": "Computing indices ...",
        "status_done": "Done!",
        "status_error": "Error",
        "summary": "Summary",
        "water_area": "Water fraction",
        "pollution": "Pollution indicators",
        "verdict_high": "STRONG POLLUTION detected",
        "verdict_medium": "Elevated pollution indicators",
        "verdict_low": "Slight local anomalies",
        "verdict_ok": "Water largely unremarkable",
        "hint": "Hint",
        "hint_running": "Analysis already running."
    }
}


def lade_texte():
    """Laedt ui_texts.json (erzeugt sie beim ersten Start aus DEFAULT_TEXTS)."""
    if not os.path.exists(TEXT_DATEI):
        with open(TEXT_DATEI, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_TEXTS, f, ensure_ascii=False, indent=2)
        return DEFAULT_TEXTS
    with open(TEXT_DATEI, encoding="utf-8") as f:
        texte = json.load(f)
    # Sicherstellen, dass mindestens DE/EN existieren
    for sprache, eintraege in DEFAULT_TEXTS.items():
        texte.setdefault(sprache, eintraege)
    return texte


# ----------------------------------------------------------------------------
# Analyselogik (token-frei, AWS STAC)
# ----------------------------------------------------------------------------

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
BAND_ASSETS = {"B02": "blue", "B03": "green", "B04": "red",
               "B05": "rededge1", "B08": "nir"}
SCL_UNGUELTIG = {3, 8, 9, 10}
REGIONEN = {
    "ostsee": [9.83, 54.40, 9.95, 54.50],
    "nordsee": [8.05, 53.85, 8.25, 53.95],
}


def suche_besteszene(bbox, zeitraum, max_wolke, log):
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
        raise RuntimeError("Keine Szene gefunden (Zeitraum/Wolken anpassen).")
    best = min(items, key=lambda it: it["properties"].get("eo:cloud_cover", 100))
    log(f"STAC: {len(items)} Szenen, beste: "
        f"{best['properties'].get('datetime', '')[:10]} "
        f"({best['properties'].get('eo:cloud_cover', '?')} % Wolken)")
    return best


def lese_bandfenster(href, bbox, zielform=None, nearest=False):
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


def hole_baender(item, bbox, log):
    baender, zielform, transform, epsg = {}, None, None, None
    for band, asset in BAND_ASSETS.items():
        daten, transform, epsg = lese_bandfenster(
            item["assets"][asset]["href"], bbox, zielform)
        if zielform is None:
            zielform = daten.shape
        baender[band] = daten / 10000.0
    baender["SCL"], _, _ = lese_bandfenster(
        item["assets"]["scl"]["href"], bbox, zielform, nearest=True)
    return baender, transform, epsg


def analysiere(bbox, von, bis, wolke, modus, log, texts):
    """Fuehrt die komplette Analyse aus, liefert (zusammenfassung, png_pfad)."""
    log(texts["status_search"])
    item = suche_besteszene(bbox, f"{von}T00:00:00Z/{bis}T23:59:59Z", wolke, log)

    log(texts["status_load"])
    baender, transform, epsg = hole_baender(item, bbox, log)

    log(texts["status_calc"])
    rot, gruen = baender["B04"], baender["B03"]
    b05, b08 = baender["B05"], baender["B08"]
    eps = 1e-9
    ndwi = (gruen - b08) / (gruen + b08 + eps)
    ndci = (b05 - rot) / (b05 + rot + eps)
    ndti = (rot - gruen) / (rot + gruen + eps)

    gueltig = ~np.isin(baender["SCL"], list(SCL_UNGUELTIG))
    wasser = (ndwi > 0.0) & gueltig

    algen = wasser & (ndci > 0.05)
    truebung = wasser & (ndti > 0.05)

    if modus == "algae":
        betroffen, auffaellig = algen, algen
    elif modus == "turbidity":
        betroffen, auffaellig = truebung, truebung
    else:  # overview
        betroffen = algen | truebung
        auffaellig = betroffen

    wasser_px = wasser.sum()
    if wasser_px == 0:
        raise RuntimeError("Kein Wasser im Gebiet erkannt.")

    quote = 100 * auffaellig.sum() / wasser_px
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
    axen[0].set_title("True Color")
    axen[0].set_axis_off()

    karte = np.zeros((*ndwi.shape, 3))
    karte[wasser] = (0.1, 0.3, 0.6)
    karte[betroffen] = (0.9, 0.3, 0.2)
    karte[~gueltig] = (1, 1, 1)
    axen[1].imshow(karte)
    axen[1].set_title(texts["pollution"])
    axen[1].set_axis_off()
    plt.tight_layout()

    png_pfad = "karte_gui.png"
    plt.savefig(png_pfad, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return zusammenfassung, png_pfad


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------

class App:
    def __init__(self, root):
        self.root = root
        self.texte = lade_texte()
        self.sprache = tk.StringVar(value="de")
        self.sprache.trace_add("write", lambda *_: self.texte_setzen())
        self.laeuft = False

        self.root.title(self.texte["de"]["title"])
        self.fenster()

    # ---------- Oberflaeche ----------

    def fenster(self):
        self.frame = ttk.Frame(self.root, padding=15)
        self.frame.pack(fill="both", expand=True)

        self.lbl_sprache = ttk.Label(self.frame)
        self.cb_sprache = ttk.Combobox(
            self.frame, textvariable=self.sprache,
            values=sorted(self.texte.keys()), state="readonly", width=6)

        self.lbl_algorithmus = ttk.Label(self.frame)
        self.modus = tk.StringVar(value="overview")
        self.cb_modus = ttk.Combobox(
            self.frame, textvariable=self.modus, state="readonly", width=32)

        self.lbl_gebiet = ttk.Label(self.frame)
        self.gebiet = tk.StringVar(value="ostsee")
        self.cb_gebiet = ttk.Combobox(
            self.frame, textvariable=self.gebiet, state="readonly", width=32)
        self.cb_gebiet.bind("<<ComboboxSelected>>", self._bbox_umschalten)

        self.lbl_bbox = ttk.Label(self.frame)
        self.ent_bbox = ttk.Entry(self.frame, width=36)
        self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONEN["ostsee"]))

        self.lbl_von = ttk.Label(self.frame)
        self.ent_von = ttk.Entry(self.frame, width=12)
        self.ent_von.insert(0, "2026-06-01")

        self.lbl_bis = ttk.Label(self.frame)
        self.ent_bis = ttk.Entry(self.frame, width=12)
        self.ent_bis.insert(0, "2026-09-30")

        self.lbl_wolken = ttk.Label(self.frame)
        self.ent_wolken = ttk.Entry(self.frame, width=6)
        self.ent_wolken.insert(0, "20")

        self.btn_start = ttk.Button(self.frame, command=self.starten)
        self.status = ttk.Label(self.frame, text="")

        self.ergebnis = tk.Text(self.frame, height=4, width=60, state="disabled")
        self.bild_label = ttk.Label(self.frame)

        zeilen = [
            (self.lbl_sprache, self.cb_sprache),
            (self.lbl_algorithmus, self.cb_modus),
            (self.lbl_gebiet, self.cb_gebiet),
            (self.lbl_bbox, self.ent_bbox),
            (self.lbl_von, self.ent_von),
            (self.lbl_bis, self.ent_bis),
            (self.lbl_wolken, self.ent_wolken),
        ]
        for zeile, (label, widget) in enumerate(zeilen):
            label.grid(row=zeile, column=0, sticky="w", pady=3, padx=(0, 10))
            widget.grid(row=zeile, column=1, sticky="w", pady=3)

        self.btn_start.grid(row=len(zeilen), column=0, columnspan=2,
                            sticky="w", pady=(10, 3))
        self.status.grid(row=len(zeilen) + 1, column=0, columnspan=2, sticky="w")
        self.ergebnis.grid(row=len(zeilen) + 2, column=0, columnspan=2,
                           sticky="we", pady=(8, 0))
        self.bild_label.grid(row=len(zeilen) + 3, column=0, columnspan=2, pady=8)

        self.frame.columnconfigure(1, weight=1)
        self.texte_setzen()

    def texte_setzen(self):
        """Alle UI-Texte auf die gewaehlte Sprache umstellen."""
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        self.root.title(t["title"])
        self.lbl_sprache.config(text=t["language"])
        self.lbl_algorithmus.config(text=t["algorithm"])
        self.lbl_gebiet.config(text=t["region"])
        self.lbl_bbox.config(text=t["bbox_hint"])
        self.lbl_von.config(text=t["date_from"])
        self.lbl_bis.config(text=t["date_to"])
        self.lbl_wolken.config(text=t["clouds"])
        self.btn_start.config(text=t["start"])

        self.cb_modus.config(values=[
            t["mode_overview"], t["mode_algae"], t["mode_turbidity"]])
        self.cb_modus.set({
            "overview": t["mode_overview"],
            "algae": t["mode_algae"],
            "turbidity": t["mode_turbidity"],
        }[self.modus.get() if self.modus.get() in
          ("overview", "algae", "turbidity") else "overview"])

        self.cb_gebiet.config(values=[
            t["region_ostsee"], t["region_nordsee"], t["region_custom"]])
        self.cb_gebiet.set({
            "ostsee": t["region_ostsee"],
            "nordsee": t["region_nordsee"],
            "custom": t["region_custom"],
        }[self.gebiet.get() if self.gebiet.get() in
          ("ostsee", "nordsee", "custom") else "ostsee"])

    def _bbox_umschalten(self, _=None):
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        gewaehlt = self.cb_gebiet.get()
        if gewaehlt == t["region_ostsee"]:
            self.ent_bbox.delete(0, "end")
            self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONEN["ostsee"]))
        elif gewaehlt == t["region_nordsee"]:
            self.ent_bbox.delete(0, "end")
            self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONEN["nordsee"]))
        # custom: Eingabe frei lassen

    # ---------- Analyse ----------

    def _log(self, nachricht):
        self.root.after(0, lambda: self.status.config(text=nachricht))

    def _modus_key(self, t):
        if self.cb_modus.get() == t["mode_algae"]:
            return "algae"
        if self.cb_modus.get() == t["mode_turbidity"]:
            return "turbidity"
        return "overview"

    def starten(self):
        if self.laeuft:
            messagebox.showinfo(
                self.texte.get(self.sprache.get())["hint"],
                self.texte.get(self.sprache.get())["hint_running"])
            return
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        try:
            bbox = [float(x) for x in self.ent_bbox.get().split(",")]
            if len(bbox) != 4:
                raise ValueError("4 Werte noetig")
            wolke = float(self.ent_wolken.get())
        except ValueError:
            messagebox.showerror(t["status_error"], t["bbox_hint"])
            return

        self.laeuft = True
        self.btn_start.config(state="disabled")
        threading.Thread(
            target=self._analyse_thread,
            args=(bbox, self.ent_von.get().strip(), self.ent_bis.get().strip(),
                  wolke, self._modus_key(t), t),
            daemon=True,
        ).start()

    def _analyse_thread(self, bbox, von, bis, wolke, modus, t):
        try:
            zusammenfassung, png_pfad = analysiere(
                bbox, von, bis, wolke, modus, self._log, t)
            self.root.after(0, self._fertig, zusammenfassung, png_pfad, t)
        except Exception as e:
            fehler = "".join(traceback.format_exception_only(type(e), e)).strip()
            self.root.after(0, self._fehler, fehler, t)

    def _fertig(self, zusammenfassung, png_pfad, t):
        self.ergebnis.config(state="normal")
        self.ergebnis.delete("1.0", "end")
        self.ergebnis.insert("1.0", f"{t['summary']}:\n{zusammenfassung}")
        self.ergebnis.config(state="disabled")
        self.status.config(text=t["status_done"])
        self._bild_zeigen(png_pfad)
        self.laeuft = False
        self.btn_start.config(state="normal")

    def _fehler(self, fehler, t):
        self.status.config(text=t["status_error"])
        messagebox.showerror(t["status_error"], fehler)
        self.laeuft = False
        self.btn_start.config(state="normal")

    def _bild_zeigen(self, pfad):
        bild = tk.PhotoImage(file=pfad)
        faktor = max(1, bild.width() // 800 + 1)
        bild = bild.subsample(faktor, faktor)
        self.bild_label.config(image=bild)
        self.bild_label.image = bild  # Referenz halten!


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()