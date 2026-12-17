"""Tests for the Wallpaper Scenarios InVEST plugin."""

import logging
from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal, ogr, osr

import invest_wallpaper_scenarios
from invest_wallpaper_scenarios import wallpaper_scenarios

gdal.UseExceptions()

ORIGIN_X, ORIGIN_Y, PIXEL = 500000.0, 4200000.0, 30.0
N_ROWS, N_COLS = 300, 400
EPSG = 32610


def _xy(col, row):
    """Map coordinates of the upper-left corner of a pixel."""
    return ORIGIN_X + col * PIXEL, ORIGIN_Y - row * PIXEL


def _pixel_box(col_min, row_min, col_max, row_max):
    """A polygon covering whole pixels [col_min, col_max) x [row_min, row_max)."""
    (x0, y0), (x1, y1) = _xy(col_min, row_min), _xy(col_max, row_max)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]:
        ring.AddPoint_2D(x, y)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def _write_raster(path, array, gdal_type, nodata=-1):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(EPSG)
    raster = gdal.GetDriverByName("GTiff").Create(
        str(path), array.shape[1], array.shape[0], 1, gdal_type)
    raster.SetGeoTransform((ORIGIN_X, PIXEL, 0, ORIGIN_Y, 0, -PIXEL))
    raster.SetProjection(srs.ExportToWkt())
    band = raster.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(array)


