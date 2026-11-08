"""
GUI fuer den Meer-Verschmutzungs-Detektor (token-frei, AWS STAC).

Modernes Design:
  - Blaue Farbwelt (Maritim-Theme)
  - Abschnitte als Karten mit runden Ecken und Ueberschriften
  - Runde Buttons mit Hover-Effekt
  - Sprache (DE/EN) – alle Texte liegen in ui_texts.json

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
        "algorithm": "Analyse",
        "region": "Gebiet & Zeitraum",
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
        "algorithm": "Analysis",
        "region": "Region & Time",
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
    for sprache, eintraege in DEFAULT_TEXTS.items():
        texte.setdefault(sprache, eintraege)
    return texte


# ----------------------------------------------------------------------------
# Farbwelt (Maritim-Blau)
# ----------------------------------------------------------------------------

FARBEN = {
    "fenster":    "#0a1f38",   # dunkles Marineblau (Hintergrund)
    "karte":      "#123154",   # Karten-Hintergrund
    "karte_rand": "#1f4a7a",   # feiner Kartenrand
    "kopf":       "#0d2846",   # Kopfzeile
    "eingabe":    "#0c2340",   # Eingabefelder
    "akzent":     "#2f9bff",   # leuchtendes Ozeanblau (Buttons/Auswahl)
    "akzent_hell": "#5fb2ff",  # Hover
    "text":       "#e8f2fc",   # Haupttext
    "text_schwach": "#8fb3d4", # Beschriftungen
    "erfolg":     "#3fd68d",
    "fehler":     "#ff6b6b",
}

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
# Design-Helfer: runde Karten und runde Buttons
# ----------------------------------------------------------------------------

def _runde_ecken(canvas, x1, y1, x2, y2, r, **kw):
    """Zeichnet ein Rechteck mit runden Ecken (Polygon mit smooth=True)."""
    punkte = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
              x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
              x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(punkte, smooth=True, **kw)


class Karte(tk.Canvas):
    """Karte mit runden Ecken, farbigem Titelbalken und Innenbereich."""

    TITEL_HOEHE = 36
    POLSTER = 14

    def __init__(self, parent):
        super().__init__(parent, bg=FARBEN["fenster"], highlightthickness=0)
        self.innen = tk.Frame(self, bg=FARBEN["karte"])
        self._titel_id = self.create_text(
            18, self.TITEL_HOEHE // 2, anchor="w",
            fill=FARBEN["text"], font=("Segoe UI", 11, "bold"))
        self._fenster_id = self.create_window(
            0, 0, window=self.innen, anchor="nw")
        self.innen.bind("<Configure>", self._anpassen)

    def titel_setzen(self, text):
        self.itemconfig(self._titel_id, text=text)

    def _anpassen(self, _event=None):
        breite = self.innen.winfo_reqwidth() + 2 * self.POLSTER
        hoehe = (self.innen.winfo_reqheight() + self.TITEL_HOEHE
                 + self.POLSTER)
        self.config(width=breite, height=hoehe)
        _runde_ecken(self, 1, 1, breite - 1, hoehe - 1, 16,
                     fill=FARBEN["karte"], outline=FARBEN["karte_rand"])
        self.tag_lower("all")
        # Titel und Innenfenster ueber den gezeichneten Hintergrund legen
        self.tag_raise(self._titel_id)
        self.tag_raise(self._fenster_id)
        self.coords(self._titel_id, 18, self.TITEL_HOEHE // 2)
        self.coords(self._fenster_id, self.POLSTER, self.TITEL_HOEHE)
        # Rahmen erneut ueber alles heben ist nicht noetig: Polygon liegt unten


class RunderKnopf(tk.Canvas):
    """Runder Button mit Hover-Effekt."""

    def __init__(self, parent, text, befehl, breite=200, hoehe=42):
        super().__init__(parent, width=breite, height=hoehe,
                         bg=parent["bg"], highlightthickness=0)
        self.breite, self.hoehe = breite, hoehe
        self.befehl = befehl
        self._id = _runde_ecken(self, 1, 1, breite - 1, hoehe - 1, hoehe // 2,
                                fill=FARBEN["akzent"], outline="")
        self._text = self.create_text(breite // 2, hoehe // 2, text=text,
                                      fill="white",
                                      font=("Segoe UI", 10, "bold"))
        for widget in (self,):
            widget.bind("<Button-1>", self._klick)
            widget.bind("<Enter>", lambda e: self._hover(True))
            widget.bind("<Leave>", lambda e: self._hover(False))

    def text_setzen(self, text):
        self.itemconfig(self._text, text=text)

    def _hover(self, an):
        self.itemconfig(self._id, fill=FARBEN["akzent_hell"] if an else FARBEN["akzent"])
        self.config(cursor="hand2" if an else "")

    def _klick(self, _event):
        self.befehl()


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

        self._design_einstellen()
        self.root.title(self.texte["de"]["title"])
        self.root.configure(bg=FARBEN["fenster"])
        self.fenster()

    def _design_einstellen(self):
        """ttk-Widgets (Combobox/Entry) an die blaue Farbwelt anpassen."""
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Blau.TCombobox",
                        fieldbackground=FARBEN["eingabe"],
                        background=FARBEN["karte"],
                        foreground=FARBEN["text"],
                        arrowcolor=FARBEN["akzent"],
                        bordercolor=FARBEN["karte_rand"],
                        lightcolor=FARBEN["karte_rand"],
                        darkcolor=FARBEN["karte_rand"])
        style.configure("Blau.TEntry",
                        fieldbackground=FARBEN["eingabe"],
                        foreground=FARBEN["text"],
                        insertcolor=FARBEN["text"],
                        bordercolor=FARBEN["karte_rand"],
                        lightcolor=FARBEN["karte_rand"],
                        darkcolor=FARBEN["karte_rand"])
        # Dropdown-Listen der Comboboxen (muesssen via Option-Datenbank sein)
        self.root.option_add("*TCombobox*Listbox*Background", FARBEN["eingabe"])
        self.root.option_add("*TCombobox*Listbox*Foreground", FARBEN["text"])
        self.root.option_add("*TCombobox*Listbox*selectBackground", FARBEN["akzent"])
        self.root.option_add("*TCombobox*Listbox*selectForeground", "white")

    # ---------- Oberflaeche ----------

    def fenster(self):
        kopf = tk.Frame(self.root, bg=FARBEN["kopf"])
        kopf.pack(fill="x", padx=0, pady=0)
        self.titel_label = tk.Label(
            kopf, bg=FARBEN["kopf"], fg=FARBEN["text"],
            font=("Segoe UI", 16, "bold"), pady=14)
        self.titel_label.pack(side="left", padx=18)

        self.lbl_sprache = tk.Label(kopf, bg=FARBEN["kopf"],
                                    fg=FARBEN["text_schwach"])
        self.lbl_sprache.pack(side="left", padx=(24, 6))
        self.cb_sprache = ttk.Combobox(
            kopf, textvariable=self.sprache, style="Blau.TCombobox",
            values=sorted(self.texte.keys()), state="readonly", width=5)
        self.cb_sprache.pack(side="left")

        # --- Karte 1: Analyse (Algorithmus) ---
        self.karte_algo = Karte(self.root)
        self.karte_algo.pack(fill="x", padx=18, pady=(18, 8))
        self.modus = tk.StringVar()
        self.cb_modus = ttk.Combobox(
            self.karte_algo.innen, textvariable=self.modus,
            style="Blau.TCombobox", state="readonly", width=34)
        self.cb_modus.pack(anchor="w", padx=4, pady=4)

        # --- Karte 2: Gebiet & Zeitraum ---
        self.karte_gebiet = Karte(self.root)
        self.karte_gebiet.pack(fill="x", padx=18, pady=8)

        g = self.karte_gebiet.innen
        g.columnconfigure(1, weight=1)

        self.lbl_gebiet = tk.Label(g, bg=FARBEN["karte"],
                                   fg=FARBEN["text_schwach"])
        self.gebiet = tk.StringVar()
        self.cb_gebiet = ttk.Combobox(g, textvariable=self.gebiet,
                                      style="Blau.TCombobox",
                                      state="readonly", width=34)
        self.cb_gebiet.bind("<<ComboboxSelected>>", self._bbox_umschalten)

        self.lbl_bbox = tk.Label(g, bg=FARBEN["karte"],
                                 fg=FARBEN["text_schwach"])
        self.ent_bbox = ttk.Entry(g, style="Blau.TEntry", width=37)
        self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONEN["ostsee"]))

        self.lbl_von = tk.Label(g, bg=FARBEN["karte"],
                                fg=FARBEN["text_schwach"])
        self.ent_von = ttk.Entry(g, style="Blau.TEntry", width=12)
        self.ent_von.insert(0, "2026-06-01")

        self.lbl_bis = tk.Label(g, bg=FARBEN["karte"],
                                fg=FARBEN["text_schwach"])
        self.ent_bis = ttk.Entry(g, style="Blau.TEntry", width=12)
        self.ent_bis.insert(0, "2026-09-30")

        self.lbl_wolken = tk.Label(g, bg=FARBEN["karte"],
                                   fg=FARBEN["text_schwach"])
        self.ent_wolken = ttk.Entry(g, style="Blau.TEntry", width=6)
        self.ent_wolken.insert(0, "20")

        zeilen = [
            (self.lbl_gebiet, self.cb_gebiet),
            (self.lbl_bbox, self.ent_bbox),
            (self.lbl_von, self.ent_von),
            (self.lbl_bis, self.ent_bis),
            (self.lbl_wolken, self.ent_wolken),
        ]
        for zeile, (label, widget) in enumerate(zeilen):
            label.grid(row=zeile, column=0, sticky="w", pady=4, padx=(4, 12))
            widget.grid(row=zeile, column=1, sticky="w", pady=4)

        # --- Start-Button, Status, Ergebnis ---
        leiste = tk.Frame(self.root, bg=FARBEN["fenster"])
        leiste.pack(fill="x", padx=18, pady=(8, 4))
        self.btn_start = RunderKnopf(leiste, "", self.starten)
        self.btn_start.pack(side="left")
        self.status = tk.Label(leiste, bg=FARBEN["fenster"],
                               fg=FARBEN["text_schwach"], anchor="w")
        self.status.pack(side="left", padx=14)

        self.ergebnis = tk.Text(self.root, height=4, width=68,
                                bg=FARBEN["karte"], fg=FARBEN["text"],
                                relief="flat", state="disabled",
                                font=("Segoe UI", 10))
        self.ergebnis.pack(padx=18, pady=(4, 8), fill="x")

        self.bild_label = tk.Label(self.root, bg=FARBEN["fenster"])
        self.bild_label.pack(pady=(0, 18))

        self.texte_setzen()

    def texte_setzen(self):
        """Alle UI-Texte auf die gewaehlte Sprache umstellen."""
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        self.root.title(t["title"])
        self.titel_label.config(text=t["title"])
        self.lbl_sprache.config(text=t["language"])

        # Karten-Ueberschriften
        self.karte_algo.titel_setzen(t["algorithm"])
        self.karte_gebiet.titel_setzen(t["region"])

        # Werte der Modus-/Gebietsauswahl uebersetzen (Key bleibt erhalten)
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

        self.lbl_gebiet.config(text=t["region"].split(" &")[0])
        self.lbl_bbox.config(text=t["bbox_hint"])
        self.lbl_von.config(text=t["date_from"])
        self.lbl_bis.config(text=t["date_to"])
        self.lbl_wolken.config(text=t["clouds"])
        self.btn_start.text_setzen(t["start"])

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
        self.status.config(text=t["status_done"], fg=FARBEN["erfolg"])
        self._bild_zeigen(png_pfad)
        self.laeuft = False

    def _fehler(self, fehler, t):
        self.status.config(text=t["status_error"], fg=FARBEN["fehler"])
        messagebox.showerror(t["status_error"], fehler)
        self.laeuft = False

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