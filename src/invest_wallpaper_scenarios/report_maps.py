"""Maps for the HTML report: rasters in their own colors, with vector overlays.

InVEST's report plots assign their own palette to categorical rasters, panel
by panel, and cannot draw vectors. These maps instead:

- draw integer rasters with their color table (and category names, if any),
  with one value-to-color mapping shared by every panel of a figure, so a
  class has the same color in the input and the outputs;
- overlay the scenario tile boxes and the parcels on the raster.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as patheffects
import matplotlib.pyplot as plt
import numpy as np
import pygeoprocessing
from matplotlib.collections import PatchCollection
from matplotlib.patches import Patch, PathPatch, Rectangle
from matplotlib.path import Path as MplPath
from natcap.invest.reports import raster_utils
from osgeo import gdal, gdal_array, ogr, osr

# Longest side, in pixels, of the raster previews read for plotting.
PREVIEW_PIXELS = 800
# Integer rasters without a color table and with more distinct values than
# this are drawn as continuous: a legend that long is not readable.
MAX_CLASSES = 40
# Parcels are labeled with their scenario only when there are at most this many.
MAX_PARCEL_LABELS = 30
# Parcels narrower than this, in screen pixels, get thin plain outlines.
SMALL_PARCEL_PIXELS = 25
PANELS_PER_ROW = 3
PANEL_WIDTH_INCHES = 5.0

TEXT = "#191919"
TEXT_SECONDARY = "#666666"
FRAME = "#d0d0d0"
# Overlays are dark lines with a white halo, visible on any raster colors.
HALO = [patheffects.withStroke(linewidth=4, foreground="white")]
LABEL_BOX = dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="none", alpha=0.9)


@dataclass
class RasterStyle:
    """How to color a raster: as classes, or on a continuous ramp."""

    classes: dict[int, tuple[tuple[float, ...], str]] = field(default_factory=dict)
    """For classes: value -> (RGBA color, legend label)."""
    cmap: str = raster_utils.COLORMAPS["continuous"]
    vmin: float | None = None
    vmax: float | None = None

    @property
    def is_classes(self) -> bool:
        return bool(self.classes)


@dataclass
class Preview:
    """A raster read at reduced resolution for plotting."""

    array: np.ma.MaskedArray
    extent: tuple[float, float, float, float]  # left, right, bottom, top
    projection_wkt: str


def read_preview(raster_path: str, max_pixels: int = PREVIEW_PIXELS) -> Preview:
    """Read band 1 at no more than ``max_pixels`` on its longest side.

    Integer rasters use nearest-neighbor resampling so that class values are
    kept; others are averaged.
    """
    raster = gdal.OpenEx(os.fspath(raster_path), gdal.OF_RASTER)
    band = raster.GetRasterBand(1)
    n_cols, n_rows = raster.RasterXSize, raster.RasterYSize
    scale = min(1.0, max_pixels / max(n_cols, n_rows))
    buf_cols, buf_rows = max(1, round(n_cols * scale)), max(1, round(n_rows * scale))
    is_integer = _is_integer_band(band)
    array = band.ReadAsArray(
        buf_xsize=buf_cols, buf_ysize=buf_rows,
        resample_alg=gdal.GRIORA_NearestNeighbour if is_integer else gdal.GRIORA_Average)
    nodata = band.GetNoDataValue()
    mask = np.zeros(array.shape, bool) if nodata is None else np.isclose(array, nodata)
    if array.dtype.kind == "f":
        mask |= ~np.isfinite(array)

    x0, dx, _, y0, _, dy = raster.GetGeoTransform()
    extent = (x0, x0 + dx * n_cols, y0 + dy * n_rows, y0)
    return Preview(np.ma.masked_array(array, mask), extent, raster.GetProjection())


def _is_integer_band(band) -> bool:
    return np.dtype(gdal_array.GDALTypeCodeToNumericTypeCode(band.DataType)).kind in "iu"


def raster_style(raster_path: str, previews: list[Preview]) -> RasterStyle:
    """Choose the colors for a raster and the rasters made from it.

    ``raster_path`` supplies the color table and category names; the values
    to show come from all of ``previews``, so every panel shares one mapping.
    """
    valid = [p.array.compressed() for p in previews]
    values = np.unique(np.concatenate(valid)) if valid else np.array([])

    # Keep the dataset referenced: its band is invalid once it is freed.
    raster = gdal.OpenEx(os.fspath(raster_path), gdal.OF_RASTER)
    band = raster.GetRasterBand(1)
    color_table = band.GetColorTable()
    if _is_integer_band(band) and (color_table is not None or len(values) <= MAX_CLASSES):
        names = band.GetCategoryNames() or []
        fallback = iter(raster_utils.get_categorical_colors(max(len(values), 1)))
        classes = {}
        for value in values.astype(int).tolist():
            if color_table is not None and 0 <= value < color_table.GetCount():
                color = tuple(c / 255 for c in color_table.GetColorEntry(value))
            else:
                color = tuple(next(fallback))
            name = names[value] if 0 <= value < len(names) and names[value] else ""
            classes[value] = (color, f"{value} {name}".strip())
        return RasterStyle(classes=classes)

    if values.size == 0:
        return RasterStyle()
    return RasterStyle(vmin=float(values.min()), vmax=float(values.max()))


def _draw_raster(ax, preview: Preview, style: RasterStyle):
    imshow_kwargs = dict(extent=preview.extent, interpolation="none")
    if style.is_classes:
        rgba = np.zeros(preview.array.shape + (4,))
        data = preview.array.filled(0)
        for value, (color, _) in style.classes.items():
            rgba[(data == value) & ~np.ma.getmaskarray(preview.array)] = color
        return ax.imshow(rgba, **imshow_kwargs)
    return ax.imshow(preview.array, cmap=style.cmap, vmin=style.vmin,
                     vmax=style.vmax, **imshow_kwargs)


def _style_axis(ax, title, extent):
    ax.set_title(title, loc="left", fontsize=raster_utils.TITLE_FONT_SIZE,
                 color=TEXT, pad=8)
    ax.set_xlim(extent[0], extent[1])
    ax.set_ylim(extent[2], extent[3])
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_color(FRAME)


def _figure(n_panels: int, extent):
    """Panels in rows of up to ``PANELS_PER_ROW``, sized to the raster's shape."""
    n_cols = min(n_panels, PANELS_PER_ROW)
    n_rows = math.ceil(n_panels / n_cols)
    aspect = (extent[3] - extent[2]) / (extent[1] - extent[0])
    panel_height = min(PANEL_WIDTH_INCHES * aspect, raster_utils.MAX_SUBPLOT_HEIGHT_INCHES)
    fig, axes = plt.subplots(
        n_rows, n_cols, squeeze=False, layout="constrained",
        figsize=(PANEL_WIDTH_INCHES * n_cols, panel_height * n_rows + 1.0))
    for ax in axes.flat[n_panels:]:
        ax.set_visible(False)
    return fig, list(axes.flat[:n_panels])


