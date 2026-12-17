"""Wallpaper Scenarios: tile a region of a raster into parcels.

For each raster (one, or each in the rasters table), a "tile" is cut from the
raster under the bounding box of every scenario polygon. Each parcel polygon
names a scenario; the pixels under it are filled with that scenario's tile,
repeated across the whole raster and anchored at the raster's upper-left
corner. Alternatively, every scenario is applied to all parcels in turn,
making one raster per scenario.
"""

from __future__ import annotations

import logging
import dataclasses
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pygeoprocessing
from natcap.invest import spec, validation
from osgeo import gdal, ogr

from .model_spec import MODEL_SPEC, SCENARIO_FIELD

LOGGER = logging.getLogger(__name__)

# Field of the intermediate parcels vector holding the scenario id to burn.
SCENARIO_ID_FIELD = "scenario_id"
# Value in the parcel mask meaning "no parcel here". Scenario ids start at 1.
MASK_NODATA = 0
# Mask value for every parcel when each scenario is applied to all parcels.
ALL_PARCELS_ID = 1
# Characters that cannot appear in a file name on some operating system.
UNSAFE_FILE_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Pixels read and written per window: several 256x256 GeoTIFF blocks, so the
# blocks of one window compress in parallel.
WINDOW_PIXELS = 2**22
# pygeoprocessing's tiled, LZW-compressed GeoTIFF defaults, compressing on all
# cores.
GTIFF_CREATION_OPTIONS = (
    pygeoprocessing.geoprocessing.DEFAULT_GTIFF_CREATION_TUPLE_OPTIONS[0],
    (
        *pygeoprocessing.geoprocessing.DEFAULT_GTIFF_CREATION_TUPLE_OPTIONS[1],
        "NUM_THREADS=ALL_CPUS",
    ),
)


@dataclass(frozen=True)
class Scenario:
    """A scenario polygon: its id, name and bounding box."""

    id: int
    name: str
    bounds: tuple[float, float, float, float]  # x_min, y_min, x_max, y_max