def _write_polygons(path, features):
    """Write (scenario name, polygon) pairs to a GeoPackage."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(EPSG)
    vector = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    layer = vector.CreateLayer(Path(path).stem, srs, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("scenario", ogr.OFTString))
    for name, geometry in features:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField("scenario", name)
        feature.SetGeometry(geometry)
        layer.CreateFeature(feature)


# Scenario tiles, as pixel windows (col_min, row_min, col_max, row_max).
SCENARIO_WINDOWS = {"forest": (10, 20, 17, 25), "ag": (200, 100, 211, 103)}
# Parcels, as pixel windows. Each crosses several 256x256 blocks or none.
PARCEL_WINDOWS = [
    ("forest", (240, 240, 290, 270)),
    ("ag", (50, 150, 120, 299)),
    ("forest", (300, 10, 390, 60)),
]


@pytest.fixture
def args(tmp_path):
    rng = np.random.default_rng(42)
    lulc = rng.integers(1, 100, (N_ROWS, N_COLS)).astype(np.int16)
    cover = rng.random((N_ROWS, N_COLS)).astype(np.float32)
    _write_raster(tmp_path / "lulc.tif", lulc, gdal.GDT_Int16)
    _write_raster(tmp_path / "cover.tif", cover, gdal.GDT_Float32)
    # Relative raster paths are resolved relative to the table.
    (tmp_path / "rasters.csv").write_text(
        "name,raster_path\nlulc,lulc.tif\ncover,cover.tif\n")
    _write_polygons(
        tmp_path / "scenarios.gpkg",
        [(name, _pixel_box(*window)) for name, window in SCENARIO_WINDOWS.items()])
    _write_polygons(
        tmp_path / "parcels.gpkg",
        [(name, _pixel_box(*window)) for name, window in PARCEL_WINDOWS])
    return {
        "workspace_dir": str(tmp_path / "workspace"),
        "results_suffix": "",
        "raster_path": str(tmp_path / "lulc.tif"),
        "scenarios_vector_path": str(tmp_path / "scenarios.gpkg"),
        "parcels_vector_path": str(tmp_path / "parcels.gpkg"),
    }


@pytest.fixture
def table_args(args, tmp_path):
    """The same inputs, with both rasters given by the rasters table."""
    args = {k: v for k, v in args.items() if k != "raster_path"}
    args["use_rasters_table"] = True
    args["rasters_table_path"] = str(tmp_path / "rasters.csv")
    return args


def _expected(base, scenario=None):
    """Wallpaper ``base`` by hand: tiles anchored at the raster's corner.

    Each parcel gets its own scenario, or ``scenario`` if given.
    """
    expected = base.copy()
    for name, (col_min, row_min, col_max, row_max) in PARCEL_WINDOWS:
        name = scenario or name
        t_col_min, t_row_min, t_col_max, t_row_max = SCENARIO_WINDOWS[name]
        tile = base[t_row_min:t_row_max, t_col_min:t_col_max]
        for row in range(row_min, row_max):
            for col in range(col_min, col_max):
                expected[row, col] = tile[row % tile.shape[0], col % tile.shape[1]]
    return expected


def test_validate_valid_args(args):
    assert invest_wallpaper_scenarios.validate(args) == []


def test_validate_valid_table_args(table_args):
    assert invest_wallpaper_scenarios.validate(table_args) == []


def test_validate_requires_raster(args):
    del args["raster_path"]
    warnings = invest_wallpaper_scenarios.validate(args)
    assert [keys for keys, _ in warnings] == [["raster_path"]]


def test_validate_requires_table_when_toggled(args):
    args["use_rasters_table"] = True
    warnings = invest_wallpaper_scenarios.validate(args)
    assert ["rasters_table_path"] in [keys for keys, _ in warnings]


def test_validate_missing_field(args, tmp_path):
    vector = ogr.Open(args["parcels_vector_path"], 1)
    layer = vector.GetLayer()
    layer.DeleteField(layer.GetLayerDefn().GetFieldIndex("scenario"))
    vector = None
    warnings = invest_wallpaper_scenarios.validate(args)
    assert [keys for keys, _ in warnings] == [["parcels_vector_path"]]


def test_validate_duplicate_scenario(args, tmp_path):
    path = tmp_path / "duplicate.gpkg"
    _write_polygons(path, [("forest", _pixel_box(0, 0, 5, 5))] * 2)
    args["scenarios_vector_path"] = str(path)
    warnings = invest_wallpaper_scenarios.validate(args)
    assert len(warnings) == 1
    assert warnings[0][0] == ["scenarios_vector_path"]
    assert "more than once" in warnings[0][1]


def test_execute_single_raster(args):
    registry = invest_wallpaper_scenarios.execute(args)
    workspace = Path(args["workspace_dir"])

    # The output is named after the raster file.
    output_path = Path(registry["wallpaper_[NAME]"]["lulc"])
    assert output_path == workspace / "lulc_wallpaper.tif"
    assert list(registry["wallpaper_[NAME]"]) == ["lulc"]
    base = gdal.Open(args["raster_path"]).ReadAsArray()
    np.testing.assert_array_equal(
        gdal.Open(str(output_path)).ReadAsArray(), _expected(base))


def test_execute_rasters_table(table_args):
    args = table_args
    registry = invest_wallpaper_scenarios.execute(args)
    workspace = Path(args["workspace_dir"])

    for name in ["lulc", "cover"]:
        output_path = Path(registry["wallpaper_[NAME]"][name])
        assert output_path == workspace / f"{name}_wallpaper.tif"
        base = gdal.Open(str(workspace.parent / f"{name}.tif")).ReadAsArray()
        output = gdal.Open(str(output_path))
        np.testing.assert_array_equal(output.ReadAsArray(), _expected(base))
        assert output.GetRasterBand(1).GetNoDataValue() == -1

    # Both rasters are on the same grid, so they share one mask.
    assert (workspace / "intermediate_outputs" / "parcel_mask_lulc.tif").exists()
    assert not (workspace / "intermediate_outputs" / "parcel_mask_cover.tif").exists()


def test_execute_suffix(args):
    args["results_suffix"] = "v2"
    invest_wallpaper_scenarios.execute(args)
    assert (Path(args["workspace_dir"]) / "lulc_wallpaper_v2.tif").exists()


def test_unknown_scenario_parcels_skipped(args, caplog):
    vector = ogr.Open(args["parcels_vector_path"], 1)
    layer = vector.GetLayer()
    feature = layer.GetNextFeature()
    feature.SetField("scenario", "wetland")
    layer.SetFeature(feature)
    vector = None

    with caplog.at_level(logging.WARNING):
        invest_wallpaper_scenarios.execute(args)
    assert "1 of 3 parcels" in caplog.text and "'wetland'" in caplog.text

    workspace = Path(args["workspace_dir"])
    base = gdal.Open(str(workspace.parent / "lulc.tif")).ReadAsArray()
    output = gdal.Open(str(workspace / "lulc_wallpaper.tif")).ReadAsArray()
    col_min, row_min, col_max, row_max = PARCEL_WINDOWS[0][1]
    np.testing.assert_array_equal(
        output[row_min:row_max, col_min:col_max],
        base[row_min:row_max, col_min:col_max])


def test_extract_tile_clips_to_raster(args):
    raster_path = Path(args["workspace_dir"]).parent / "lulc.tif"
    wkt = gdal.Open(str(raster_path)).GetProjection()
    (x0, y0), (x1, y1) = _xy(-5, -3), _xy(4, 6)  # hangs off the upper-left
    tile = wallpaper_scenarios._extract_tile((x0, y1, x1, y0), wkt, raster_path)
    base = gdal.Open(str(raster_path)).ReadAsArray()
    np.testing.assert_array_equal(tile, base[0:6, 0:4])


def test_extract_tile_outside_raster(args):
    raster_path = Path(args["workspace_dir"]).parent / "lulc.tif"
    wkt = gdal.Open(str(raster_path)).GetProjection()
    (x0, y0), (x1, y1) = _xy(-50, -50), _xy(-40, -40)
    with pytest.raises(ValueError, match="do not overlap"):
        wallpaper_scenarios._extract_tile((x0, y1, x1, y0), wkt, raster_path)


def test_validate_apply_all_ignores_parcel_field(args):
    vector = ogr.Open(args["parcels_vector_path"], 1)
    layer = vector.GetLayer()
    layer.DeleteField(layer.GetLayerDefn().GetFieldIndex("scenario"))
    vector = None
    args["apply_all_scenarios"] = True
    assert invest_wallpaper_scenarios.validate(args) == []


@pytest.mark.parametrize("names, message", [
    (["forest", "ag/pasture"], "cannot be used as a file name"),
    (["forest", "Forest"], "differ only in case"),
])
def test_validate_apply_all_scenario_file_names(args, tmp_path, names, message):
    path = tmp_path / "bad_names.gpkg"
    _write_polygons(path, [(name, _pixel_box(0, 0, 5, 5)) for name in names])
    args["scenarios_vector_path"] = str(path)
    # Fine when parcels name their scenario; not when names become files.
    assert invest_wallpaper_scenarios.validate(args) == []
    args["apply_all_scenarios"] = True
    warnings = invest_wallpaper_scenarios.validate(args)
    assert [keys for keys, _ in warnings] == [["scenarios_vector_path"]]
    assert message in warnings[0][1]


def test_execute_apply_all_scenarios(table_args):
    args = table_args
    args["apply_all_scenarios"] = True
    args["results_suffix"] = "v2"
    registry = invest_wallpaper_scenarios.execute(args)
    workspace = Path(args["workspace_dir"])

    assert "wallpaper_[NAME]" not in registry
    assert not (workspace / "lulc_wallpaper_v2.tif").exists()
    for name in ["lulc", "cover"]:
        base = gdal.Open(str(workspace.parent / f"{name}.tif")).ReadAsArray()
        assert sorted(registry["scenario_[NAME]_[SCENARIO]"][name]) == ["ag", "forest"]
        for scenario in SCENARIO_WINDOWS:
            output_path = Path(registry["scenario_[NAME]_[SCENARIO]"][name][scenario])
            assert output_path == workspace / f"{name}_scenarios" / f"{scenario}_v2.tif"
            np.testing.assert_array_equal(
                gdal.Open(str(output_path)).ReadAsArray(), _expected(base, scenario))

    # One mask for both rasters, marking every parcel.
    mask = gdal.Open(str(
        workspace / "intermediate_outputs" / "parcel_mask_lulc_v2.tif")).ReadAsArray()
    assert set(np.unique(mask)) == {0, 1}
    assert not (workspace / "intermediate_outputs" / "parcel_mask_cover_v2.tif").exists()


@pytest.mark.parametrize("apply_all", [False, True])
def test_model_spec_execute_checks_outputs_and_reports(table_args, apply_all):
    """InVEST's own wrapper: the outputs match the spec and the report renders."""
    table_args["apply_all_scenarios"] = apply_all
    invest_wallpaper_scenarios.MODEL_SPEC.execute(
        table_args, check_outputs=True, generate_report=True)
    reports = list(Path(table_args["workspace_dir"]).glob("*report*.html"))
    assert len(reports) == 1
    html = reports[0].read_text()
    if apply_all:
        assert "lulc_scenarios/forest.tif" in html
        assert "cover_scenarios/forest.tif" in html


