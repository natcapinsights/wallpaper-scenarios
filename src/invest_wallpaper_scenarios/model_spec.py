"""InVEST model specification for the Wallpaper Scenarios plugin."""

from natcap.invest import gettext
from natcap.invest import spec

# Field naming the scenario in both the scenarios and the parcels vectors.
SCENARIO_FIELD = "scenario"

MODEL_SPEC = spec.ModelSpec(
    model_id="wallpaper_scenarios",
    model_title=gettext("Wallpaper Scenarios"),
    module_name="invest_wallpaper_scenarios",
    reporter="invest_wallpaper_scenarios.reporter",
    # Required by ModelSpec; may be empty.
    userguide="",
    about=gettext(
        "Build scenario rasters by tiling ('wallpapering') a region of each "
        "input raster into parcels. Each scenario polygon marks a region of "
        "the raster to copy; each parcel is filled with its scenario's "
        "region, repeated across the raster."
    ),
    input_field_order=[
        ["workspace_dir", "results_suffix"],
        ["raster_path", "use_rasters_table", "rasters_table_path"],
        ["scenarios_vector_path", "parcels_vector_path", "apply_all_scenarios"],
    ],
    # Scenario regions and parcels are usually in different places.
    validate_spatial_overlap=False,
    inputs=[
        spec.WORKSPACE,
        spec.SUFFIX,
        spec.N_WORKERS,
        spec.SingleBandRasterInput(
            id="raster_path",
            name=gettext("raster"),
            about=gettext(
                "The raster to wallpaper, e.g. a land use/land cover map. Only "
                "band 1 is used. The output is named after this file. Required "
                "unless a rasters table is used instead."
            ),
            data_type=float,
            units=None,
            projected=None,
            required="not use_rasters_table",
            allowed="not use_rasters_table",
        ),
        spec.BooleanInput(
            id="use_rasters_table",
            name=gettext("use a rasters table"),
            about=gettext(
                "Wallpaper several rasters at once, listed in a table, instead "
                "of a single raster."
            ),
            required=False,
        ),
        spec.CSVInput(
            id="rasters_table_path",
            name=gettext("rasters table"),
            about=gettext(
                "A table of the rasters to wallpaper. Each raster is processed "
                "independently and produces its own output. Required if using "
                "a rasters table."
            ),
            required="use_rasters_table",
            allowed="use_rasters_table",
            columns=[
                spec.StringInput(
                    id="name",
                    about=gettext(
                        "A unique name for this raster, used in its output file "
                        "name. Letters, numbers, underscores and hyphens only."
                    ),
                    regexp="[a-zA-Z0-9_-]+",
                ),
                spec.SingleBandRasterInput(
                    id="raster_path",
                    about=gettext(
                        "Path to a raster to wallpaper, e.g. a land use/land "
                        "cover map. Only band 1 is used. Relative paths are "
                        "relative to the table."
                    ),
                    data_type=float,
                    units=None,
                    projected=None,
                ),
            ],
            index_col="name",
        ),
        spec.VectorInput(
            id="scenarios_vector_path",
            name=gettext("scenarios"),
            about=gettext(
                "Polygons, one per scenario. The bounding box of each polygon "
                "marks the region of every raster that is used as that "
                "scenario's tile."
            ),
            geometry_types={"POLYGON", "MULTIPOLYGON"},
            fields=[
                spec.StringInput(
                    id=SCENARIO_FIELD,
                    about=gettext(
                        "Unique name of the scenario, matched against the "
                        "scenario field of the parcels."
                    ),
                ),
            ],
            projected=None,
        ),
        spec.VectorInput(
            id="parcels_vector_path",
            name=gettext("parcels"),
            about=gettext(
                "Polygons to fill with a scenario's tile. Parcels naming a "
                "scenario that is not in the scenarios vector are skipped."
            ),
            geometry_types={"POLYGON", "MULTIPOLYGON"},
            fields=[
                spec.StringInput(
                    id=SCENARIO_FIELD,
                    about=gettext(
                        "Name of the scenario to fill this parcel with. Not "
                        "used when applying every scenario to all parcels."
                    ),
                    required="not apply_all_scenarios",
                ),
            ],
            projected=None,
        ),
        spec.BooleanInput(
            id="apply_all_scenarios",
            name=gettext("apply every scenario to all parcels"),
            about=gettext(
                "Instead of filling each parcel with the scenario it names, "
                "fill all parcels with each scenario in turn, making one "
                "raster per scenario in a folder per input raster. Scenario "
                "names are used as file names."
            ),
            required=False,
        ),
    ],
    outputs=[
        spec.SingleBandRasterOutput(
            id="wallpaper_[NAME]",
            path="[NAME]_wallpaper.tif",
            created_if="not apply_all_scenarios",
            about=gettext(
                "The raster with the given name (its file name, or its name in "
                "the rasters table), with each parcel filled from its "
                "scenario's tile."
            ),
            data_type=float,
            units=None,
        ),
        spec.SingleBandRasterOutput(
            id="scenario_[NAME]_[SCENARIO]",
            path="[NAME]_scenarios/[SCENARIO].tif",
            created_if="apply_all_scenarios",
            about=gettext(
                "The raster with the given name, with every parcel filled "
                "from the given scenario's tile. One per scenario."
            ),
            data_type=float,
            units=None,
        ),
        spec.VectorOutput(
            id="parcels_scenario_id",
            path="intermediate_outputs/parcels_scenario_id.gpkg",
            created_if="not apply_all_scenarios",
            about=gettext(
                "The parcels that match a scenario, with the integer id of "
                "that scenario."
            ),
            geometry_types={"POLYGON", "MULTIPOLYGON"},
            fields=[
                spec.StringOutput(
                    id=SCENARIO_FIELD,
                    about=gettext("Name of the scenario."),
                ),
                spec.IntegerOutput(
                    id="scenario_id",
                    about=gettext(
                        "Integer id of the scenario: its position in the "
                        "scenarios vector, starting at 1."
                    ),
                ),
            ],
        ),
        spec.SingleBandRasterOutput(
            id="parcel_mask_[NAME]",
            path="intermediate_outputs/parcel_mask_[NAME].tif",
            about=gettext(
                "Scenario id of the parcel at each pixel (0 where there is no "
                "parcel), on the grid of the raster with the given name. When "
                "applying every scenario to all parcels, 1 marks every parcel. "
                "Rasters on the same grid share one mask."
            ),
            data_type=int,
            units=None,
        ),
        spec.TASKGRAPH_CACHE,
    ],
)
