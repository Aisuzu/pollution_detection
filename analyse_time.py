"""
analyse_zeitreihe.py – Verschmutzungs-Trends ueber einen Zeitraum.

Teilt den Zeitraum in bis zu MAX_SZENEN gleich grosse Fenster (z. B.
monatlich), sucht pro Fenster die wolkiermste Sentinel-2-Szene und
berechnet Algen- (NDCI) und Truebungs-Anteil (NDTI). Daraus entsteht
ein Trend-Chart und ein Urteil (steigend / fallend / stabil).

Wird von meer_gui.py importiert; standalone testbar via __main__.
Basiert auf analyse_s2 (token-frei, AWS STAC).

Installation:
  pip install requests rasterio matplotlib numpy
"""

import datetime

import numpy as np

from analyse_s2 import suche_besteszene, hole_baender

MAX_SZENEN = 6  # mehr Szenen = laengere Laufzeit (je Szene ~10-30 s)


def zeitraum_fenster(von, bis, anzahl):
    """Teilt [von, bis] in 'anzahl' gleich grosse Teilfenster (ISO-Daten)."""
    d_von = datetime.date.fromisoformat(von)
    d_bis = datetime.date.fromisoformat(bis)
    gesamt = max(1, (d_bis - d_von).days)
    schritt = max(1, gesamt // anzahl)
    fenster = []
    start = d_von
    while start <= d_bis:
        ende = min(d_bis, start + datetime.timedelta(days=schritt - 1))
        fenster.append((start.isoformat(), ende.isoformat()))
        start = ende + datetime.timedelta(days=1)
    return fenster


def _anteile(bbox, von, bis, wolke, log):
    """Liefert (datum, algen_prozent, truebung_prozent) fuer ein Fenster."""
    item = suche_besteszene(bbox, f"{von}T00:00:00Z/{bis}T23:59:59Z",
                            wolke, log)
    baender, _, _ = hole_baender(item, bbox, log)
    rot, gruen = baender["B04"], baender["B03"]
    b05, b08 = baender["B05"], baender["B08"]
    eps = 1e-9
    ndwi = (gruen - b08) / (gruen + b08 + eps)
    ndci = (b05 - rot) / (b05 + rot + eps)
    ndti = (rot - gruen) / (rot + gruen + eps)

    gueltig = ~np.isin(baender["SCL"], [3, 8, 9, 10])
    wasser = (ndwi > 0.0) & gueltig
    wasser_px = wasser.sum()
    if wasser_px == 0:
        raise RuntimeError("Kein Wasser erkannt")
    algen = 100 * (wasser & (ndci > 0.05)).sum() / wasser_px
    truebung = 100 * (wasser & (ndti > 0.05)).sum() / wasser_px
    return item["properties"].get("datetime", "")[:10], algen, truebung


def analysiere_zeitreihe(bbox, von, bis, wolke, log, texts, fortschritt=None):
    """Zeitreihen-Analyse. Liefert (zusammenfassung, png_pfad).

    fortschritt: optionaler Callback (0..1), einer Meldung pro Fenster.
    """
    log(texts["status_search"])
    fenster_liste = zeitraum_fenster(von, bis, MAX_SZENEN)
    punkte = []
    for nr, (f_von, f_bis) in enumerate(fenster_liste, 1):
        try:
            datum, algen, truebung = _anteile(bbox, f_von, f_bis, wolke, log)
            punkte.append((datum, algen, truebung))
        except Exception as e:
            log(f"Fenster {f_von}..{f_bis} uebersprungen: {e}")
        if fortschritt:
            fortschritt(0.9 * nr / len(fenster_liste))

    if len(punkte) < 2:
        raise RuntimeError("Zu wenige verwertbare Szenen fuer einen Trend "
                           "(Zeitraum oder Bewoelkungsgrenze erweitern).")
    punkte.sort()

    # Trend: Mittelwerte der ersten vs. zweiten Haelfte vergleichen
    halb = len(punkte) // 2
    gesamt = [a + t for _, a, t in punkte]
    erster, zweiter = sum(gesamt[:halb]) / halb, sum(gesamt[halb:]) / (len(punkte) - halb)
    delta = zweiter - erster
    if delta > 2:
        trend = texts["trend_rising"]
    elif delta < -2:
        trend = texts["trend_falling"]
    else:
        trend = texts["trend_stable"]

    zeilen = [f"{d}: {texts['mode_algae'].split(' (')[0]} {a:.1f} %, "
              f"{texts['mode_turbidity'].split(' (')[0]} {t:.1f} %"
              for d, a, t in punkte]
    zusammenfassung = "\n".join(zeilen) + f"\n--> {trend}"

    # Trend-Chart
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    daten = [p[0] for p in punkte]
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(daten, [p[1] for p in punkte], marker="o",
            color="#2f9bff", label=texts["mode_algae"].split(" (")[0])
    ax.plot(daten, [p[2] for p in punkte], marker="s",
            color="#c9a227", label=texts["mode_turbidity"].split(" (")[0])
    ax.set_ylabel("%")
    ax.set_title(texts["ts_title"])
    ax.legend()
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    plt.tight_layout()

    png_pfad = "karte_trend.png"
    plt.savefig(png_pfad, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return zusammenfassung, png_pfad


if __name__ == "__main__":
    # Standalone-Test ohne GUI
    from analyse_s2 import REGIONEN
    TEXTS = {
        "status_search": "Suche ...",
        "mode_algae": "Algenbluete (NDCI)",
        "mode_turbidity": "Truebung (NDTI)",
        "ts_title": "Verschmutzungs-Trend",
        "trend_rising": "Trend: steigend", "trend_falling": "Trend: fallend",
        "trend_stable": "Trend: stabil",
    }
    print(analysiere_zeitreihe(REGIONEN["ostsee"], "2026-04-01",
                               "2026-10-31", 20, print, TEXTS))