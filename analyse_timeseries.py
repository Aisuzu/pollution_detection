"""
analyse_timeseries.py – pollution trends over a time period.

Splits the period into up to MAX_SCENES equally sized windows (e.g.
monthly), finds the least cloudy Sentinel-2 scene per window and
computes the algae (NDCI) and turbidity (NDTI) shares. From that it
builds a trend chart and a verdict (increasing / decreasing / stable).

Imported by meer_gui.py; standalone testable via __main__.
Based on analyse_s2 (token-free, AWS STAC).

Install:
  pip install requests rasterio matplotlib numpy
"""

import datetime

import numpy as np

from analyse_s2 import find_best_scene, fetch_bands

MAX_SCENES = 6  # more scenes = longer runtime (~10-30 s per scene)


def split_period(date_from, date_to, count):
    """Splits [date_from, date_to] into 'count' equally sized windows (ISO dates)."""
    start_date = datetime.date.fromisoformat(date_from)
    end_date = datetime.date.fromisoformat(date_to)
    total = max(1, (end_date - start_date).days)
    step = max(1, total // count)
    windows = []
    start = start_date
    while start <= end_date:
        end = min(end_date, start + datetime.timedelta(days=step - 1))
        windows.append((start.isoformat(), end.isoformat()))
        start = end + datetime.timedelta(days=1)
    return windows


def _shares(bbox, date_from, date_to, max_cloud, log):
    """Returns (date, algae_percent, turbidity_percent) for one window."""
    item = find_best_scene(bbox, f"{date_from}T00:00:00Z/{date_to}T23:59:59Z",
                           max_cloud, log)
    bands, _, _ = fetch_bands(item, bbox, log)
    red, green = bands["B04"], bands["B03"]
    b05, b08 = bands["B05"], bands["B08"]
    eps = 1e-9
    ndwi = (green - b08) / (green + b08 + eps)
    ndci = (b05 - red) / (b05 + red + eps)
    ndti = (red - green) / (red + green + eps)

    valid = ~np.isin(bands["SCL"], [3, 8, 9, 10])
    water = (ndwi > 0.0) & valid
    water_px = water.sum()
    if water_px == 0:
        raise RuntimeError("No water detected")
    algae = 100 * (water & (ndci > 0.05)).sum() / water_px
    turbidity = 100 * (water & (ndti > 0.05)).sum() / water_px
    return item["properties"].get("datetime", "")[:10], algae, turbidity


def analyse_timeseries(bbox, date_from, date_to, max_cloud, log, texts,
                       progress=None):
    """Time series analysis. Returns (summary, png_path).

    progress: optional callback (0..1), one report per window.
    """
    log(texts["status_search"])
    windows = split_period(date_from, date_to, MAX_SCENES)
    points = []
    for count, (win_from, win_to) in enumerate(windows, 1):
        try:
            date, algae, turbidity = _shares(bbox, win_from, win_to,
                                             max_cloud, log)
            points.append((date, algae, turbidity))
        except Exception as e:
            log(f"Window {win_from}..{win_to} skipped: {e}")
        if progress:
            progress(0.9 * count / len(windows))

    if len(points) < 2:
        raise RuntimeError("Too few usable scenes for a trend "
                           "(extend the time range or the cloud limit).")
    points.sort()

    # Trend: compare the means of the first vs. second half
    half = len(points) // 2
    totals = [a + t for _, a, t in points]
    first_half = sum(totals[:half]) / half
    second_half = sum(totals[half:]) / (len(points) - half)
    delta = second_half - first_half
    if delta > 2:
        trend = texts["trend_rising"]
    elif delta < -2:
        trend = texts["trend_falling"]
    else:
        trend = texts["trend_stable"]

    lines = [f"{d}: {texts['mode_algae'].split(' (')[0]} {a:.1f} %, "
             f"{texts['mode_turbidity'].split(' (')[0]} {t:.1f} %"
             for d, a, t in points]
    summary = "\n".join(lines) + f"\n--> {trend}"

    # Trend chart
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    dates = [p[0] for p in points]
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(dates, [p[1] for p in points], marker="o",
            color="#2f9bff", label=texts["mode_algae"].split(" (")[0])
    ax.plot(dates, [p[2] for p in points], marker="s",
            color="#c9a227", label=texts["mode_turbidity"].split(" (")[0])
    ax.set_ylabel("%")
    ax.set_title(texts["ts_title"])
    ax.legend()
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    plt.tight_layout()

    png_path = "map_trend.png"
    plt.savefig(png_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return summary, png_path


if __name__ == "__main__":
    # Standalone test without a GUI
    from analyse_s2 import REGIONS
    TEXTS = {
        "status_search": "Searching ...",
        "mode_algae": "Algae bloom (NDCI)",
        "mode_turbidity": "Turbidity (NDTI)",
        "ts_title": "Pollution trend",
        "trend_rising": "Trend: increasing", "trend_falling": "Trend: decreasing",
        "trend_stable": "Trend: stable",
    }
    print(analyse_timeseries(REGIONS["baltic"], "2026-04-01",
                             "2026-10-31", 20, print, TEXTS))