def execute(args: dict) -> dict:
    """Wallpaper Scenarios.

    Args:
        args['workspace_dir'] (str): output directory.
        args['results_suffix'] (str): optional suffix for output file names.
        args['n_workers'] (int): optional taskgraph n_workers.
        args['raster_path'] (str): the raster to wallpaper. Required unless
            ``use_rasters_table`` is true. The output is named after it.
        args['use_rasters_table'] (bool): optional. If true, wallpaper the
            rasters listed in ``rasters_table_path`` instead.
        args['rasters_table_path'] (str): CSV with columns ``name`` and
            ``raster_path`` listing the rasters to wallpaper. Required if
            ``use_rasters_table`` is true.
        args['scenarios_vector_path'] (str): polygons with a ``scenario``
            name field; each marks the region of every raster to use as that
            scenario's tile.
        args['parcels_vector_path'] (str): polygons to fill. Unless
            ``apply_all_scenarios`` is true, each has a ``scenario`` field
            naming the scenario to fill it with.
        args['apply_all_scenarios'] (bool): optional. If true, ignore the
            parcels' scenarios and instead make one raster per scenario,
            with every parcel filled from that scenario's tile.

    Returns:
        The file registry: a dictionary of the output paths.

    """
    args, file_registry, task_graph = MODEL_SPEC.setup(args)
    apply_all = bool(args["apply_all_scenarios"])

    rasters = rasters_to_wallpaper(args)
    scenarios, scenarios_wkt = _read_scenarios(Path(args["scenarios_vector_path"]))
    if apply_all:
        _check_scenario_file_names(scenarios)
    LOGGER.info(
        "%d rasters, %d scenarios: %s",
        len(rasters),
        len(scenarios),
        ", ".join(s.name for s in scenarios),
    )

    # Task kwargs are str, not Path: taskgraph only recognizes str file paths
    # when deciding whether inputs changed since the last run.
    if apply_all:
        # Every parcel gets the same mask value; each scenario fills them all.
        parcels_task = None
        mask_kwargs = {
            "parcels_vector_path": args["parcels_vector_path"],
            "datatype": gdal.GDT_Byte,
            "burn_value": ALL_PARCELS_ID,
        }
    else:
        parcels_task = task_graph.add_task(
            func=_write_parcels_with_scenario_ids,
            kwargs={
                "parcels_vector_path": args["parcels_vector_path"],
                "scenario_name_to_id": {s.name: s.id for s in scenarios},
                "target_vector_path": file_registry["parcels_scenario_id"],
            },
            target_path_list=[file_registry["parcels_scenario_id"]],
            task_name="assign scenario ids to parcels",
        )
        mask_kwargs = {
            "parcels_vector_path": file_registry["parcels_scenario_id"],
            "datatype": _mask_datatype(len(scenarios)),
        }

    # Rasters on the same grid share one parcel mask.
    mask_tasks_by_grid = {}
    scenario_paths = {}
    for name, raster_path in rasters.items():
        info = pygeoprocessing.get_raster_info(raster_path)
        grid = (tuple(info["geotransform"]), tuple(info["raster_size"]), info["projection_wkt"])
        if grid not in mask_tasks_by_grid:
            mask_path = file_registry["parcel_mask_[NAME]", name]
            mask_tasks_by_grid[grid] = (
                mask_path,
                task_graph.add_task(
                    func=_rasterize_parcels,
                    kwargs={
                        **mask_kwargs,
                        "base_raster_path": raster_path,
                        "target_mask_path": mask_path,
                    },
                    target_path_list=[mask_path],
                    dependent_task_list=[parcels_task] if parcels_task else [],
                    task_name=f"rasterize parcels on the grid of {name}",
                ),
            )
        mask_path, mask_task = mask_tasks_by_grid[grid]

        if apply_all:
            jobs = []
            for scenario in scenarios:
                target_path = file_registry["scenario_[NAME]_[SCENARIO]", name, scenario.name]
                scenario_paths.setdefault(name, {})[scenario.name] = target_path
                jobs.append((
                    target_path,
                    [dataclasses.replace(scenario, id=ALL_PARCELS_ID)],
                    f"wallpaper {name} with scenario {scenario.name}",
                ))
        else:
            jobs = [(
                file_registry["wallpaper_[NAME]", name],
                scenarios,
                f"wallpaper {name}",
            )]
        for target_path, job_scenarios, task_name in jobs:
            task_graph.add_task(
                func=_wallpaper_raster,
                kwargs={
                    "base_raster_path": raster_path,
                    "mask_raster_path": mask_path,
                    "scenarios": job_scenarios,
                    "scenarios_wkt": scenarios_wkt,
                    "target_raster_path": target_path,
                },
                target_path_list=[target_path],
                dependent_task_list=[mask_task],
                task_name=task_name,
            )

    task_graph.close()
    task_graph.join()

    if apply_all:
        # FileRegistry nests two-field patterns by the first field but keeps
        # only the last second-field entry under it, so set the full mapping
        # {raster name: {scenario name: path}} here.
        file_registry.registry["scenario_[NAME]_[SCENARIO]"] = scenario_paths
    LOGGER.info("Done!")
    return file_registry.registry


def rasters_to_wallpaper(args: dict) -> dict[str, str]:
    """Map each raster's output name to its path, from either input mode.

    With ``use_rasters_table``, the names and paths come from the rasters
    table. Otherwise there is one raster, named after its file.
    """
    use_table = MODEL_SPEC.get_input("use_rasters_table").preprocess(
        args.get("use_rasters_table"))
    if use_table:
        table = MODEL_SPEC.get_input("rasters_table_path").get_validated_dataframe(
            args["rasters_table_path"])
        return table["raster_path"].to_dict()
    return {Path(args["raster_path"]).stem: args["raster_path"]}


