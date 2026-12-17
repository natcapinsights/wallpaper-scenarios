"""Make the example figures in docs/figures/ for the README.

Builds a small synthetic landscape, runs the Wallpaper Scenarios plugin on
it, and plots the real inputs and outputs. Run from the repo root, with the
plugin installed (``pip install -e .``):

    python docs/make_figures.py
"""

import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch, Polygon, Rectangle
from osgeo import gdal, ogr, osr
from scipy.ndimage import gaussian_filter

import invest_wallpaper_scenarios

gdal.UseExceptions()

FIGURE_DIR = Path(__file__).parent / "figures"

# Land cover classes. Colors validated as a 3-class map palette (all pairs
# distinct under color vision deficiency); every class is labeled in a legend.
CROPLAND, FOREST, WATER = 1, 2, 3
CLASS_NAMES = {CROPLAND: "Cropland", FOREST: "Forest", WATER: "Water"}
CLASS_COLORS = {CROPLAND: "#f2a600", FOREST: "#008a17", WATER: "#257de0"}
LULC_CMAP = ListedColormap([CLASS_COLORS[c] for c in (CROPLAND, FOREST, WATER)])

TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#d0d0d0"

ORIGIN_X, ORIGIN_Y, PIXEL = 500000.0, 4200000.0, 30.0
N_ROWS, N_COLS = 120, 180

# Scenario regions: exemplar patches of the landscape, as pixel windows
# (col_min, row_min, col_max, row_max).
SCENARIOS = {
    "agroforestry": (14, 10, 30, 24),
    "wetland": (138, 8, 160, 28),
}
# Parcels: (scenario name, polygon vertices as (col, row)). Any shape works.
PARCELS = [
    ("agroforestry", [(12, 52), (58, 44), (66, 80), (40, 104), (8, 92)]),
    ("agroforestry", [(58, 44), (92, 50), (96, 84), (66, 80)]),
    ("wetland", [(112, 60), (168, 52), (172, 100), (126, 110)]),
]


def _landscape():
    """A land cover map: cropland, forest patches, a river, and two exemplars."""
    rng = np.random.default_rng(3)
    lulc = np.full((N_ROWS, N_COLS), CROPLAND, dtype=np.int16)
    lulc[gaussian_filter(rng.random((N_ROWS, N_COLS)), 6) > 0.53] = FOREST

    rows = np.arange(N_ROWS)
    river_col = (102 + 6 * np.sin(rows / 14)).astype(int)
    for row, col in zip(rows, river_col):
        lulc[row, col - 2 : col + 2] = WATER

    # Agroforestry exemplar: a tree row every 4th column of cropland.
    c0, r0, c1, r1 = SCENARIOS["agroforestry"]
    lulc[r0:r1, c0:c1] = CROPLAND
    lulc[r0:r1, c0:c1][:, ::4] = FOREST

    # Wetland exemplar: a pond ringed by trees.
    c0, r0, c1, r1 = SCENARIOS["wetland"]
    rr, cc = np.mgrid[r0:r1, c0:c1]
    dist = np.hypot((rr - (r0 + r1 - 1) / 2) / ((r1 - r0) / 2),
                    (cc - (c0 + c1 - 1) / 2) / ((c1 - c0) / 2))
    lulc[r0:r1, c0:c1] = np.where(dist < 0.55, WATER, np.where(dist < 0.9, FOREST, CROPLAND))
    return lulc


def _to_map(col, row):
    return ORIGIN_X + col * PIXEL, ORIGIN_Y - row * PIXEL


def _write_inputs(directory, lulc):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32610)

    raster = gdal.GetDriverByName("GTiff").Create(
        str(directory / "lulc.tif"), N_COLS, N_ROWS, 1, gdal.GDT_Int16)
    raster.SetGeoTransform((ORIGIN_X, PIXEL, 0, ORIGIN_Y, 0, -PIXEL))
    raster.SetProjection(srs.ExportToWkt())
    raster.GetRasterBand(1).SetNoDataValue(0)
    raster.GetRasterBand(1).WriteArray(lulc)
    raster = None

    def write_polygons(path, features):
        vector = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
        layer = vector.CreateLayer(path.stem, srs, ogr.wkbPolygon)
        layer.CreateField(ogr.FieldDefn("scenario", ogr.OFTString))
        for name, vertices in features:
            ring = ogr.Geometry(ogr.wkbLinearRing)
            for col, row in [*vertices, vertices[0]]:
                ring.AddPoint_2D(*_to_map(col, row))
            polygon = ogr.Geometry(ogr.wkbPolygon)
            polygon.AddGeometry(ring)
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetField("scenario", name)
            feature.SetGeometry(polygon)
            layer.CreateFeature(feature)

    write_polygons(directory / "scenarios.gpkg", [
        (name, [(c0, r0), (c1, r0), (c1, r1), (c0, r1)])
        for name, (c0, r0, c1, r1) in SCENARIOS.items()])
    write_polygons(directory / "parcels.gpkg", PARCELS)