def _add_legend(fig, axes, style: RasterStyle, mappable):
    if style.is_classes:
        if len(style.classes) > MAX_CLASSES:
            fig.text(0.5, 0, f"{len(style.classes)} classes; legend omitted.",
                     ha="center", va="top", color=TEXT_SECONDARY)
            return
        handles = [Patch(facecolor=color, edgecolor=FRAME, label=label)
                   for color, label in style.classes.values()]
        fig.legend(handles=handles, loc="outside lower center", frameon=False,
                   ncol=min(len(handles), 6), fontsize=raster_utils.SUBTITLE_FONT_SIZE,
                   labelcolor=TEXT)
    elif mappable is not None:
        fig.colorbar(mappable, ax=axes, location="bottom", shrink=0.5, aspect=40)


def _encode(fig) -> str:
    encoded = raster_utils.base64_encode(fig)
    plt.close(fig)
    return encoded


def _transform(source_wkt: str, target_wkt: str):
    source, target = osr.SpatialReference(), osr.SpatialReference()
    source.ImportFromWkt(source_wkt)
    target.ImportFromWkt(target_wkt)
    for srs in (source, target):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if source.IsSame(target):
        return None
    return osr.CoordinateTransformation(source, target)


@dataclass
class Parcel:
    path: MplPath
    label_xy: tuple[float, float]
    scenario: str | None


