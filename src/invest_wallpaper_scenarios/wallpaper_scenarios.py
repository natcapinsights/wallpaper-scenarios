"""Tile a raster by another raster in an area defined by a mask."""

import argparse
import logging
import os
import sys

from osgeo import gdal
import pygeoprocessing
import numpy
import geopandas as gpd

gdal.SetCacheMax(2**27)

logging.basicConfig(
    level=logging.DEBUG,
    format=(
        "%(asctime)s (%(relativeCreated)d) %(levelname)s %(name)s"
        " [%(funcName)s:%(lineno)d] %(message)s"
    ),
    stream=sys.stdout,
)

LOGGER = logging.getLogger(__name__)


def _makedirs(dir_path):
    """Make a directory at `dir_path`."""
    try:
        os.makedirs(dir_path)
    except OSError:
        pass


def _get_vector_fields(vector_path, field_name):
    """Return list of unique values in `field_name` in `vector_path`."""
    vector = gdal.OpenEx(str(vector_path), gdal.OF_VECTOR)
    layer = vector.GetLayer()
    return {feature.GetField(field_name) for feature in layer}


def _extract_intersecting_array_from_raster(
    feature, feature_projection_wkt, raster_path
):
    """Extract numpy array from the raster that intersects with the feature.

    Args:
        feature (ogr.Feature): feature to use as a georeference to extract
            the array.
        feature_projection_wkt (str): a WKT form of the feature SRS.
        raster_path (pathlike): path to raster to extract the intersecting
            bounding box from.

    """
    raster_info = pygeoprocessing.get_raster_info(str(raster_path))
    raster_info = pygeoprocessing.get_raster_info(str(raster_path))
    raster = gdal.OpenEx(str(raster_path), gdal.OF_RASTER)
    raster_gt_inv = gdal.InvGeoTransform(raster_info["geotransform"])

    # get the boundary of the feature in non-interleaved format,
    # .GetEnvelope returns in interleaved i.e.
    # (x_min, x_max, y_min, y_max) to
    # (x_min, y_min, x_max, y_max)
    scenario_boundary = [
        feature.GetGeometryRef().GetEnvelope()[i] for i in [0, 2, 1, 3]
    ]
    scenario_bb = pygeoprocessing.transform_bounding_box(
        scenario_boundary, feature_projection_wkt, raster_info["projection_wkt"]
    )

    x_min, y_min = [
        int(v)
        for v in gdal.ApplyGeoTransform(raster_gt_inv, scenario_bb[0], scenario_bb[3])
    ]
    x_max, y_max = [
        int(v)
        for v in gdal.ApplyGeoTransform(raster_gt_inv, scenario_bb[2], scenario_bb[1])
    ]

    array = raster.ReadAsArray(
        xoff=x_min, yoff=y_min, xsize=x_max - x_min, ysize=y_max - y_min
    )
    return array


def _create_vector_mask(base_raster_path, vector_path, target_mask_raster_path):
    """Create a nodata/1 mask of `raster` that is 1 where vector covers.

    Args:
        base_raster_path (pathlike): path to base raster to use as size/projection
            for `target_mask_raster_path`.
        vector_path (pathlike): path to vector to use as mask for base
        target_mask_raster_path (pathlike): file that is created that is nodata
            by default and 1 where vector intersects.

    Returns:
        None.

    """
    pygeoprocessing.new_raster_from_base(
        str(base_raster_path), str(target_mask_raster_path), gdal.GDT_Byte, [0]
    )
    pygeoprocessing.rasterize(
        str(vector_path), str(target_mask_raster_path), burn_values=[1]
    )