@validation.invest_validator
def validate(args, limit_to=None):
    """Validate args against the model spec, and check scenario names."""
    warnings = validation.validate(args, MODEL_SPEC)
    invalid_keys = validation.get_invalid_keys(warnings)
    apply_all = MODEL_SPEC.get_input("apply_all_scenarios").preprocess(
        args.get("apply_all_scenarios"))

    def _check(key):
        return (
            args.get(key)
            and key not in invalid_keys
            and limit_to in (None, key)
        )

    if _check("scenarios_vector_path"):
        try:
            scenarios, _ = _read_scenarios(Path(args["scenarios_vector_path"]))
            if apply_all:
                _check_scenario_file_names(scenarios)
        except ValueError as error:
            warnings.append((["scenarios_vector_path"], str(error)))

    # The spec only checks unconditionally required fields, so check the
    # parcels' scenario field here when it is needed.
    if not apply_all and _check("parcels_vector_path"):
        vector = gdal.OpenEx(os.fspath(args["parcels_vector_path"]), gdal.OF_VECTOR)
        field_names = [defn.GetName() for defn in vector.GetLayer().schema]
        vector = None
        if message := spec.check_headers([SCENARIO_FIELD], field_names, "field"):
            warnings.append((["parcels_vector_path"], message))
    return warnings


def _read_scenarios(vector_path: Path) -> tuple[list[Scenario], str]:
    """Read the scenario polygons, numbering them from 1 in layer order.

    Returns:
        The scenarios, and the WKT of the vector's coordinate system.

    Raises:
        ValueError if a scenario name is empty or repeated.

    """
    vector = gdal.OpenEx(os.fspath(vector_path), gdal.OF_VECTOR)
    layer = vector.GetLayer()
    scenarios = []
    seen = set()
    for scenario_id, feature in enumerate(layer, start=1):
        name = feature.GetField(SCENARIO_FIELD)
        if name is None or str(name).strip() == "":
            raise ValueError(
                f"feature {feature.GetFID()} of {vector_path} has no "
                f"{SCENARIO_FIELD!r} value"
            )
        name = str(name)
        if name in seen:
            raise ValueError(f"scenario {name!r} appears more than once in {vector_path}")
        seen.add(name)
        x_min, x_max, y_min, y_max = feature.GetGeometryRef().GetEnvelope()
        scenarios.append(Scenario(scenario_id, name, (x_min, y_min, x_max, y_max)))
    if not scenarios:
        raise ValueError(f"{vector_path} has no scenario polygons")
    return scenarios, layer.GetSpatialRef().ExportToWkt()


def _check_scenario_file_names(scenarios: list[Scenario]) -> None:
    """Check that scenario names can be used as output file names.

    Raises:
        ValueError if a name has a character not allowed in file names,
        starts or ends with a space or ends with a period, or differs from
        another only in case (the same file on most Windows and macOS disks).

    """
    seen = {}
    for scenario in scenarios:
        name = scenario.name
        if UNSAFE_FILE_NAME_CHARS.search(name) or name != name.strip() or name.endswith("."):
            raise ValueError(
                f"scenario {name!r} cannot be used as a file name: it must not "
                'contain any of < > : " / \\ | ? *, start or end with a space, '
                "or end with a period"
            )
        if (key := name.casefold()) in seen:
            raise ValueError(
                f"scenarios {seen[key]!r} and {name!r} differ only in case, so "
                "their output files would clash"
            )
        seen[key] = name


def _extract_tile(
    bounds: tuple[float, float, float, float],
    bounds_projection_wkt: str,
    raster_path: str | Path,
) -> np.ndarray:
    """Read the block of band 1 of a raster that covers a bounding box.

    Args:
        bounds: (x_min, y_min, x_max, y_max) of the region to extract.
        bounds_projection_wkt: WKT of the coordinate system of ``bounds``.
        raster_path: raster to read from.

    Returns:
        The 2D array of pixels within ``bounds``, clipped to the raster.

    """
    raster_info = pygeoprocessing.get_raster_info(os.fspath(raster_path))
    x_min, y_min, x_max, y_max = pygeoprocessing.transform_bounding_box(
        list(bounds), bounds_projection_wkt, raster_info["projection_wkt"]
    )
    inv_gt = gdal.InvGeoTransform(raster_info["geotransform"])
    # Upper-left and lower-right corners in pixel space. Round off float
    # noise before floor(): a bound on a pixel edge can come out as
    # 3.9999999999986 and would otherwise lose a whole row or column.
    col_min, row_min = (
        math.floor(round(v, 6)) for v in gdal.ApplyGeoTransform(inv_gt, x_min, y_max))
    col_max, row_max = (
        math.floor(round(v, 6)) for v in gdal.ApplyGeoTransform(inv_gt, x_max, y_min))

    n_cols, n_rows = raster_info["raster_size"]
    col_min, col_max = max(col_min, 0), min(col_max, n_cols)
    row_min, row_max = max(row_min, 0), min(row_max, n_rows)
    if col_max <= col_min or row_max <= row_min:
        raise ValueError(f"scenario bounds {bounds} do not overlap {raster_path}")

    raster = gdal.OpenEx(os.fspath(raster_path), gdal.OF_RASTER)
    return raster.GetRasterBand(1).ReadAsArray(
        xoff=col_min, yoff=row_min, win_xsize=col_max - col_min, win_ysize=row_max - row_min
    )