def read_parcels(vector_path: str, target_wkt: str, field_name: str | None) -> list[Parcel]:
    """Read parcel polygons into matplotlib paths in ``target_wkt`` coordinates."""
    vector = gdal.OpenEx(os.fspath(vector_path), gdal.OF_VECTOR)
    layer = vector.GetLayer()
    transform = _transform(layer.GetSpatialRef().ExportToWkt(), target_wkt)
    has_field = (field_name is not None
                 and layer.GetLayerDefn().GetFieldIndex(field_name) >= 0)
    parcels = []
    for feature in layer:
        geometry = feature.GetGeometryRef()
        if geometry is None or geometry.IsEmpty():
            continue
        geometry = geometry.Clone()
        if transform is not None:
            geometry.Transform(transform)
        vertices, codes = [], []
        polygons = ([geometry.GetGeometryRef(i) for i in range(geometry.GetGeometryCount())]
                    if geometry.GetGeometryType() in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D)
                    else [geometry])
        for polygon in polygons:
            for i in range(polygon.GetGeometryCount()):
                ring = np.array(polygon.GetGeometryRef(i).GetPoints())[:, :2]
                vertices.extend(ring)
                codes.extend([MplPath.MOVETO] + [MplPath.LINETO] * (len(ring) - 2)
                             + [MplPath.CLOSEPOLY])
        if not vertices:
            continue
        point = geometry.PointOnSurface()
        scenario = feature.GetField(field_name) if has_field else None
        parcels.append(Parcel(MplPath(vertices, codes), (point.GetX(), point.GetY()),
                              None if scenario is None else str(scenario)))
    return parcels


def tile_box(scenario, scenarios_wkt: str, raster_wkt: str):
    """The scenario's bounding box in raster coordinates: x_min, y_min, x_max, y_max."""
    return pygeoprocessing.transform_bounding_box(
        list(scenario.bounds), scenarios_wkt, raster_wkt)


def _draw_parcels(ax, parcels: list[Parcel], dashed=False, labels=False):
    """Outline the parcels. Call after the axis limits are set.

    Parcels only a few screen pixels across get thin plain lines: a halo or
    dashes would cover the pixels they outline.
    """
    if not parcels:
        return
    map_width = abs(np.diff(ax.get_xlim())[0])
    sizes = [np.sqrt(np.prod(np.ptp(p.path.vertices, axis=0))) for p in parcels]
    small = np.median(sizes) / map_width * PANEL_WIDTH_INCHES * 100 < SMALL_PARCEL_PIXELS
    collection = PatchCollection(
        [PathPatch(p.path) for p in parcels], facecolor="none", edgecolor=TEXT,
        linewidth=0.6 if small else 1.2 if dashed else 1.8,
        linestyle=(0, (4, 3)) if dashed and not small else "solid")
    if not small:
        collection.set_path_effects(HALO)
    ax.add_collection(collection)
    if labels and len(parcels) <= MAX_PARCEL_LABELS:
        for parcel in parcels:
            if parcel.scenario is not None:
                ax.text(*parcel.label_xy, parcel.scenario, ha="center", va="center",
                        fontsize=10, color=TEXT, bbox=LABEL_BOX, clip_on=True)