def _wallpaper_raster(
    base_raster_path, mask_raster_path, wallpaper_array_dict, target_raster_path
):
    """Wallpaper array to base via masked raster.

    Args:
        base_raster_path (pathlike): path to base raster that is used as the
            non-mask raster.
        mask_raster_path (pathlike): path to raster containing IDs where base should
            be wallpapered with array of corresponding ID
        wallpaper_array_dict (dict): dictionary of wallpaper arrays keyed by
            ID in the mask raster.
        target_raster_path (pathlike): path to desired target raster.

    Returns:
        None

    """
    mask_raster = gdal.OpenEx(str(mask_raster_path), gdal.OF_RASTER)
    mask_band = mask_raster.GetRasterBand(1)

    base_info = pygeoprocessing.get_raster_info(str(base_raster_path))
    pygeoprocessing.new_raster_from_base(
        str(base_raster_path),
        str(target_raster_path),
        base_info["datatype"],
        base_info["nodata"],
    )
    target_raster = gdal.OpenEx(
        str(target_raster_path), gdal.OF_RASTER | gdal.GA_Update
    )
    target_band = target_raster.GetRasterBand(1)

    for offset_dict, base_array in pygeoprocessing.iterblocks(
        (str(base_raster_path), 1)
    ):
        mask_array = mask_band.ReadAsArray(**offset_dict)

        xoff = offset_dict["xoff"]
        yoff = offset_dict["yoff"]

        win_ysize = offset_dict["win_ysize"]
        win_xsize = offset_dict["win_xsize"]

        target_array = base_array.copy()
        for wallpaper_name, wallpaper_dict in wallpaper_array_dict.items():
            wallpaper_array = wallpaper_dict["array"]
            wallpaper_id = wallpaper_dict["id"]

            wallpaper_x = xoff % wallpaper_array.shape[1]
            wallpaper_y = yoff % wallpaper_array.shape[0]

            wallpaper_x_repeats = 1 + (
                (wallpaper_x + win_xsize) // wallpaper_array.shape[1]
            )
            wallpaper_y_repeats = 1 + (
                (wallpaper_y + win_ysize) // wallpaper_array.shape[0]
            )
            wallpaper_tiled = numpy.tile(
                wallpaper_array, (wallpaper_y_repeats, wallpaper_x_repeats)
            )[
                wallpaper_y : wallpaper_y + win_ysize,
                wallpaper_x : wallpaper_x + win_xsize,
            ]

            target_array = numpy.where(
                mask_array == wallpaper_id, wallpaper_tiled, target_array
            )

        target_band.WriteArray(target_array, xoff=xoff, yoff=yoff)