def _write_parcels_with_scenario_ids(
    parcels_vector_path: str | Path,
    scenario_name_to_id: dict[str, int],
    target_vector_path: str | Path,
) -> None:
    """Copy the parcels that name a known scenario, adding its integer id.

    Parcels whose scenario is not in ``scenario_name_to_id`` are left out,
    with a warning.
    """
    parcels_vector = gdal.OpenEx(os.fspath(parcels_vector_path), gdal.OF_VECTOR)
    parcels_layer = parcels_vector.GetLayer()

    target_path = os.fspath(target_vector_path)
    driver = ogr.GetDriverByName("GPKG")
    if os.path.exists(target_path):
        driver.DeleteDataSource(target_path)
    target_vector = driver.CreateDataSource(target_path)
    target_layer = target_vector.CreateLayer(
        Path(target_vector_path).stem, parcels_layer.GetSpatialRef(), ogr.wkbUnknown
    )
    target_layer.CreateField(ogr.FieldDefn(SCENARIO_FIELD, ogr.OFTString))
    target_layer.CreateField(ogr.FieldDefn(SCENARIO_ID_FIELD, ogr.OFTInteger))
    target_defn = target_layer.GetLayerDefn()

    unmatched = {}
    n_parcels = 0
    target_layer.StartTransaction()
    for parcel in parcels_layer:
        n_parcels += 1
        name = parcel.GetField(SCENARIO_FIELD)
        name = None if name is None else str(name)
        if name not in scenario_name_to_id:
            unmatched[name] = unmatched.get(name, 0) + 1
            continue
        feature = ogr.Feature(target_defn)
        feature.SetGeometry(parcel.GetGeometryRef())
        feature.SetField(SCENARIO_FIELD, name)
        feature.SetField(SCENARIO_ID_FIELD, scenario_name_to_id[name])
        target_layer.CreateFeature(feature)
    target_layer.CommitTransaction()
    target_layer = target_vector = None

    if unmatched:
        LOGGER.warning(
            "%d of %d parcels name a scenario not in the scenarios vector and "
            "are skipped: %s",
            sum(unmatched.values()),
            n_parcels,
            ", ".join(f"{name!r} ({count})" for name, count in sorted(
                unmatched.items(), key=lambda item: str(item[0]))),
        )


def _mask_datatype(max_id: int) -> int:
    """Return the smallest unsigned GDAL type that holds ``max_id``."""
    if max_id <= np.iinfo(np.uint8).max:
        return gdal.GDT_Byte
    if max_id <= np.iinfo(np.uint16).max:
        return gdal.GDT_UInt16
    return gdal.GDT_UInt32


def _rasterize_parcels(
    parcels_vector_path: str | Path,
    base_raster_path: str | Path,
    target_mask_path: str | Path,
    datatype: int,
    burn_value: int | None = None,
) -> None:
    """Burn parcels onto a grid matching ``base_raster_path``.

    Burns each parcel's scenario id field, or ``burn_value`` for every parcel
    if given.
    """
    if burn_value is None:
        rasterize_kwargs = {"option_list": [f"ATTRIBUTE={SCENARIO_ID_FIELD}"]}
    else:
        rasterize_kwargs = {"burn_values": [burn_value]}
    pygeoprocessing.new_raster_from_base(
        os.fspath(base_raster_path),
        os.fspath(target_mask_path),
        datatype,
        [MASK_NODATA],
        fill_value_list=[MASK_NODATA],
        raster_driver_creation_tuple=GTIFF_CREATION_OPTIONS,
    )
    pygeoprocessing.rasterize(
        os.fspath(parcels_vector_path),
        os.fspath(target_mask_path),
        **rasterize_kwargs,
    )


