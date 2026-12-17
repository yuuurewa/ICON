from eccodes import codes_grib_new_from_file, codes_get, codes_get_double_element, codes_release
import os
import numpy as np
import matplotlib.pyplot as plt
from lib.cosmo import ModelData, select_path
from lib.map import BasePlot
from helpers import set_paths
from datetime import datetime, timedelta
import locale
from collections import defaultdict
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.ticker import FixedLocator
import json
import time
from multiprocessing import Pool, cpu_count
import sys
from transliterate import translit
from pathlib import Path
from matplotlib.offsetbox import OffsetImage, AnnotationBbox

locale.setlocale(locale.LC_TIME, "ru_RU.UTF-8")

GRID_CONFIG = {
    "ICON_6.6": {
        "suffix_s": "m",
        "suffix_pl": "p",
        "suffix_z": "h",

        "S_MAP": {"totprec": 0, "ws10": 5, "vmax10": 11, "pmsl": 10, "htop_con": 2, "hbas_con": 1, "td2m": 9, "u10": 3,
         "v10": 4, "t2m": 8, "snow_gsp": 7, "snow_con": 6},

        "PL_MAP": {"T925": 3, "T850": 2, "U500": 4, "V500": 8, "U700": 5, "V700": 9, "U850": 6, "V850": 10},

        "Z_MAP": {"U500m": 0, "V500m": 1}
    },

    "ICON_2.2": {
        "suffix_s": "s",
        "suffix_pl": "pl",
        "suffix_z": "z",

        "S_MAP": {"totprec": 13, "ws10": 58, "vmax10": 65, "pmsl": 63, "htop_con": 5, "hbas_con": 4, "td2m": 62,
                  "htop": 68, "hbas": 67, "CLCL": 0, "CLCM": 1, "CLCH": 2, "u10": 56, "v10": 57, "t2m": 61,
                  "snow_gsp": 11, "snow_con": 7},

        "PL_MAP": {"T925": 4, "T850": 3, "U500": 15, "V500": 22, "U700": 16, "V700": 23, "U850": 17, "V850": 24},

        "Z_MAP": {"U500m": 11, "V500m": 24}
    }
}

C_MAP = {"HSURF": 0}
TP_MAP = {"TP": 13}
CCL_IDS = (260257, 500098)
H_ID = 3008
LAYERS = 65
W, H = 3507, 2481

MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]


def detect_grid_type(path):
    test_file = f"{path}/lgfff00000000s.grb"
    with open(test_file, "rb") as f:
        gid = codes_grib_new_from_file(f)
        if gid is not None:
            try:
                npoints = codes_get(gid, "numberOfPoints")
                grid_type = codes_get(gid, "gridType")
                codes_release(gid)

                if npoints == 301500 and grid_type == "rotated_ll":
                    return "ICON_2.2"
                elif npoints == 1127061 and grid_type == "regular_ll":
                    return "ICON_6.6"
                else:
                    print(f"Неизвестная сетка: npoints={npoints}, gridType={grid_type}")
                    return "unknown"
            except:
                codes_release(gid)
                return "unknown"
    return "unknown"


def get_filename(path, prefix, suffix, hour, day=0):
    return os.path.join(path, f"{prefix}{day:02d}{hour:02d}0000{suffix}.grb")


def get_point_index(model, lat, lon):
    if hasattr(model.lats, 'values'):
        lats = model.lats.values
        lons = model.lons.values
    else:
        lats = model.lats
        lons = model.lons

    if lats.ndim == 2:
        lats_2d = lats
        lons_2d = lons
        nx = lats.shape[1]
    else:
        lats_2d, lons_2d = np.meshgrid(lats, lons, indexing='ij')
        if hasattr(model, 'Nx'):
            nx = model.Nx
        else:
            nx = len(lons)

    dist = (lats_2d - lat) ** 2 + (lons_2d - lon) ** 2
    y, x = np.unravel_index(np.argmin(dist), dist.shape)
    idx = y * nx + x
    return y, x, idx, nx


def get_start_date(path):
    with open(f"{path}/lgfff00000000s.grb", "rb") as f:
        gid = codes_grib_new_from_file(f)
        y, m, d, h = codes_get(gid, "year"), codes_get(gid, "month"), codes_get(gid, "day"), codes_get(gid,
                                                                                                       "dataTime") // 100
        codes_release(gid)
    return datetime(y, m, d, h)