def plot_inputs(raster_path, preview, style, scenarios, scenarios_wkt, parcels,
                label_parcels: bool) -> str:
    """Two maps of the input raster: the scenario tile boxes, and the parcels."""
    fig, (ax_scenarios, ax_parcels) = _figure(2, preview.extent)
    mappable = None
    for ax in (ax_scenarios, ax_parcels):
        mappable = _draw_raster(ax, preview, style)

    _style_axis(ax_scenarios, "Scenarios: where tiles are copied from", preview.extent)
    # Labels go below their box, moved further down while they would cover
    # an earlier label. Sizes are estimated in points from the font size.
    font_size = 10
    placed = []  # (x, y_top, half_width, height) of the labels so far, in points
    for scenario in scenarios:
        x_min, y_min, x_max, y_max = tile_box(scenario, scenarios_wkt, preview.projection_wkt)
        box = Rectangle((x_min, y_min), x_max - x_min, y_max - y_min, fill=False,
                        edgecolor=TEXT, linewidth=2)
        box.set_path_effects(HALO)
        ax_scenarios.add_patch(box)

        anchor = ((x_min + x_max) / 2, y_min)
        x_pt, y_pt = ax_scenarios.transData.transform(anchor) * 72 / fig.dpi
        half_width = 0.32 * font_size * len(scenario.name) + 4
        height = 1.7 * font_size
        offset = -6
        while offset > -200 and any(
                abs(x_pt - x) < half_width + w and abs(y_pt + offset - y) < height
                for x, y, w, _ in placed):
            offset -= height + 2
        placed.append((x_pt, y_pt + offset, half_width, height))
        ax_scenarios.annotate(
            scenario.name, xy=anchor, xytext=(0, offset), textcoords="offset points",
            ha="center", va="top", fontsize=font_size, color=TEXT, bbox=LABEL_BOX,
            annotation_clip=False,
            arrowprops=dict(arrowstyle="-", color=TEXT, linewidth=0.8) if offset < -6 else None)

    title = ("Parcels: labeled by scenario" if label_parcels
             else "Parcels: every scenario is applied to all")
    _style_axis(ax_parcels, title, preview.extent)
    _draw_parcels(ax_parcels, parcels, labels=label_parcels)
    if label_parcels and len(parcels) > MAX_PARCEL_LABELS:
        ax_parcels.text(0.01, 0.01, f"{len(parcels)} parcels; labels omitted",
                        transform=ax_parcels.transAxes, fontsize=10,
                        color=TEXT_SECONDARY, bbox=LABEL_BOX)

    _add_legend(fig, [ax_scenarios, ax_parcels], style, mappable)
    return _encode(fig)


def plot_tiles(tiles: dict[str, np.ndarray], nodata, style: RasterStyle) -> str:
    """Each scenario's tile, enlarged."""
    first = next(iter(tiles.values()))
    fig, axes = _figure(len(tiles), (0, first.shape[1], 0, first.shape[0]))
    mappable = None
    for ax, (name, tile) in zip(axes, tiles.items()):
        step = max(1, math.ceil(max(tile.shape) / PREVIEW_PIXELS))
        tile = tile[::step, ::step]
        mask = np.zeros(tile.shape, bool) if nodata is None else np.isclose(tile, nodata)
        extent = (0, tile.shape[1], 0, tile.shape[0])
        preview = Preview(np.ma.masked_array(tile, mask), extent, "")
        mappable = _draw_raster(ax, preview, style)
        _style_axis(ax, name, extent)
    _add_legend(fig, axes, style, mappable)
    return _encode(fig)


def plot_results(panels: list[tuple[str, Preview]], style: RasterStyle,
                 parcels: list[Parcel]) -> str:
    """The input and its outputs, side by side, with the parcels outlined."""
    fig, axes = _figure(len(panels), panels[0][1].extent)
    mappable = None
    for ax, (title, preview) in zip(axes, panels):
        mappable = _draw_raster(ax, preview, style)
        _style_axis(ax, title, preview.extent)
        _draw_parcels(ax, parcels, dashed=True)
    _add_legend(fig, axes, style, mappable)
    return _encode(fig)