def _run_plugin(directory, apply_all_scenarios=False):
    """Run the plugin; return the output array, or {scenario: array}."""
    registry = invest_wallpaper_scenarios.execute({
        "workspace_dir": str(directory / f"workspace_{apply_all_scenarios}"),
        "raster_path": str(directory / "lulc.tif"),
        "scenarios_vector_path": str(directory / "scenarios.gpkg"),
        "parcels_vector_path": str(directory / "parcels.gpkg"),
        "apply_all_scenarios": apply_all_scenarios,
    })
    if apply_all_scenarios:
        return {
            scenario: gdal.Open(path).ReadAsArray()
            for scenario, path in registry["scenario_[NAME]_[SCENARIO]"]["lulc"].items()}
    return gdal.Open(registry["wallpaper_[NAME]"]["lulc"]).ReadAsArray()


def _show_lulc(ax, lulc, title):
    ax.imshow(lulc, cmap=LULC_CMAP, vmin=0.5, vmax=3.5,
              extent=(0, N_COLS, N_ROWS, 0), interpolation="nearest")
    ax.set_title(title, loc="left", fontsize=13, color=TEXT, pad=8)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_color(GRID)


def _label(ax, x, y, text, ha="center", color=TEXT, **kwargs):
    ax.text(x, y, text, fontsize=10, color=color, ha=ha, va="center",
            bbox=dict(boxstyle="round,pad=0.25", facecolor="white",
                      edgecolor="none", alpha=0.9), **kwargs)


def _draw_scenarios(ax):
    for name, (c0, r0, c1, r1) in SCENARIOS.items():
        ax.add_patch(Rectangle((c0, r0), c1 - c0, r1 - r0, fill=False,
                               edgecolor=TEXT, linewidth=2))
        # Label below the box, kept inside the map.
        x, ha = (c0, "left") if c0 < 30 else ((c0 + c1) / 2, "center")
        _label(ax, x, r1 + 6, f"scenario = {name}", ha=ha)


def _outline_parcels(ax, linewidth=1, linestyle=(0, (4, 3))):
    for _, vertices in PARCELS:
        ax.add_patch(Polygon(vertices, closed=True, fill=False,
                             edgecolor=TEXT, linewidth=linewidth, linestyle=linestyle))


def _class_legend(fig):
    fig.legend(
        handles=[Patch(facecolor=CLASS_COLORS[c], label=CLASS_NAMES[c])
                 for c in (CROPLAND, FOREST, WATER)],
        loc="outside lower center", ncol=3, frameon=False, fontsize=11,
        labelcolor=TEXT)


def figure_how_it_works(lulc, result):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.0), layout="constrained")

    ax = axes[0]
    _show_lulc(ax, lulc, "1. Scenarios vector: where to copy from")
    _draw_scenarios(ax)

    ax = axes[1]
    _show_lulc(ax, lulc, "2. Parcels vector: where to paste to")
    _label(ax, 4, N_ROWS - 6, "labels: each parcel's scenario field", ha="left",
           color=TEXT_SECONDARY)
    for name, vertices in PARCELS:
        ax.add_patch(Polygon(vertices, closed=True, fill=False,
                             edgecolor=TEXT, linewidth=2))
        center = np.mean(vertices, axis=0)
        _label(ax, *center, name)

    ax = axes[2]
    _show_lulc(ax, result, "3. Output: each parcel filled with its scenario")
    _outline_parcels(ax)

    _class_legend(fig)
    fig.savefig(FIGURE_DIR / "how_it_works.png", dpi=150, facecolor="white",
                bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)


def figure_apply_all_scenarios(lulc, results):
    """The same inputs with every scenario applied to all parcels."""
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.0), layout="constrained")

    ax = axes[0]
    _show_lulc(ax, lulc, "Inputs: scenarios and parcels")
    _draw_scenarios(ax)
    _outline_parcels(ax, linewidth=2, linestyle="solid")
    _label(ax, 4, N_ROWS - 6, "parcels' scenario field is ignored", ha="left",
           color=TEXT_SECONDARY)

    for ax, (scenario, result) in zip(axes[1:], results.items()):
        _show_lulc(ax, result, f"lulc_scenarios/{scenario}.tif")
        _outline_parcels(ax)
        _label(ax, 4, N_ROWS - 6, f"every parcel → {scenario}", ha="left",
               color=TEXT_SECONDARY)

    _class_legend(fig)
    fig.savefig(FIGURE_DIR / "apply_all_scenarios.png", dpi=150,
                facecolor="white", bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)


