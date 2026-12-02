"""
meer_gui.py – GUI fuer den Meer-Verschmutzungs-Detektor.

Modernes Design dank CustomTkinter: dunkles Theme, runde Ecken,
blaue Akzente – ohne eigenen Canvas-Baukasten.

Struktur des Projekts:
  meer_gui.py     – dieses GUI (importiert die beiden Analyse-Module)
  analyse_s2.py   – Sentinel-2 Analysen (token-frei)
  analyse_s1.py   – Oelfilm-Detektion (CDSE, benoetigt Credentials)

Sprache (DE/EN) und alle UI-Texte liegen in ui_texts.json, die beim
ersten Start automatisch erzeugt wird. Neue Sprachen: einfach einen
neuen Schluessel (z.B. "fr") ergaenzen.

Installation:
  pip install customtkinter requests rasterio matplotlib numpy
Start:
  python meer_gui.py
"""

import json
import os
import threading
import traceback
import tkinter as tk

import customtkinter as ctk

from analyse_s2 import REGIONEN, analysiere_s2
from analyse_s1 import oel_analyse, hole_token, LoginNoetig
from analyse_time import analysiere_zeitreihe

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
        "mode_oil": "Oelfilm / dunkle Flecken (Sentinel-1)",
        "mode_ts": "Zeitreihe / Trend (Sentinel-2)",
        "ts_title": "Verschmutzungs-Trend",
        "trend_rising": "Trend: steigend",
        "trend_falling": "Trend: fallend",
        "trend_stable": "Trend: stabil",
        "oil_summary": "Verdachtsflaechen (dunkle Flecken) im Radarbild",
        "region_ostsee": "Ostsee / Eckernfoerde",
        "region_nordsee": "Nordsee / Jadebusen",
        "region_custom": "Eigene BBox",
        "bbox_hint": "W, S, O, N (komma-getrennt)",
        "date_from": "Von (JJJJ-MM-TT)",
        "date_to": "Bis (JJJJ-MM-TT)",
        "clouds": "Max. Bewoelkung (%)",
        "start": "Analyse starten",
        "status_search": "Suche beste Szene ...",
        "status_load": "Lese Banddaten ...",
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
        "wind": "Wind",
        "wind_calm": "Zu wenig Wind (< 3 m/s): See glatt – dunkle Flecken sind wahrscheinlich KEIN Oel",
        "wind_unknown": "Wind unbekannt – Ergebnis mit Vorsicht",
        "login_title": "CDSE-Anmeldung",
        "login_info": "Die Oel-Detektion benoetigt einen kostenlosen Copernicus-Account (dataspace.copernicus.eu). Die Anmeldung gilt fuer die gesamte Sitzung, Passwoerter werden nicht gespeichert.",
        "login_user": "Benutzername / E-Mail",
        "login_pass": "Passwort",
        "login_totp": "2FA-Code (falls aktiviert)",
        "login_ok": "Anmelden",
        "login_failed": "Anmeldung fehlgeschlagen – Eingaben pruefen.",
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
        "mode_oil": "Oil film / dark spots (Sentinel-1)",
        "mode_ts": "Time series / trend (Sentinel-2)",
        "ts_title": "Pollution trend",
        "trend_rising": "Trend: increasing",
        "trend_falling": "Trend: decreasing",
        "trend_stable": "Trend: stable",
        "oil_summary": "Suspect areas (dark spots) in radar image",
        "region_ostsee": "Baltic Sea / Eckernfoerde",
        "region_nordsee": "North Sea / Jadebusen",
        "region_custom": "Custom BBox",
        "bbox_hint": "W, S, E, N (comma separated)",
        "date_from": "From (YYYY-MM-DD)",
        "date_to": "To (YYYY-MM-DD)",
        "clouds": "Max cloud cover (%)",
        "start": "Start analysis",
        "status_search": "Searching best scene ...",
        "status_load": "Reading band data ...",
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
        "wind": "Wind",
        "wind_calm": "Too little wind (< 3 m/s): calm sea – dark spots are probably NOT oil",
        "wind_unknown": "Wind unknown – interpret with care",
        "login_title": "CDSE Login",
        "login_info": "Oil detection requires a free Copernicus account (dataspace.copernicus.eu). The login lasts for the session; passwords are never stored.",
        "login_user": "Username / e-mail",
        "login_pass": "Password",
        "login_totp": "2FA code (if enabled)",
        "login_ok": "Log in",
        "login_failed": "Login failed – check your input.",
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
# GUI
# ----------------------------------------------------------------------------