def test_report_colors_use_color_table(tmp_path):
    from invest_wallpaper_scenarios import report_maps

    array = np.array([[1, 2], [3, 255]], dtype=np.uint8)
    _write_raster(tmp_path / "ct.tif", array, gdal.GDT_Byte, nodata=255)
    raster = gdal.Open(str(tmp_path / "ct.tif"), gdal.GA_Update)
    band = raster.GetRasterBand(1)
    color_table = gdal.ColorTable()
    color_table.SetColorEntry(1, (255, 0, 0, 255))
    color_table.SetColorEntry(2, (0, 0, 255, 255))
    band.SetColorTable(color_table)
    band.SetCategoryNames(["", "Crop", "Forest"])
    raster = band = None

    path = str(tmp_path / "ct.tif")
    style = report_maps.raster_style(path, [report_maps.read_preview(path)])
    # Nodata is left out; values in the table keep its colors and names.
    assert list(style.classes) == [1, 2, 3]
    assert style.classes[1] == ((1.0, 0.0, 0.0, 1.0), "1 Crop")
    assert style.classes[2] == ((0.0, 0.0, 1.0, 1.0), "2 Forest")
    assert style.classes[3][1] == "3"  # outside the table: a fallback color


def test_report_colors_without_color_table(args):
    from invest_wallpaper_scenarios import report_maps

    # 99 distinct integers and no color table: too many classes, so continuous.
    path = args["raster_path"]
    style = report_maps.raster_style(path, [report_maps.read_preview(path)])
    assert not style.is_classes
    assert (style.vmin, style.vmax) == (1, 99)
