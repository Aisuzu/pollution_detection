"""
meer_gui.py – GUI for the marine pollution detector.

Modern design thanks to CustomTkinter: dark theme, rounded corners,
blue accents – without a hand-rolled canvas toolkit.

Project structure:
  meer_gui.py           – this GUI (imports the analysis modules)
  analyse_s2.py         – Sentinel-2 analyses (token-free)
  analyse_s1.py         – oil film detection (CDSE, browser/device login)
  analyse_timeseries.py – time series & trends (token-free)

Login for the oil mode (Sentinel-1): uses CDSE OAuth client credentials
(CDSE_CLIENT_ID / CDSE_CLIENT_SECRET), loaded from the environment or
a .env file. If nothing is configured (or the token expired), the GUI
shows an input dialog; the user can save the credentials to .env there
so they are only entered once. The access token itself is cached
locally (token + expiry only, never secrets).

Language (DE/EN) and all UI texts live in ui_texts.json, created
automatically on first start. New languages: just add a new key
(e.g. "fr").

Install:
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

from analyse_s2 import REGIONS, analyse_s2
from analyse_s1 import (oil_analyse, get_access_token,
                        save_credentials_to_env, LoginRequired)
from analyse_timeseries import analyse_timeseries

# ----------------------------------------------------------------------------
# Language file (i18n)
# ----------------------------------------------------------------------------

TEXT_FILE = "ui_texts.json"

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
        "region_baltic": "Ostsee / Eckernfoerde",
        "region_north_sea": "Nordsee / Jadebusen",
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
        "login_title": "CDSE-Zugang",
        "login_info": "Die Oel-Detektion benoetigt einen kostenlosen CDSE-OAuth-Client (Account auf dataspace.copernicus.eu, im Dashboard unter 'OAuth Clients' anlegen). Die Daten bleiben auf diesem Computer.",
        "login_client_id": "Client-ID",
        "login_client_secret": "Client-Secret",
        "login_save_env": "In .env speichern (naechstes Mal nicht mehr noetig)",
        "login_ok": "Speichern und fortfahren",
        "login_failed": "Anmeldung fehlgeschlagen – Client-ID und Secret pruefen.",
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
        "region_baltic": "Baltic Sea / Eckernfoerde",
        "region_north_sea": "North Sea / Jadebusen",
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
        "login_title": "CDSE Access",
        "login_info": "Oil detection requires a free CDSE OAuth client (account on dataspace.copernicus.eu, create it in the dashboard under 'OAuth Clients'). The data stays on this computer.",
        "login_client_id": "Client ID",
        "login_client_secret": "Client secret",
        "login_save_env": "Save in .env (not needed next time)",
        "login_ok": "Save and continue",
        "login_failed": "Login failed – check the client ID and secret.",
        "hint": "Hint",
        "hint_running": "Analysis already running."
    }
}


def load_texts():
    """Loads ui_texts.json (created from DEFAULT_TEXTS on first start)."""
    if not os.path.exists(TEXT_FILE):
        with open(TEXT_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_TEXTS, f, ensure_ascii=False, indent=2)
        return DEFAULT_TEXTS
    with open(TEXT_FILE, encoding="utf-8") as f:
        texts = json.load(f)
    for language, entries in DEFAULT_TEXTS.items():
        texts.setdefault(language, entries)
    return texts


# ----------------------------------------------------------------------------
# Colour palette (maritime blue)
# ----------------------------------------------------------------------------

COLOURS = {
    "window":   "#0a1f38",
    "card":     "#123154",
    "accent":   "#2f9bff",
    "accent_light": "#5fb2ff",
    "text":     "#e8f2fc",
    "text_weak": "#8fb3d4",
    "success":  "#3fd68d",
    "error":    "#ff6b6b",
}


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.texts = load_texts()
        self.language = ctk.StringVar(value="de")
        self.language.trace_add("write", lambda *_: self.apply_texts())
        self.busy = False

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        # Optional: load CDSE credentials from a .env file next to this
        # script (needs python-dotenv; if it is missing, the login dialog
        # is shown instead when the oil mode runs).
        try:
            from pathlib import Path
            from dotenv import load_dotenv
            load_dotenv(Path(__file__).parent / ".env")
        except ImportError:
            pass

        self.title(self.texts["de"]["title"])
        self.configure(fg_color=COLOURS["window"])
        self.geometry("940x840")
        self.build_layout()

    # ---------- Layout ----------

    def build_layout(self):
        self.radios = []  # (widget, text key) for language switching

        # Header: title + language
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=18, pady=(16, 4))
        self.title_label = ctk.CTkLabel(
            header, text="", font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLOURS["text"])
        self.title_label.pack(side="left")
        self.lbl_language = ctk.CTkLabel(header, text="",
                                         text_color=COLOURS["text_weak"])
        self.lbl_language.pack(side="left", padx=(20, 6))
        self.cb_language = ctk.CTkComboBox(
            header, variable=self.language, state="readonly", width=80,
            values=sorted(self.texts.keys()),
            fg_color=COLOURS["window"], button_color=COLOURS["accent"],
            text_color=COLOURS["text"], border_color="#1f4a7a")
        self.cb_language.pack(side="left")

        # --- Card 1: Analysis (radio buttons, grouped by satellite) ---
        algo_frame = ctk.CTkFrame(self, fg_color=COLOURS["card"],
                                  corner_radius=16, border_width=1,
                                  border_color="#1f4a7a")
        self.title_algo = ctk.CTkLabel(
            algo_frame, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COLOURS["text"])
        self.title_algo.pack(anchor="w", padx=18, pady=(12, 2))
        algo_content = ctk.CTkFrame(algo_frame, fg_color="transparent")
        algo_content.pack(fill="x", padx=14, pady=(2, 12))

        self.mode = ctk.StringVar(value="overview")

        def radio_group(parent, heading):
            group = ctk.CTkFrame(parent, fg_color=COLOURS["window"],
                                 corner_radius=12)
            group.pack(side="left", padx=(0, 12), fill="y")
            ctk.CTkLabel(group, text=heading,
                         font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=COLOURS["accent"]).pack(
                anchor="w", padx=14, pady=(10, 2))
            return group

        # Sentinel-2 group (token-free)
        group_s2 = radio_group(algo_content, "Sentinel-2")
        for key, value in (("mode_overview", "overview"),
                           ("mode_algae", "algae"),
                           ("mode_turbidity", "turbidity"),
                           ("mode_ts", "ts")):
            rb = ctk.CTkRadioButton(
                group_s2, text="", variable=self.mode, value=value,
                fg_color=COLOURS["accent"], text_color=COLOURS["text"])
            rb.pack(anchor="w", padx=14, pady=3)
            self.radios.append((rb, key))

        # Sentinel-1 group (needs the CDSE login)
        group_s1 = radio_group(algo_content, "Sentinel-1")
        rb = ctk.CTkRadioButton(
            group_s1, text="", variable=self.mode, value="oil",
            fg_color=COLOURS["accent"], text_color=COLOURS["text"])
        rb.pack(anchor="w", padx=14, pady=3)
        self.radios.append((rb, "mode_oil"))

        # --- Card 2: Region & time range ---
        region_frame = ctk.CTkFrame(self, fg_color=COLOURS["card"],
                                    corner_radius=16, border_width=1,
                                    border_color="#1f4a7a")
        self.title_region = ctk.CTkLabel(
            region_frame, text="", font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COLOURS["text"])
        self.title_region.pack(anchor="w", padx=18, pady=(12, 2))
        grid = ctk.CTkFrame(region_frame, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(2, 12))
        grid.columnconfigure(1, weight=1)

        self.lbl_region = ctk.CTkLabel(grid, text="",
                                       text_color=COLOURS["text_weak"])
        self.region = ctk.StringVar()
        self.cb_region = ctk.CTkComboBox(
            grid, variable=self.region, state="readonly", values=[],
            width=340, fg_color=COLOURS["window"],
            button_color=COLOURS["accent"], text_color=COLOURS["text"],
            border_color="#1f4a7a", command=self.switch_bbox)

        self.lbl_bbox = ctk.CTkLabel(grid, text="",
                                     text_color=COLOURS["text_weak"])
        self.ent_bbox = ctk.CTkEntry(grid, width=340,
                                     fg_color=COLOURS["window"],
                                     text_color=COLOURS["text"],
                                     border_color="#1f4a7a")
        self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONS["baltic"]))

        self.lbl_from = ctk.CTkLabel(grid, text="",
                                     text_color=COLOURS["text_weak"])
        self.ent_from = ctk.CTkEntry(grid, width=120,
                                     fg_color=COLOURS["window"],
                                     text_color=COLOURS["text"],
                                     border_color="#1f4a7a")
        self.ent_from.insert(0, "2026-06-01")

        self.lbl_to = ctk.CTkLabel(grid, text="",
                                   text_color=COLOURS["text_weak"])
        self.ent_to = ctk.CTkEntry(grid, width=120,
                                   fg_color=COLOURS["window"],
                                   text_color=COLOURS["text"],
                                   border_color="#1f4a7a")
        self.ent_to.insert(0, "2026-09-30")

        self.lbl_clouds = ctk.CTkLabel(grid, text="",
                                       text_color=COLOURS["text_weak"])
        self.ent_clouds = ctk.CTkEntry(grid, width=80,
                                       fg_color=COLOURS["window"],
                                       text_color=COLOURS["text"],
                                       border_color="#1f4a7a")
        self.ent_clouds.insert(0, "20")

        rows = [
            (self.lbl_region, self.cb_region),
            (self.lbl_bbox, self.ent_bbox),
            (self.lbl_from, self.ent_from),
            (self.lbl_to, self.ent_to),
            (self.lbl_clouds, self.ent_clouds),
        ]
        for row, (label, widget) in enumerate(rows):
            label.grid(row=row, column=0, sticky="w", pady=4, padx=(4, 12))
            widget.grid(row=row, column=1, sticky="w", pady=4)

        algo_frame.pack(fill="x", padx=18, pady=(14, 6))
        region_frame.pack(fill="x", padx=18, pady=6)

        # --- Start button, status, progress, result, map ---
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=18, pady=(8, 4))
        self.btn_start = ctk.CTkButton(
            bar, text="", command=self.start, width=200, height=40,
            corner_radius=20, fg_color=COLOURS["accent"],
            hover_color=COLOURS["accent_light"],
            font=ctk.CTkFont(size=13, weight="bold"))
        self.btn_start.pack(side="left")
        self.status = ctk.CTkLabel(bar, text="",
                                   text_color=COLOURS["text_weak"])
        self.status.pack(side="left", padx=14)

        # Progress bar (0..1, filled by the analysis modules)
        self.progress = ctk.CTkProgressBar(
            self, height=10, progress_color=COLOURS["accent"],
            fg_color=COLOURS["card"], corner_radius=5)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=18, pady=(0, 4))

        self.result = ctk.CTkTextbox(self, height=110,
                                     fg_color=COLOURS["card"],
                                     corner_radius=12,
                                     text_color=COLOURS["text"])
        self.result.pack(fill="x", padx=18, pady=(4, 8))

        self.map_label = ctk.CTkLabel(self, text="")
        self.map_label.pack(pady=(0, 18))

        self.apply_texts()

    # ---------- Language switching ----------

    def apply_texts(self):
        """Switches all UI texts to the selected language."""
        t = self.texts.get(self.language.get(), self.texts["de"])
        self.title(t["title"])
        self.title_label.configure(text=t["title"])
        self.lbl_language.configure(text=t["language"])
        self.title_algo.configure(text=t["algorithm"])
        self.title_region.configure(text=t["region"])

        # Radio button texts (values like "overview"/"oil" are kept)
        for widget, key in self.radios:
            widget.configure(text=t[key])

        self.cb_region.configure(values=[
            t["region_baltic"], t["region_north_sea"], t["region_custom"]])
        self.cb_region.set({
            "baltic": t["region_baltic"],
            "north_sea": t["region_north_sea"],
            "custom": t["region_custom"],
        }[self.region.get() if self.region.get() in
          ("baltic", "north_sea", "custom") else "baltic"])

        self.lbl_region.configure(text=t["region"])
        self.lbl_bbox.configure(text=t["bbox_hint"])
        self.lbl_from.configure(text=t["date_from"])
        self.lbl_to.configure(text=t["date_to"])
        self.lbl_clouds.configure(text=t["clouds"])
        self.btn_start.configure(text=t["start"])

    def switch_bbox(self, _=None):
        t = self.texts.get(self.language.get(), self.texts["de"])
        chosen = self.cb_region.get()
        if chosen == t["region_baltic"]:
            self.ent_bbox.delete(0, "end")
            self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONS["baltic"]))
        elif chosen == t["region_north_sea"]:
            self.ent_bbox.delete(0, "end")
            self.ent_bbox.insert(0, ", ".join(str(x) for x in REGIONS["north_sea"]))
        # custom: leave the input free

    # ---------- Analysis (threads) ----------

    def log(self, message):
        self.after(0, lambda: self.status.configure(text=message))

    def report_progress(self, value):
        """Callback for the analysis modules (0..1), thread-safe."""
        self.after(0, lambda: self.progress.set(min(1.0, max(0.0, value))))

    def current_texts(self):
        return self.texts.get(self.language.get(), self.texts["de"])

    def start(self):
        if self.busy:
            t = self.current_texts()
            import tkinter.messagebox as mb
            mb.showinfo(t["hint"], t["hint_running"])
            return
        t = self.current_texts()
        try:
            bbox = [float(x) for x in self.ent_bbox.get().split(",")]
            if len(bbox) != 4:
                raise ValueError("4 values needed")
            max_cloud = float(self.ent_clouds.get())
        except ValueError:
            import tkinter.messagebox as mb
            mb.showerror(t["status_error"], t["bbox_hint"])
            return

        self.busy = True
        self.btn_start.configure(state="disabled")
        self.report_progress(0)
        threading.Thread(
            target=self.analysis_thread,
            args=(bbox, self.ent_from.get().strip(), self.ent_to.get().strip(),
                  max_cloud, self.mode.get(), t, self.report_progress),
            daemon=True,
        ).start()

    def analysis_thread(self, bbox, date_from, date_to, max_cloud, mode,
                        t, progress):
        try:
            if mode == "oil":
                outcome = oil_analyse(bbox, date_from, date_to,
                                      self.log, t, progress)
            elif mode == "ts":
                outcome = analyse_timeseries(bbox, date_from, date_to,
                                             max_cloud, self.log, t, progress)
            else:
                outcome = analyse_s2(bbox, date_from, date_to, max_cloud,
                                     mode, self.log, t, progress)
            summary, png_path = outcome
            self.after(0, self.finished, summary, png_path, t)
        except LoginRequired:
            # No valid token -> show the browser login, then retry
            self.after(0, self.login_dialog,
                       (bbox, date_from, date_to, max_cloud, mode, t, progress))
        except Exception as e:
            error = "".join(traceback.format_exception_only(type(e), e)).strip()
            self.after(0, self.failed, error, t)

    def _retry_analysis(self, args):
        threading.Thread(target=self.analysis_thread, args=args,
                         daemon=True).start()

    # ---------- Login (credentials input dialog) ----------

    def login_dialog(self, args):
        """Input dialog for the CDSE OAuth client.

        Shown when no credentials are configured (missing .env) or the
        token has expired. The user can save the credentials to .env
        so this dialog will not appear again.
        """
        t = self.current_texts()
        dialog = ctk.CTkToplevel(self)
        dialog.title(t["login_title"])
        dialog.geometry("480x360")
        dialog.grab_set()  # modal: block the background

        ctk.CTkLabel(dialog, text=t["login_info"], wraplength=420,
                     justify="left").pack(padx=16, pady=(14, 6))

        ent_id = ctk.CTkEntry(dialog, width=340,
                              placeholder_text=t["login_client_id"])
        ent_id.pack(pady=4)
        ent_secret = ctk.CTkEntry(dialog, width=340, show="*",
                                  placeholder_text=t["login_client_secret"])
        ent_secret.pack(pady=4)

        save_to_env = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(dialog, text=t["login_save_env"],
                        variable=save_to_env).pack(pady=6)

        error_label = ctk.CTkLabel(dialog, text="",
                                   text_color=COLOURS["error"])
        error_label.pack()

        def ok(_event=None):
            client_id = ent_id.get().strip()
            client_secret = ent_secret.get().strip()
            if not client_id or not client_secret:
                error_label.configure(text=t["login_failed"])
                return
            try:
                get_access_token({"client_id": client_id,
                                  "client_secret": client_secret})
            except Exception:
                error_label.configure(text=t["login_failed"])
                return
            if save_to_env.get():
                try:
                    save_credentials_to_env(client_id, client_secret)
                except OSError:
                    pass  # saving failed -> works for this session anyway
            dialog.destroy()
            self._retry_analysis(args)

        ctk.CTkButton(dialog, text=t["login_ok"], command=ok).pack(pady=10)
        dialog.bind("<Return>", ok)

    # ---------- Results ----------

    def finished(self, summary, png_path, t):
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        self.result.insert("1.0", f"{t['summary']}:\n{summary}")
        self.status.configure(text=t["status_done"],
                              text_color=COLOURS["success"])
        self.progress.set(1.0)
        self.show_map(png_path)
        self.busy = False
        self.btn_start.configure(state="normal")

    def failed(self, error, t):
        self.status.configure(text=t["status_error"],
                              text_color=COLOURS["error"])
        import tkinter.messagebox as mb
        mb.showerror(t["status_error"], error)
        self.busy = False
        self.btn_start.configure(state="normal")

    def show_map(self, path):
        image = tk.PhotoImage(file=path)
        factor = max(1, image.width() // 800 + 1)
        image = image.subsample(factor, factor)
        self.map_label.configure(image=image)
        self.map_label.image = image  # keep a reference!


if __name__ == "__main__":
    app = App()
    app.mainloop()