def read_file_point(grib_file, msg_map, idx):
    result, wanted = {}, set(msg_map.values())
    msg_to_name = {v: k for k, v in msg_map.items()}
    with open(grib_file, "rb") as f:
        msg_no = 0
        while wanted:
            gid = codes_grib_new_from_file(f)
            if gid is None: break
            try:
                if msg_no in wanted:
                    result[msg_to_name[msg_no]] = codes_get_double_element(gid, "values", idx)
                    wanted.remove(msg_no)
            finally:
                codes_release(gid)
            msg_no += 1
    return result


def load_series(path, prefix, suffix, msg_map, idx, nx, hours=49, step=1, is_prec=False, y=None, x=None, ny=None):
    hours_list = range(0, hours, step)
    num_files = len(hours_list)

    if is_prec:
        series = []
        for idx_time, h in enumerate(hours_list):
            fname = get_filename(path, prefix, suffix, h % 24, h // 24)
            window = np.full((3, 3), np.nan, dtype=np.float32)
            with open(fname, "rb") as f:
                msg_no = 0
                while True:
                    gid = codes_grib_new_from_file(f)
                    if gid is None: break
                    try:
                        if msg_no == msg_map["totprec"]:
                            for dy in (-1, 0, 1):
                                for dx in (-1, 0, 1):
                                    idx2 = (y + dy) * nx + (x + dx)
                                    window[dy + 1, dx + 1] = codes_get_double_element(gid, "values", idx2)
                            break
                    finally:
                        codes_release(gid)
                    msg_no += 1
            series.append(window)
        return np.array(series, dtype=np.float32)

    elif msg_map == "ccl_h":
        ccl_all = np.empty((num_files, LAYERS), dtype=np.float32)
        h_all = np.empty((num_files, LAYERS), dtype=np.float32)
        for idx_time, h in enumerate(hours_list):
            fname = get_filename(path, prefix, suffix, h % 24, h // 24)
            ccl = np.full(LAYERS, np.nan, dtype=np.float32)
            h_vals = np.full(LAYERS, np.nan, dtype=np.float32)
            with open(fname, "rb") as f:
                while True:
                    gid = codes_grib_new_from_file(f)
                    if gid is None:
                        break
                    try:
                        pid = codes_get(gid, "paramId")
                        level = codes_get(gid, "topLevel") - 1
                        if level < LAYERS:
                            if pid in CCL_IDS:
                                ccl[level] = codes_get_double_element(gid, "values", idx)
                            elif pid == H_ID:
                                h_vals[level] = codes_get_double_element(gid, "values", idx)
                    finally:
                        codes_release(gid)
            ccl_all[idx_time] = ccl
            h_all[idx_time] = h_vals
        return ccl_all, h_all

    else:
        data = {name: np.empty(num_files, dtype=np.float32) for name in msg_map}
        for idx_time, h in enumerate(hours_list):
            fname = get_filename(path, prefix, suffix, h % 24, h // 24)
            point = read_file_point(fname, msg_map, idx)
            for name, val in point.items():
                data[name][idx_time] = val
        return data


def cloud_to_score(cloud):
    score = np.full_like(cloud, 10, dtype=int)
    score[np.isnan(cloud)] = 10
    bins = [0, 5, 15, 25, 35, 45, 55, 65, 75, 85, 95, 101]
    for i in range(10):
        score[(cloud >= bins[i]) & (cloud < bins[i + 1])] = i
    return score


def get_color(score):
    return ["#FFFFFF", "#DCEEFF", "#DCEEFF", "#DCEEFF", "#A4CEFF", "#A4CEFF",
            "#5F9EF5", "#5F9EF5", "#2E6FD1", "#2E6FD1", "#003D99"][int(score)] if not np.isnan(score) else "#FFFFFF"


def clean_cloud(arr):
    arr = np.array(arr, dtype=float)
    arr[(arr < 0) | (arr > 12000.001)] = np.nan
    return arr


def compute_tprec(series):
    tprec = np.zeros_like(series)
    tprec[0] = series[0]
    for i in range(1, len(series)):
        tprec[i] = series[i] - series[i - 1]
    return tprec


def px(x, y, w, h):
    return [
        x / W,
        y / H,
        w / W,
        h / H
    ]


def setup_axes(fig):
    pos = {
        "header": (274, 2322, 3030, 158),
        "wind": (274, 1908, 3025, 416),
        "temp": (274, 1608, 3025, 300),
        "cloud": (274, 1111, 3025, 416),
        "vngo": (274, 1041, 3025, 70),
        "press": (274, 671, 3025, 370),
        "wind10m": (274, 580, 3025, 92),
        "ground": (274, 230, 3025, 350),
        "prec": (274, 180, 3025, 50),
        "legend": (274, 80, 3025, 140),
    }
    axes = {}
    for name, p in pos.items():
        ax = fig.add_axes(px(*p))
        if name == 'header':
            ax.axis("off")
        elif name == 'legend':
            ax.set_yticks([])
        axes[name] = ax
    return axes


def setup_header(ax, start_date, grid_type, station_name, header_coords):
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.add_patch(plt.Rectangle((0, 0.01), 0.999, 1, fill=False, linewidth=1))
    ax.plot([0.3, 0.3], [0.5, 1], 'k', lw=1)
    ax.plot([0.7, 0.7], [0.5, 1], 'k', lw=1)
    ax.plot([0, 1], [0.5, 0.5], 'k', lw=1)
    if station_name == 'Ельцовка':
        ax.text(0.15, 0.75, "", ha="center", va="center")
    else:
        ax.text(0.15, 0.75, f"{header_coords}", ha="center", va="center")
    ax.text(0.5, 0.75, station_name, ha="center", va="center")

    if grid_type == "ICON_2.2":
        grid_name = "ICON 2.2 км"
    else:
        grid_name = "ICON 6.6 км"

    ax.text(0.85, 0.75, grid_name, ha="center", va="center")

    date_text = f"{start_date.day} {MONTHS[start_date.month - 1]} {start_date.year}"

    ax.text(
        0.5,
        0.25,
        f"{date_text} {start_date.hour:02d} UTC",
        ha="center",
        va="center"
    )


def setup_common_axes(axes_list, start_date, ticks_3h):
    labels = [
        (
            f"{dt.day} {MONTHS[dt.month - 1]}"
            if dt.hour == 0
            else str(dt.hour)
        )
        for dt in [
            start_date + timedelta(hours=int(t))
            for t in ticks_3h
        ]
    ]

    ticks_24h = np.arange((24 - start_date.hour) % 24, 49, 24)

    for ax in axes_list:
        ax.set_xlim(-0.5, 48.5)
        ax.set_xticks(ticks_3h)
        ax.set_xticklabels(labels, fontsize=8)

        ax.grid(which='major', axis='x', linestyle='--', linewidth=0.5, alpha=0.7, color='k')

        for x in ticks_24h:
            ax.axvline(x=x, color='black', linestyle='--', linewidth=1, alpha=0.7, zorder=10)

def draw_snowflakes(fig):
    snowflakes = [
        # Левая сторона
        (0.01, 0.1, 14),
        (0.035, 0.19, 19),
        (0.020, 0.30, 15),
        (0.035, 0.42, 21),
        (0.020, 0.54, 13),
        (0.035, 0.66, 18),
        (0.020, 0.78, 15),
        (0.035, 0.90, 20),

        # Правая сторона
        (0.975, 0.08, 18),
        (0.965, 0.19, 13),
        (0.980, 0.30, 20),
        (0.965, 0.42, 15),
        (0.980, 0.54, 19),
        (0.965, 0.66, 14),
        (0.980, 0.78, 21),
        (0.965, 0.90, 16),
    ]
    for x, y, size in snowflakes:
        fig.text(
            x, y, '❄',
            fontsize=size,
            color='#8BBDE0',
            alpha=0.8,
            ha='center',
            va='center',
            zorder=-1
        )

def draw_christmas_tree(fig):
    img = plt.imread(f"{Path(__file__).resolve().parent}/tree.png")
    imagebox = OffsetImage(img, zoom=0.08)
    ab = AnnotationBbox(imagebox, (0.035, 0.08), xycoords='figure fraction', frameon=False, box_alignment=(0.5, 0.5),
                        zorder=-2)
    fig.add_artist(ab)

def draw_meteogram(path, lat, lon, station_name, header_coords, output_dir=None, grid_type=None):
    if grid_type is None:
        grid_type = detect_grid_type(path)

    if grid_type == "unknown":
        print(f"Не удалось определить тип сетки для {path}, пропускаем")
        return

    select_path(path, "lgfff")
    model = ModelData()
    y, x, idx, nx = get_point_index(model, lat, lon)
    start_date = get_start_date(path)
    season = "warm" if 4 <= start_date.month <= 9 else "cold"
    config = GRID_CONFIG[grid_type]

    series_s = load_series(path, "lgfff", config["suffix_s"], config["S_MAP"], idx, nx)
    series_pl = load_series(path, "lgfff", config["suffix_pl"], config["PL_MAP"], idx, nx)
    series_z = load_series(path, "lgfff", config["suffix_z"], config["Z_MAP"], idx, nx)

    if hasattr(model.lats, 'values'):
        ny = model.lats.values.shape[0] if model.lats.values.ndim == 2 else len(model.lats.values)
    else:
        ny = model.lats.shape[0] if model.lats.ndim == 2 else len(model.lats)

    prec_series = load_series(path, "lgfff", config["suffix_s"], config["S_MAP"], idx, nx, is_prec=True,
                              y=y, x=x, ny=ny)
    hsurf = read_file_point(f"{path}/lgfff00000000c.grb", C_MAP, idx)["HSURF"]
    tp = load_series(path, "lgfff", "s", TP_MAP, idx, nx, step=3)
    ccl_profile, h_profile = load_series(path, "lgfff", "clc", "ccl_h", idx, nx)

    time = np.arange(49)
    ticks_3h = np.arange(0, 49, 3)

    fig = plt.figure(figsize=(11.69, 8.27), dpi=300)
    axes = setup_axes(fig)
    draw_snowflakes(fig)
    draw_christmas_tree(fig)
    setup_header(axes['header'], start_date, grid_type, station_name, header_coords)

    # ===== ВЕТЕР =====
    levels = {"500m": 0, "850": 1, "700": 2, "500": 3}
    ax = axes['wind']

    for level in levels:
        u = series_z["U500m"] if level == "500m" else series_pl[f"U{level}"]
        v = series_z["V500m"] if level == "500m" else series_pl[f"V{level}"]
        ax.barbs(time, np.full_like(time, levels[level]), 1.94384 * u, 1.94384 * v, length=5, linewidth=0.5,
                 sizes={'spacing': 0.18})

    ax.set(xlim=(-0.5, 48.5), ylim=(-0.7, max(levels.values()) + 0.7), xticks=ticks_3h, xticklabels=[])
    ax.set_yticks(list(levels.values()))
    ax.set_yticklabels(['500 м', '850 гПа', '700 гПа', '500 гПа'], fontsize=8)
    ax.tick_params(axis='y', labelsize=8)

    ax_wind_right = ax.twinx()
    ax_wind_right.set_ylim(ax.get_ylim())
    ax_wind_right.set_yticks(ax.get_yticks())
    ax_wind_right.set_yticklabels(ax.get_yticklabels())
    ax_wind_right.tick_params(axis='y', labelsize=8)

    # ===== ТЕМПЕРАТУРА =====
    ax = axes['temp']
    ax.plot(time, series_s["t2m"] - 273, 'r')
    ax.plot(time, series_pl["T925"] - 273, color='orangered', linestyle='-.')
    ax.plot(time, series_pl["T850"] - 273, color='darkorange', linestyle=(0, (10, 5)))

    t2m = series_s["t2m"] - 273
    t925 = series_pl["T925"] - 273
    t850 = series_pl["T850"] - 273

    temp_min = np.nanmin([t2m.min(), t925.min(), t850.min()])
    temp_max = np.nanmax([t2m.max(), t925.max(), t850.max()])
    ymin = np.floor((temp_min - 10) / 5) * 5
    ymax = np.ceil((temp_max + 10) / 5) * 5

    ax.set(xlim=(-0.5, 48.5), xticks=ticks_3h, xticklabels=[], ylim=(ymin, ymax))
    ax.tick_params(axis='y', labelsize=8)
    ax.yaxis.set_minor_locator(FixedLocator(np.arange(ymin, ymax + 1, 5)))
    ax.grid(which='major', axis='y', linestyle='--', linewidth=0.5, color='k', alpha=0.8)
    ax.axhline(y=0, color='k', linestyle='-', linewidth=0.5, alpha=0.7)
    ax.set_xticks(np.arange(0, 49, 1), minor=True)

    ax_temp_right = ax.twinx()
    ax_temp_right.set_ylim(ax.get_ylim())
    ax_temp_right.tick_params(axis='y', labelsize=8)
    ax_temp_right.yaxis.set_minor_locator(FixedLocator(np.arange(ymin, ymax + 1, 5)))

    # ===== ОБЛАЧНОСТЬ =====
    ax = axes['cloud']

    ax.set(xlim=(-0.5, 48.5), ylim=(0, 12), xticklabels=[])
    ax.tick_params(axis='y', labelsize=8)

    if grid_type == 'ICON_2.2':
        width = 1
        dx = 0.5
    else:
        width = 0.5
        dx = 0.25

    for t in range(ccl_profile.shape[0] - 1):
        for z0 in range(12):
            vals = ccl_profile[t][(h_profile[t] / 1000 > z0) & (h_profile[t] / 1000 <= z0 + 1)]
            vals = vals[vals >= 5]
            if len(vals):
                ax.bar(t + dx, 1.0, bottom=z0, width=width,
                       color=get_color(cloud_to_score(vals.mean())), edgecolor="none", zorder=0)

    if grid_type == "ICON_6.6":
        hbas_con = clean_cloud(series_s["hbas_con"]) - hsurf
        htop_con = clean_cloud(series_s["htop_con"]) - hsurf
        hbas_con_km = hbas_con / 1000
        htop_con_km = htop_con / 1000
        ax.bar(time + 0.75, (htop_con_km - hbas_con_km),
               bottom=hbas_con_km, width=width, facecolor='none', alpha=0.6,
               edgecolor='darkorange', linewidth=1, hatch='\\\\\\\\')

    ax_cloud_right = ax.twinx()
    ax_cloud_right.set_ylim(ax.get_ylim())
    ax_cloud_right.tick_params(axis='y', labelsize=8)
    ax = axes["vngo"]

    lowest_height = np.full(len(time), np.nan)

    for hour in range(len(time)):

        mask = (
                (h_profile[hour] > 0) &
                (h_profile[hour] <= 1000) &
                np.isfinite(h_profile[hour]) &
                np.isfinite(ccl_profile[hour]) &
                (ccl_profile[hour] >= 5)
        )

        idx = np.where(mask)[0]

        if len(idx):
            lowest_idx = idx[np.argmin(h_profile[hour, idx])]
            lowest_height[hour] = h_profile[hour, lowest_idx]

    for i, height in enumerate(lowest_height[:-1]):
        if np.isfinite(height):
            value = int(round(height / 50) * 50)

            if value == 0:
                value_text = "<50"
            elif value == 1000:
                value_text = "950"
            else:
                value_text = str(value)

            ax.text(
                i + 0.25,
                0.5,
                value_text,
                fontsize=7,
                ha="center",
                va="center",
                rotation=45
            )

    ax.set(
        xlim=(-.5, 48.5),
        ylim=(0, 1),
        xticks=ticks_3h,
        xticklabels=[],
        yticks=[]
    )

    # ===== ДАВЛЕНИЕ =====
    ax = axes['press']

    pmsl = series_s["pmsl"] / 100

    ax.plot(time, pmsl, 'k', linewidth=1.7)

    idx_min = np.nanargmin(pmsl)
    idx_max = np.nanargmax(pmsl)

    for idx, value, va, shift in [
        (idx_max, pmsl[idx_max], "bottom", 2),
        (idx_min, pmsl[idx_min], "top", -2)
    ]:
        dx = 0.5 if idx == 0 else (-0.5 if idx == 48 else 0)
        x_pos = idx + dx
        ax.text(x_pos, value + shift, f"{value:.0f}",  ha="center", va=va, fontsize=8, color="black",
                bbox=dict(
                facecolor="white",
                edgecolor="black",
                linewidth=1,
                boxstyle="round,pad=0.25",
                alpha=0.5
            ),
            zorder=20)

    ax.plot(time[idx_max], pmsl[idx_max], "ko", markersize=2, zorder=21)
    ax.plot(time[idx_min], pmsl[idx_min], "ko", markersize=2, zorder=21)

    press_min = np.nanmin(pmsl)
    press_max = np.nanmax(pmsl)

    ymin = np.floor((press_min - 10) / 5) * 5
    ymax = np.ceil((press_max + 10) / 5) * 5

    ax.barbs(time, np.full_like(time, ymin), 1.94384 * series_s["u10"], 1.94384 * series_s["v10"], length=5,
             linewidth=0.5, sizes={'spacing': 0.18})

    major_ticks = np.arange(ymin - 10, ymax + 1, 10, dtype=int)
    minor_ticks = np.arange(ymin - 5, ymax, 10)

    ax.set(xlim=(-0.5, 48.5), ylim=(ymin-10, ymax), xticklabels=[], yticks=major_ticks,
           yticklabels=[str(t) for t in major_ticks])

    ax.yaxis.set_minor_locator(FixedLocator(minor_ticks))
    ax.tick_params(axis='y', which='major', length=6)
    ax.tick_params(axis='y', which='minor', length=3)
    ax.tick_params(axis='y', labelsize=8)

    ax.grid(which='major', axis='y', linestyle='--', linewidth=0.5, color='k',alpha=0.8)

    # Правая ось
    ax_press_right = ax.twinx()
    ax_press_right.set_ylim(ymin-10, ymax)
    ax_press_right.set_yticks(major_ticks)
    ax_press_right.set_yticklabels([str(t) for t in major_ticks])

    ax_press_right.yaxis.set_minor_locator(FixedLocator(np.arange(ymin - 5, ymax + 1, 10)))

    ax_press_right.tick_params(axis='y', which='major', length=6)
    ax_press_right.tick_params(axis='y', which='minor', length=3)
    ax_press_right.tick_params(axis='y', labelsize=8)

    # ===== ВЕТЕР 10М =====
    ax = axes['wind10m']
    ws10, vmax10 = np.round(series_s["ws10"]).astype(int), np.round(series_s["vmax10"]).astype(int)
    for i, (w, g) in enumerate(zip(ws10, vmax10)):
        ax.text(i, 0.65, str(w), fontsize=7, ha='center')
        ax.text(i, 0.15, str(g), fontsize=7, ha='center')
    ax.set(xlim=(-0.5, 48.5), xticks=ticks_3h, xticklabels=[], ylim=(0, 1), yticks=[])
    ax.axhline(y=0.5, color='k', linestyle='-', linewidth=0.5)

    # ===== ПРИЗЕМНЫЙ СЛОЙ =====
    ax = axes['ground']

    ax.set_ylim(0, 20)  # было 20, стало 15
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)
    ax.spines["right"].set_visible(False)

    tprec = compute_tprec(series_s["totprec"])
    tprec_plot = np.where(np.round(tprec, 1) < 0.1, np.nan, tprec)
    tprec_clipped = np.clip(tprec_plot, None, 15)

    ax.bar(time+0.5, tprec_clipped, width=1, color="green", alpha=0.8,
                  edgecolor='k', linewidth=0.5, zorder=3)

    snow = compute_tprec(series_s["snow_gsp"] + series_s["snow_con"])
    snow = np.where(np.round(snow, 1) < 0.1, np.nan, snow)
    snow_clipped = np.clip(snow, None, 15)

    ax.bar(time+0.5, snow_clipped, width=1, color="blue", alpha=0.8, zorder=4)

    ax1 = ax.twinx()

    t2m = series_s["t2m"] - 273
    td2m = series_s["td2m"] - 273

    ax1.plot(time, t2m, "r", marker=".", markersize=4, zorder=10)
    ax1.plot(time, td2m, "g--", zorder=5)

    temp_min = np.nanmin([t2m.min(), td2m.min()])
    temp_max = np.nanmax([t2m.max(), td2m.max()])
    ymin = np.floor((temp_min - 10) / 5) * 5
    ymax = np.ceil((temp_max + 10) / 5) * 5


    major_ticks = np.arange(ymin+5, ymax+1, 10, dtype=int)
    ax1.set(xlim=(-0.5, 48.5), xticks=ticks_3h, xticklabels=[], ylim=(ymin, ymax), yticks=major_ticks,
           yticklabels=[str(t) for t in major_ticks])
    ax1.yaxis.set_minor_locator(FixedLocator(np.arange(ymin, ymax+1, 10)))
    ax1.tick_params(axis='y', which='major', length=6)
    ax1.tick_params(axis='y', which='minor', length=3)
    ax1.tick_params(axis="y", labelsize=8, left=True, right=True, labelleft=True, labelright=True)
    ax1.yaxis.set_ticks_position("both")

    ax1.grid(which="major", axis="y", linestyle="--", linewidth=0.5, color='k', alpha=0.8)
    ax1.grid(which="minor", axis="y", linestyle="--", linewidth=0.5, color='k', alpha=0.8)

    dates = [start_date + timedelta(hours=i) for i in range(len(t2m))]
    days = defaultdict(list)

    for i, dt in enumerate(dates):
        days[dt.date()].append((i, dt.hour))

    for values in days.values():
        for period, color, offset in [([i for i, h in values if 0 <= h < 12], 'red', 3),
                                      ([i for i, h in values if 12 <= h < 24], 'blue', -3)]:
            if len(period) >= 2:
                idx_val = period[np.argmax(t2m[period])] if color == 'red' else period[np.argmin(t2m[period])]
                dx = 0.25 if idx_val == 0 else (-0.25 if idx_val == 48 else 0)
                x_pos = idx_val + dx
                ax1.text(x_pos, t2m[idx_val] + offset, f"{t2m[idx_val]:.1f}",
                        ha="center", va="bottom" if color == 'red' else "top",
                        fontsize=8, color=color,
                        bbox=dict(boxstyle="round,pad=0.25", facecolor="white",
                                  edgecolor=color, alpha=0.5, linewidth=1), zorder=7)
    # ===== ОСАДКИ 3Ч =====
    ax = axes['prec']
    tprec_3h = np.array([np.nansum(tprec[i:i + 3])
        for i in range(0, len(tprec) - 2, 3)])

    for i, p3 in enumerate(tprec_3h):
        if np.round(p3, 1) < 0.1:
            continue
        else:
            x = (i * 3) + 1.5
            ax.text(x, 0.15, f"{p3:.1f}", fontsize=7, ha="center", va="bottom", color="black", fontstyle="italic")
    ax.set(xlim=(-0.5, 48.5), xticks=ticks_3h, xticklabels=[], ylim=(0, 1), yticks=[])

    # ===== ОКРЕСТНОСТЬ =====
    ax = axes['legend']
    tprec_ser = np.where(np.round(compute_tprec(prec_series), 1) < 0.1, np.nan, compute_tprec(prec_series))
    cmap_prec = ListedColormap(['#aaF5aa', '#4FE74F', '#12B512', '#005A00'])
    norm_prec = BoundaryNorm([0.1, 1, 5, 15, 50], cmap_prec.N)
    size = 1
    cell = size / 3

    for h in range(tprec_ser.shape[0]-1):
        x0 = h
        x1 = h + 1
        ax.imshow(tprec_ser[h], cmap=cmap_prec, norm=norm_prec, interpolation="none", origin="upper",
                  extent=[x0, x1, size, 0])

    ax.set_xlim(-0.5, 49.5)
    ax.set_xticks(ticks_3h)

    for h in range(tprec_ser.shape[0]):
        x0 = h - 0.5
        x1 = h + 0.5
        for i in range(4):
            ax.axvline(x0 + i * cell + 0.5, color="black", linewidth=0.5, alpha=0.5)
            ax.hlines(y=i * cell , xmin=x0, xmax=x1, color="black", linewidth=0.2, alpha=0.5)

    ax.set_xticks(np.arange(0, 49, 1), minor=True)

    # ===== ФИНАЛЬНАЯ НАСТРОЙКА =====
    setup_common_axes([axes['cloud'], axes['ground'], axes['wind'], axes['temp'], axes['press'], axes['legend'], axes['prec']],
                      start_date, ticks_3h)
    axes['legend'].xaxis.grid(False)
    for name in ['wind', 'ground', 'cloud', 'press', 'wind10m', 'prec']:
        axes[name].tick_params(bottom=False, top=False, labelbottom=False)
    fig.text(1, 0, "©СибНИГМИ", ha="right", va="bottom", fontsize=10, zorder=60)

    # Сохраняем
    if lat == 64.233 and lon == 87.467:
        region = 'Кр. край'
    elif lat == 58.083 and lon == 54.683:
        region = 'Пермский край'
    elif lat == 55.25 and lon == 94.883:
        region = 'Кр. край'
    elif lat == 51.1 and lon == 114.517:
        region = 'Заб. край'
    elif lat == 55.95 and lon == 92.3:
        region = 'Кр. край'
    elif lat == 55.233 and lon == 63.317:
        region = 'Кург. обл.'
    else:
        region=None

    os.makedirs(output_dir, exist_ok=True)
    safe_name = translit(station_name, 'ru', reversed=True)
    safe_name = (safe_name.replace(' ', '_').replace('(', '').replace(')', '')
                 .replace(',', '').replace('.', '').replace("'", ''))
    if region:
        safe_region = translit(region, 'ru', reversed=True)
        safe_region = safe_region.replace(' ', '_').replace('(', '').replace(')', '').replace(',', '').replace('.', '')
        output_name = f"M_{grid_type}_{safe_name}_{safe_region}"
    else:
        output_name = f"M_{grid_type}_{safe_name}"
    # output_path = os.path.join(output_dir, output_name)
    plot_save = BasePlot(output_dir, "", "")
    plot_save.fig = fig
    filename = plot_save.save(output_name, type="m", upload_ftp=False,)
    return filename


GRID_RESOLUTION = {
    "ICON_2.2": "022",
    "ICON_6.6": "066",
}


def process_task(task):
    station, grid_name, DATA_DIR, M_DIR = task

    try:
        filename = draw_meteogram(
            path=DATA_DIR,
            lat=station['lat'],
            lon=station['lon'],
            station_name=station['Название'],
            header_coords=station.get('Координаты', None),
            output_dir=M_DIR,
            grid_type=grid_name
        )

        if not filename or not os.path.isfile(filename):
            return (False, station['Название'], grid_name, "Файл не создан", None)

        return (True, station['Название'], grid_name, None, filename)

    except Exception as e:
        return (False, station['Название'], grid_name, str(e), None)


def run_from_config(path, conf_file='config_with_grids.json'):
    start_time = time.time()
    config_file = os.path.join(path, conf_file)

    with open(config_file, 'r', encoding='utf-8') as f:
        config = json.load(f)

    stations = config['stations']

    if os.environ.get('HOSTNAME') == "xfront2" and len(sys.argv) > 1:
        date = sys.argv[1]
    else:
        date = "2024071100"

    tasks = []

    for station in stations:
        for grid_name in station.get('grids', []):

            resolution = GRID_RESOLUTION.get(grid_name)

            if resolution is None:
                continue

            DATA_DIR, _, M_DIR = set_paths("ICON", resolution, date)
            tasks.append((station, grid_name, DATA_DIR, M_DIR))
    ftp_users = {
        "ICON_2.2": "icon2",
        "ICON_6.6": "icon6",
    }

    remote_dirs = {
        "ICON_2.2": f"/home/icon2/{date}",
        "ICON_6.6": f"/home/icon6/{date}",
    }
    total = len(tasks)
    print(f"Начинаем генерацию {total} метеограмм")
    print(f"Используется ядер: {min(cpu_count(), len(tasks))}")

    try:
        with Pool(processes=min(cpu_count(), total)) as pool:
            for i, result in enumerate(pool.imap_unordered(process_task, tasks), 1):
                success, station_name, grid_name, error, filename = result

                if success:
                    if os.environ.get("HOSTNAME") == "xfront2":
                        BasePlot.queue_ftp_upload(filename, ftp_users[grid_name], remote_dirs[grid_name],)
                else:
                    print(
                        f"\nОшибка генерации: {station_name} "
                        f"({grid_name}): {error}"
                    )

                if i % max(1, total // 10) == 0 or i == total:
                    elapsed = time.time() - start_time
                    percent = i / total * 100

                    print(
                        f"\rПрогресс: {i}/{total} ({percent:.1f}%) "
                        f"| Прошло: {elapsed:.1f} с",
                        end="",
                        flush=True,
                    )

    finally:
        if os.environ.get("HOSTNAME") == "xfront2":
            BasePlot.wait_ftp_uploads()

    total_time = time.time() - start_time
    print(f"\nСгенерировано {total} метеограмм")
    print(f"\nОбщее время: {total_time:.1f}с ({total_time / 60:.1f} мин)")



if __name__ == "__main__":
    # Вариант 1: Запуск из конфигурационного файла
    path = Path(__file__).resolve().parent
    run_from_config(path)
    exit(0)

    # Вариант 2: Запуск для одной станции (для отладки)
    # draw_meteogram('/home/vika/270900', 67.481, 78.733, 'Тазовский', '', output_dir='/home/vika')
    # draw_meteogram('/home/vika/icon2218', 52.55, 85.224, 'Бийск', '')