# Farbwelt (Maritim-Blau), CTk-eigene Themes bleiben darunter aktiv
FARBEN = {
    "fenster":  "#0a1f38",
    "karte":    "#123154",
    "akzent":   "#2f9bff",
    "akzent_hell": "#5fb2ff",
    "text":     "#e8f2fc",
    "text_schwach": "#8fb3d4",
    "erfolg":   "#3fd68d",
    "fehler":   "#ff6b6b",
}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.texte = lade_texte()
        self.sprache = ctk.StringVar(value="de")
        self.sprache.trace_add("write", lambda *_: self.texte_setzen())
        self.laeuft = False

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(self.texte["de"]["title"])
        self.configure(fg_color=FARBEN["fenster"])
        self.geometry("900x820")
        self.fenster()

    # ---------- Oberflaeche ----------

    def fenster(self):
        # Kopfzeile: Titel + Sprache
        kopf = ctk.CTkFrame(self, fg_color="transparent")
        kopf.pack(fill="x", padx=18, pady=(16, 4))
        self.titel_label = ctk.CTkLabel(
            kopf, text="", font=ctk.CTkFont(size=20, weight="bold"),
            text_color=FARBEN["text"])
        self.titel_label.pack(side="left")
        self.lbl_sprache = ctk.CTkLabel(kopf, text="",
                                        text_color=FARBEN["text_schwach"])
        self.lbl_sprache.pack(side="left", padx=(20, 6))
        self.cb_sprache = ctk.CTkComboBox(
            kopf, variable=self.sprache, state="readonly", width=80,
            values=sorted(self.texte.keys()),
            fg_color=FARBEN["fenster"], button_color=FARBEN["akzent"],
            text_color=FARBEN["text"], border_color="#1f4a7a")
        self.cb_sprache.pack(side="left")

        # --- Karte 1: Analyse (Radiobuttons, getrennt nach Satellit) ---
        algo_rahmen = ctk.CTkFrame(self, fg_color=FARBEN["karte"],
                                  corner_radius=16, border_width=1,
                                  border_color="#1f4a7a")
        self.titel_algo = ctk.CTkLabel(
            algo_rahmen, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=FARBEN["text"])
        self.titel_algo.pack(anchor="w", padx=18, pady=(12, 2))
        algo_inhalt = ctk.CTkFrame(algo_rahmen, fg_color="transparent")
        algo_inhalt.pack(fill="x", padx=14, pady=(2, 12))

        self.modus = ctk.StringVar(value="overview")
        self.radios = []  # (Widget, Textschluessel) fuer den Sprachwechsel

        def radio_gruppe(parent, kopf):
            gruppe = ctk.CTkFrame(parent, fg_color=FARBEN["fenster"],
                                  corner_radius=12)
            gruppe.pack(side="left", padx=(0, 12), fill="y")
            ctk.CTkLabel(gruppe, text=kopf,
                         font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=FARBEN["akzent"]).pack(
                anchor="w", padx=14, pady=(10, 2))
            return gruppe

        # Gruppe Sentinel-2 (token-frei)
        g2 = radio_gruppe(algo_inhalt, "Sentinel-2")
        for schluessel, wert in (("mode_overview", "overview"),
                                 ("mode_algae", "algae"),
                                 ("mode_turbidity", "turbidity"),
                                 ("mode_ts", "ts")):
            rb = ctk.CTkRadioButton(
                g2, text="", variable=self.modus, value=wert,
                fg_color=FARBEN["akzent"], text_color=FARBEN["text"])
            rb.pack(anchor="w", padx=14, pady=3)
            self.radios.append((rb, schluessel))

        # Gruppe Sentinel-1 (CDSE-Credentials noetig)
        g1 = radio_gruppe(algo_inhalt, "Sentinel-1")
        rb = ctk.CTkRadioButton(
            g1, text="", variable=self.modus, value="oil",
            fg_color=FARBEN["akzent"], text_color=FARBEN["text"])
        rb.pack(anchor="w", padx=14, pady=3)
        self.radios.append((rb, "mode_oil"))

        # --- Karte 2: Gebiet & Zeitraum ---
        gebiet_rahmen = ctk.CTkFrame(self, fg_color=FARBEN["karte"],
                                    corner_radius=16, border_width=1,
                                    border_color="#1f4a7a")
        self.titel_gebiet = ctk.CTkLabel(
            gebiet_rahmen, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=FARBEN["text"])
        self.titel_gebiet.pack(anchor="w", padx=18, pady=(12, 2))
        g = ctk.CTkFrame(gebiet_rahmen, fg_color="transparent")
        g.pack(fill="x", padx=14, pady=(2, 12))
        g.columnconfigure(1, weight=1)

        self.lbl_gebiet = ctk.CTkLabel(g, text="",
                                       text_color=FARBEN["text_schwach"])
        self.gebiet = ctk.StringVar()
        self.cb_gebiet = ctk.CTkComboBox(
            g, variable=self.gebiet, state="readonly", values=[],
            width=340, fg_color=FARBEN["fenster"], button_color=FARBEN["akzent"],
            text_color=FARBEN["text"], border_color="#1f4a7a",
            command=self._bbox_umschalten)

        self.lbl_bbox = ctk.CTkLabel(g, text="",
                                     text_color=FARBEN["text_schwach"])
        self.ent_bbox = ctk.CTkEntry(g, width=340,
                                     fg_color=FARBEN["fenster"],
                                     text_color=FARBEN["text"],
                                     border_color="#1f4a7a")
        self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONEN["ostsee"]))

        self.lbl_von = ctk.CTkLabel(g, text="",
                                    text_color=FARBEN["text_schwach"])
        self.ent_von = ctk.CTkEntry(g, width=120,
                                    fg_color=FARBEN["fenster"],
                                    text_color=FARBEN["text"],
                                    border_color="#1f4a7a")
        self.ent_von.insert(0, "2026-06-01")

        self.lbl_bis = ctk.CTkLabel(g, text="",
                                    text_color=FARBEN["text_schwach"])
        self.ent_bis = ctk.CTkEntry(g, width=120,
                                    fg_color=FARBEN["fenster"],
                                    text_color=FARBEN["text"],
                                    border_color="#1f4a7a")
        self.ent_bis.insert(0, "2026-09-30")

        self.lbl_wolken = ctk.CTkLabel(g, text="",
                                       text_color=FARBEN["text_schwach"])
        self.ent_wolken = ctk.CTkEntry(g, width=80,
                                       fg_color=FARBEN["fenster"],
                                       text_color=FARBEN["text"],
                                       border_color="#1f4a7a")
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

        algo_rahmen.pack(fill="x", padx=18, pady=(14, 6))
        gebiet_rahmen.pack(fill="x", padx=18, pady=6)

        # --- Start-Button, Status, Ergebnis, Bild ---
        leiste = ctk.CTkFrame(self, fg_color="transparent")
        leiste.pack(fill="x", padx=18, pady=(8, 4))
        self.btn_start = ctk.CTkButton(
            leiste, text="", command=self.starten, width=200, height=40,
            corner_radius=20, fg_color=FARBEN["akzent"],
            hover_color=FARBEN["akzent_hell"],
            font=ctk.CTkFont(size=13, weight="bold"))
        self.btn_start.pack(side="left")
        self.status = ctk.CTkLabel(leiste, text="",
                                   text_color=FARBEN["text_schwach"])
        self.status.pack(side="left", padx=14)

        # Fortschrittsbalken (0..1, gefuellt von den Analyse-Modulen)
        self.progress = ctk.CTkProgressBar(
            self, height=10, progress_color=FARBEN["akzent"],
            fg_color=FARBEN["karte"], corner_radius=5)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=18, pady=(0, 4))

        self.ergebnis = ctk.CTkTextbox(self, height=110,
                                       fg_color=FARBEN["karte"],
                                       corner_radius=12,
                                       text_color=FARBEN["text"])
        self.ergebnis.pack(fill="x", padx=18, pady=(4, 8))

        self.bild_label = ctk.CTkLabel(self, text="")
        self.bild_label.pack(pady=(0, 18))

        self.texte_setzen()

    def texte_setzen(self):
        """Alle UI-Texte auf die gewaehlte Sprache umstellen."""
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        self.title(t["title"])
        self.titel_label.configure(text=t["title"])
        self.lbl_sprache.configure(text=t["language"])
        self.titel_algo.configure(text=t["algorithm"])
        self.titel_gebiet.configure(text=t["region"])

        # Radiobutton-Texte (Werte wie "overview"/"oil" bleiben erhalten)
        for widget, schluessel in self.radios:
            widget.configure(text=t[schluessel])

        self.cb_gebiet.configure(values=[
            t["region_ostsee"], t["region_nordsee"], t["region_custom"]])
        self.cb_gebiet.set({
            "ostsee": t["region_ostsee"],
            "nordsee": t["region_nordsee"],
            "custom": t["region_custom"],
        }[self.gebiet.get() if self.gebiet.get() in
          ("ostsee", "nordsee", "custom") else "ostsee"])

        self.lbl_gebiet.configure(text=t["region"])
        self.lbl_bbox.configure(text=t["bbox_hint"])
        self.lbl_von.configure(text=t["date_from"])
        self.lbl_bis.configure(text=t["date_to"])
        self.lbl_wolken.configure(text=t["clouds"])
        self.btn_start.configure(text=t["start"])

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

    # ---------- Analyse (Threads) ----------

    def _log(self, nachricht):
        self.after(0, lambda: self.status.configure(text=nachricht))

    def _fortschritt(self, wert):
        """Callback fuer die Analyse-Module (0..1), Thread-sicher."""
        self.after(0, lambda: self.progress.set(min(1.0, max(0.0, wert))))

    def _modus_key(self, t):
        return self.modus.get()  # Radio-Wert ist gleichzeitig der Modus-Key

    def starten(self):
        if self.laeuft:
            t = self.texte.get(self.sprache.get())
            import tkinter.messagebox as mb
            mb.showinfo(t["hint"], t["hint_running"])
            return
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        try:
            bbox = [float(x) for x in self.ent_bbox.get().split(",")]
            if len(bbox) != 4:
                raise ValueError("4 Werte noetig")
            wolke = float(self.ent_wolken.get())
        except ValueError:
            import tkinter.messagebox as mb
            mb.showerror(t["status_error"], t["bbox_hint"])
            return

        self.laeuft = True
        self.btn_start.configure(state="disabled")
        self._fortschritt(0)
        threading.Thread(
            target=self._analyse_thread,
            args=(bbox, self.ent_von.get().strip(), self.ent_bis.get().strip(),
                  wolke, self._modus_key(t), t, self._fortschritt),
            daemon=True,
        ).start()

    def _analyse_thread(self, bbox, von, bis, wolke, modus, t, fort):
        try:
            if modus == "oil":
                ergebnis = oel_analyse(bbox, von, bis, self._log, t, fort)
            elif modus == "ts":
                ergebnis = analysiere_zeitreihe(bbox, von, bis, wolke,
                                                self._log, t, fort)
            else:
                ergebnis = analysiere_s2(bbox, von, bis, wolke, modus,
                                         self._log, t, fort)
            zusammenfassung, png_pfad = ergebnis
            self.after(0, self._fertig, zusammenfassung, png_pfad, t)
        except LoginNoetig:
            # Kein gueltiger Token -> Anmeldedialog zeigen, dann erneut starten
            self.after(0, self._login_dialog,
                       (bbox, von, bis, wolke, modus, t, fort))
        except Exception as e:
            fehler = "".join(traceback.format_exception_only(type(e), e)).strip()
            self.after(0, self._fehler, fehler, t)

    def _fertig(self, zusammenfassung, png_pfad, t):
        self.ergebnis.configure(state="normal")
        self.ergebnis.delete("1.0", "end")
        self.ergebnis.insert("1.0", f"{t['summary']}:\n{zusammenfassung}")
        self.status.configure(text=t["status_done"], text_color=FARBEN["erfolg"])
        self.progress.set(1.0)
        self._bild_zeigen(png_pfad)
        self.laeuft = False
        self.btn_start.configure(state="normal")

    def _login_dialog(self, args):
        """Anmeldedialog fuer CDSE (wird nur beim Oel-Modus benoetigt)."""
        t = self.texte.get(self.sprache.get(), self.texte["de"])
        dialog = ctk.CTkToplevel(self)
        dialog.title(t["login_title"])
        dialog.geometry("400x300")
        dialog.grab_set()  # modal: Hintergrund blockieren

        ctk.CTkLabel(dialog, text=t["login_info"], wraplength=350,
                     justify="left").pack(padx=16, pady=(14, 6))
        ent_user = ctk.CTkEntry(dialog, width=310,
                                placeholder_text=t["login_user"])
        ent_user.pack(pady=4)
        ent_pass = ctk.CTkEntry(dialog, width=310, show="*",
                                placeholder_text=t["login_pass"])
        ent_pass.pack(pady=4)
        ent_totp = ctk.CTkEntry(dialog, width=310,
                                placeholder_text=t["login_totp"])
        ent_totp.pack(pady=4)
        fehler = ctk.CTkLabel(dialog, text="", text_color=FARBEN["fehler"])
        fehler.pack()

        def ok(_event=None):
            login = {"benutzer": ent_user.get().strip(),
                     "passwort": ent_pass.get(),
                     "totp": ent_totp.get().strip() or None}
            if not login["benutzer"] or not login["passwort"]:
                fehler.configure(text=t["login_failed"])
                return
            try:
                hole_token(login)  # Token holen + cachen
            except Exception:
                fehler.configure(text=t["login_failed"])
                return
            dialog.destroy()
            # Analyse mit jetzt gueltigem Token erneut starten
            threading.Thread(target=self._analyse_thread, args=args,
                             daemon=True).start()

        ctk.CTkButton(dialog, text=t["login_ok"], command=ok).pack(pady=10)
        dialog.bind("<Return>", ok)

    def _fehler(self, fehler, t):
        self.status.configure(text=t["status_error"],
                              text_color=FARBEN["fehler"])
        import tkinter.messagebox as mb
        mb.showerror(t["status_error"], fehler)
        self.laeuft = False
        self.btn_start.configure(state="normal")

    def _bild_zeigen(self, pfad):
        bild = tk.PhotoImage(file=pfad)
        faktor = max(1, bild.width() // 800 + 1)
        bild = bild.subsample(faktor, faktor)
        self.bild_label.configure(image=bild)
        self.bild_label.image = bild  # Referenz halten!


if __name__ == "__main__":
    app = App()
    app.mainloop()