def figure_tile_placement():
    """Pixel-level view: which tile pixel each parcel pixel takes."""
    n_rows, n_cols = 13, 26
    tile_rows, tile_cols = 3, 4
    letters = np.array(list("ABCDEFGHIJKL")).reshape(tile_rows, tile_cols)
    # The scenario box, placed off the pattern's grid on purpose.
    s_col, s_row = 2, 1
    # Two adjacent parcels, as pixel masks.
    parcel_a = np.zeros((n_rows, n_cols), bool)
    parcel_a[5:12, 9:17] = True
    parcel_a[5:7, 9:11] = False
    parcel_b = np.zeros((n_rows, n_cols), bool)
    parcel_b[3:10, 17:24] = True
    parcel_b[8:10, 21:24] = False

    fig, ax = plt.subplots(figsize=(13, 6.6), layout="constrained")
    ax.set_xlim(0, n_cols)
    ax.set_ylim(n_rows, 0)
    ax.set_aspect("equal")
    ax.axis("off")

    parcel_fill = "#cfe3f8"
    scenario_fill = "#f3d79a"
    for row in range(n_rows):
        for col in range(n_cols):
            in_scenario = (s_row <= row < s_row + tile_rows
                           and s_col <= col < s_col + tile_cols)
            in_parcel = parcel_a[row, col] or parcel_b[row, col]
            face = parcel_fill if in_parcel else scenario_fill if in_scenario else "white"
            ax.add_patch(Rectangle((col, row), 1, 1, facecolor=face,
                                   edgecolor=GRID, linewidth=0.6))
            if in_scenario:
                text = letters[row - s_row, col - s_col]
                ax.text(col + 0.5, row + 0.5, text, ha="center", va="center",
                        fontsize=11, color=TEXT, fontweight="bold")
            elif in_parcel:
                text = letters[row % tile_rows, col % tile_cols]
                ax.text(col + 0.5, row + 0.5, text, ha="center", va="center",
                        fontsize=11, color=TEXT)

    # The repeat grid, counted from the raster's upper-left corner.
    for col in range(0, n_cols + 1, tile_cols):
        ax.plot([col, col], [0, n_rows], color=TEXT_SECONDARY, linewidth=1,
                linestyle=(0, (3, 3)))
    for row in range(0, n_rows + 1, tile_rows):
        ax.plot([0, n_cols], [row, row], color=TEXT_SECONDARY, linewidth=1,
                linestyle=(0, (3, 3)))

    def outline(mask):
        for row, col in zip(*np.nonzero(mask)):
            for d_row, d_col, segment in [
                    (-1, 0, ([col, col + 1], [row, row])),
                    (1, 0, ([col, col + 1], [row + 1, row + 1])),
                    (0, -1, ([col, col], [row, row + 1])),
                    (0, 1, ([col + 1, col + 1], [row, row + 1]))]:
                r, c = row + d_row, col + d_col
                if not (0 <= r < n_rows and 0 <= c < n_cols and mask[r, c]):
                    ax.plot(*segment, color=TEXT, linewidth=2.2,
                            solid_capstyle="projecting")

    outline(parcel_a)
    outline(parcel_b)
    ax.add_patch(Rectangle((s_col, s_row), tile_cols, tile_rows, fill=False,
                           edgecolor=TEXT, linewidth=2.2))

    note = dict(fontsize=11, color=TEXT, va="center")
    ax.annotate("Scenario box: its pixels\nA–L are the tile",
                xy=(s_col + tile_cols, s_row + 1.5), xytext=(s_col + tile_cols + 1.5, s_row + 1.5),
                arrowprops=dict(arrowstyle="-", color=TEXT_SECONDARY), **note)
    ax.text(9, 12.6, "Parcel 1", ha="left", **note)
    ax.text(17, 2.5, "Parcel 2", ha="left", **note)
    ax.text(0, -0.5, "Raster's upper-left corner. Each dashed cell holds one copy of the tile, counted from here.",
            ha="left", fontsize=11, color=TEXT_SECONDARY, va="bottom")
    ax.plot(0, 0, marker="o", markersize=8, color=TEXT, clip_on=False)

    fig.legend(
        handles=[Patch(facecolor=scenario_fill, edgecolor=GRID, label="Scenario tile (copied from)"),
                 Patch(facecolor=parcel_fill, edgecolor=GRID, label="Parcel pixels (pasted to)"),
                 Patch(facecolor="white", edgecolor=GRID, label="Unchanged")],
        loc="outside lower center", ncol=3, frameon=False, fontsize=11,
        labelcolor=TEXT)
    fig.savefig(FIGURE_DIR / "tile_placement.png", dpi=150, facecolor="white",
                bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)


def main():
    FIGURE_DIR.mkdir(exist_ok=True)
    lulc = _landscape()
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        _write_inputs(directory, lulc)
        result = _run_plugin(directory)
        results = _run_plugin(directory, apply_all_scenarios=True)
    figure_how_it_works(lulc, result)
    figure_apply_all_scenarios(lulc, results)
    figure_tile_placement()
    print(f"wrote figures to {FIGURE_DIR}")


if __name__ == "__main__":
    main()