def execute(args: dict):
    """Execute the wallpapering of the raster.

    Args:
        args (dict): Dictionary containing the following args:
            raster_path_list (list): Paths to base raster to tile over
            scenarios_vector_path (pathlike): This vector defines the region in the
                base raster that will act as the tile to wallpaper.
            scenario_id_field (str): name of id field in the scenario polygon. Defaults to "id"
            scenario_name_field (str): name of label field in the scenario polygon. Defaults to "scenario"
            parcels_vector_path (pathlike): Polygons to tile the base raster over
                with the scenario region.
            parcels_scenario_name_field (str): Scenario indicator in the parcel
                vector. Defaults to "scenario"
            workspace_dir (pathlike): target directory. Defaults to "wallpaper_workspace"
            suffix (str): suffix for output files. Defaults to "wallpaper"

    """

    # Ensure args are valid, adding defaults where necessary
    args["scenario_id_field"] = args.get("scenario_id_field", "id")
    args["scenario_name_field"] = args.get("scenario_name_field", "scenario")
    args["parcels_scenario_name_field"] = args.get(
        "parcels_scenario_name_field", "scenario"
    )
    args["workspace_dir"] = args.get("workspace_dir", "wallpaper_workspace")
    args["suffix"] = args.get("suffix", "wallpaper")

    _makedirs(args["workspace_dir"])

    scenario_vector_info = pygeoprocessing.get_vector_info(
        str(args["scenarios_vector_path"])
    )

    parcel_scenario_id_field = "scenario_id"

    for raster_path in args["raster_path_list"]:
        LOGGER.info(f"processing base raster {raster_path}")
        basename = os.path.splitext(os.path.basename(raster_path))[0]
        churn_dir = os.path.join(args["workspace_dir"], f"churn")
        _makedirs(churn_dir)

        scenario_vector = gdal.OpenEx(
            str(args["scenarios_vector_path"]), gdal.OF_VECTOR
        )
        scenario_layer = scenario_vector.GetLayer()

        scenario_gdf = gpd.read_file(args["scenarios_vector_path"])
        scenario_remap_dict = dict(
            zip(
                scenario_gdf[args["scenario_name_field"]],
                scenario_gdf[args["scenario_id_field"]],
            )
        )

        scenario_array_dict = {}
        for scenario_feature in scenario_layer:
            scenario_id = scenario_feature.GetField(args["scenario_id_field"])
            scenario_name = scenario_feature.GetField(args["scenario_name_field"])
            LOGGER.info(f'extracting scenario array for scenario "{scenario_name}"')
            scenario_array = _extract_intersecting_array_from_raster(
                scenario_feature, scenario_vector_info["projection_wkt"], raster_path
            )
            scenario_array_dict[scenario_name] = {
                "id": scenario_id,
                "array": scenario_array,
            }

        parcel_mask_temp_vector_path = os.path.join(
            churn_dir, f"parcel_mask_{basename}.gpkg"
        )
        parcel_mask_raster_path = os.path.join(churn_dir, f"parcel_mask_{basename}.tif")

        # Create a vector mask
        parcel_gdf = gpd.read_file(args["parcels_vector_path"])
        assert parcel_scenario_id_field not in parcel_gdf.columns, (
            f"field {parcel_scenario_id_field} already exists in "
            f"{args['parcels_vector_path']}"
        )
        parcel_gdf[parcel_scenario_id_field] = parcel_gdf[
            args["parcels_scenario_name_field"]
        ].map(scenario_remap_dict)

        parcel_gdf.to_file(parcel_mask_temp_vector_path)

        # Create a vector mask
        LOGGER.info(
            f"rasterizing parcels from: \n\t{args['parcels_vector_path']} ON "
            f"\n\t{raster_path} TO \n\t{parcel_mask_raster_path}"
        )
        pygeoprocessing.new_raster_from_base(
            str(raster_path), str(parcel_mask_raster_path), gdal.GDT_Byte, [0]
        )
        pygeoprocessing.rasterize(
            str(parcel_mask_temp_vector_path),
            str(parcel_mask_raster_path),
            option_list=[f"ATTRIBUTE={parcel_scenario_id_field}"],
        )

        target_raster_path = os.path.join(
            args["workspace_dir"], f"{basename}_{args['suffix']}.tif"
        )
        LOGGER.info(
            f'wallpapering "{basename}" raster for ' f'scenario "{scenario_name}"'
        )
        _wallpaper_raster(
            raster_path,
            parcel_mask_raster_path,
            scenario_array_dict,
            target_raster_path,
        )


def main():
    """Entry point."""
    parser = argparse.ArgumentParser(
        description="Tile a raster by another raster with a mask"
    )
    parser.add_argument(
        "--raster_path_list",
        nargs="+",
        required=True,
        help="Paths to base raster to tile over",
    )
    parser.add_argument(
        "--scenarios_vector_path",
        help=(
            "This vector defines the region in the base raster that will act "
            "as the tile to wallpaper."
        ),
    )
    parser.add_argument(
        "--scenario_id_field",
        default="id",
        help="name of id field in the scenario polygon",
    )
    parser.add_argument(
        "--scenario_name_field",
        default="scenario",
        help="name of label field in the scenario polygon",
    )
    parser.add_argument(
        "--parcels_vector_path",
        help=("Polygons to tile the base raster over with the scenario region."),
    )
    parser.add_argument(
        "--parcels_scenario_name_field",
        default="scenario",
        help=("Scenario indicator in the parcel vector."),
    )
    parser.add_argument(
        "--workspace_dir", default="wallpaper_workspace", help="target directory"
    )
    parser.add_argument("--suffix", default="wallpaper", help="suffix for output files")
    args = parser.parse_args()

    execute(vars(args))


if __name__ == "__main__":
    main()