def _wallpaper_raster(
    base_raster_path: str | Path,
    mask_raster_path: str | Path,
    scenarios: list[Scenario],
    scenarios_wkt: str,
    target_raster_path: str | Path,
) -> None:
    """Write a copy of band 1 of a raster with parcels filled from tiles.

    Args:
        base_raster_path: raster whose band 1 is copied to the target.
        mask_raster_path: raster on the same grid as the base, holding the
            scenario id to wallpaper at each pixel, or ``MASK_NODATA``.
        scenarios: the scenarios, whose tiles are cut from the base raster
            and matched to the mask by ``id``.
        scenarios_wkt: WKT of the coordinate system of the scenario bounds.
        target_raster_path: the raster to create.

    """
    tiles = {}
    for scenario in scenarios:
        LOGGER.info('extracting tile for scenario "%s"', scenario.name)
        tiles[scenario.id] = _extract_tile(scenario.bounds, scenarios_wkt, base_raster_path)

    base_info = pygeoprocessing.get_raster_info(os.fspath(base_raster_path))
    pygeoprocessing.new_raster_from_base(
        os.fspath(base_raster_path),
        os.fspath(target_raster_path),
        base_info["datatype"],
        [base_info["nodata"][0]],
        raster_driver_creation_tuple=GTIFF_CREATION_OPTIONS,
    )
    base_raster = gdal.OpenEx(os.fspath(base_raster_path), gdal.OF_RASTER)
    base_band = base_raster.GetRasterBand(1)
    mask_raster = gdal.OpenEx(os.fspath(mask_raster_path), gdal.OF_RASTER)
    mask_band = mask_raster.GetRasterBand(1)
    # NUM_THREADS must also be an open option: creation options do not carry
    # over when the file is reopened for writing.
    target_raster = gdal.OpenEx(
        os.fspath(target_raster_path),
        gdal.OF_RASTER | gdal.GA_Update,
        open_options=["NUM_THREADS=ALL_CPUS"],
    )
    target_band = target_raster.GetRasterBand(1)
    if (color_table := base_band.GetColorTable()) is not None:
        target_band.SetColorTable(color_table)

    # One pass, writing each block once: GeoTIFF compresses a block every time
    # it is written, so rewriting blocks costs time and grows the file.
    for offsets in pygeoprocessing.iterblocks(
        (os.fspath(target_raster_path), 1), largest_block=WINDOW_PIXELS, offset_only=True
    ):
        block = base_band.ReadAsArray(**offsets)
        mask = mask_band.ReadAsArray(**offsets)
        if mask.any():  # MASK_NODATA is 0, so any() means "has parcels"
            _fill_block(block, mask, tiles, offsets["xoff"], offsets["yoff"])
        target_band.WriteArray(block, xoff=offsets["xoff"], yoff=offsets["yoff"])

    target_band.FlushCache()
    target_band = target_raster = None


def _fill_block(
    block: np.ndarray,
    mask: np.ndarray,
    tiles: dict[int, np.ndarray],
    xoff: int,
    yoff: int,
) -> None:
    """Fill the masked pixels of ``block`` in place from the matching tiles.

    The tile pattern is anchored at the raster's upper-left corner, so the
    tile pixel for raster pixel (row, col) is (row % height, col % width).
    """
    rows, cols = np.nonzero(mask)
    ids = mask[rows, cols]
    for scenario_id, tile in tiles.items():
        selected = ids == scenario_id
        if not selected.any():
            continue
        tile_rows, tile_cols = tile.shape
        r, c = rows[selected], cols[selected]
        block[r, c] = tile[(r + yoff) % tile_rows, (c + xoff) % tile_cols]
