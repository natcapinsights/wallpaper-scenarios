"""HTML report for the Wallpaper Scenarios plugin."""

import logging
import os
import time
from pathlib import Path

import jinja2
import pandas
import pygeoprocessing
from natcap.invest import __version__
from natcap.invest.reports import jinja_env, raster_utils, report_constants
from natcap.invest.spec import ModelSpec

from . import report_maps

LOGGER = logging.getLogger(__name__)


def _output_stats(file_registry: dict, workspace_dir: str) -> pandas.DataFrame:
    """Stats of the output rasters, one row per raster.

    ``raster_workspace_summary`` names rows by file name alone, but scenario
    rasters of different input rasters share names (``lulc_scenarios/forest.tif``
    and ``cover_scenarios/forest.tif``). Summarize each folder separately and
    name rows by their path in the workspace.
    """
    tables = []
    for key, value in file_registry.items():
        groups = value.values() if key == "scenario_[NAME]_[SCENARIO]" else [value]
        for group in groups:
            table = raster_utils.raster_workspace_summary({key: group})
            if table.empty:
                continue
            paths = group.values() if isinstance(group, dict) else [group]
            relpaths = {
                os.path.basename(path): os.path.relpath(path, workspace_dir)
                for path in paths}
            tables.append(table.rename(index=lambda f: relpaths.get(f, f)))
    return pandas.concat(tables) if tables else pandas.DataFrame()


def _raster_section(name, input_path, outputs, args, model_spec, apply_all):
    """The figures for one input raster.

    Args:
        name: the raster's name in the outputs.
        input_path: the input raster.
        outputs: (title, path) of each output made from it.
        args: the model's arguments.
        model_spec: the model's ``MODEL_SPEC``.
        apply_all: whether every scenario was applied to all parcels.
    """
    # Imported here: the model spec imports this module while it is being
    # built, so a top-level import of the model module would be circular.
    from .model_spec import SCENARIO_FIELD
    from .wallpaper_scenarios import _extract_tile, _read_scenarios

    input_preview = report_maps.read_preview(input_path)
    output_previews = [(title, report_maps.read_preview(path)) for title, path in outputs]
    # One color mapping for the input and all its outputs.
    style = report_maps.raster_style(
        input_path, [input_preview] + [preview for _, preview in output_previews])

    scenarios, scenarios_wkt = _read_scenarios(Path(args["scenarios_vector_path"]))
    parcels = report_maps.read_parcels(
        args["parcels_vector_path"], input_preview.projection_wkt,
        None if apply_all else SCENARIO_FIELD)
    tiles = {s.name: _extract_tile(s.bounds, scenarios_wkt, input_path) for s in scenarios}
    nodata = pygeoprocessing.get_raster_info(input_path)["nodata"][0]

    input_about = model_spec.get_input("raster_path").about
    output_about = model_spec.get_output(
        "scenario_[NAME]_[SCENARIO]" if apply_all else "wallpaper_[NAME]").about
    figures = [
        {
            "title": f"{name}: scenarios and parcels",
            "img_src": report_maps.plot_inputs(
                input_path, input_preview, style, scenarios, scenarios_wkt,
                parcels, label_parcels=not apply_all),
            "caption": [
                "Scenarios:Each box is a scenario's tile: the region of the "
                "raster, under the bounding box of its scenario polygon, that "
                "is copied into parcels.",
                "Parcels:" + (
                    "The polygons filled with every scenario in turn."
                    if apply_all else
                    "The polygons to fill, each labeled with the scenario it "
                    "is filled with (when there are few enough to label)."),
            ],
        },
        {
            "title": f"{name}: scenario tiles",
            "img_src": report_maps.plot_tiles(tiles, nodata, style),
            "caption": [
                "Scenario tiles:Each scenario's tile, enlarged. Parcels are "
                "filled with copies of it laid edge to edge from the raster's "
                "upper-left corner."],
        },
        {
            "title": f"{name}: results",
            "img_src": report_maps.plot_results(
                [("input", input_preview)] + output_previews, style, parcels),
            "caption": [f"input:{input_about}"] + [
                f"{title}:{output_about}" for title, _ in output_previews] + [
                "Dashed lines:The parcels."],
        },
    ]
    return {"header": f"Raster: {name}", "figures": figures}


def report(
    file_registry: dict,
    args_dict: dict,
    model_spec: ModelSpec,
    target_html_filepath: str,
):
    """Generate an HTML summary of model results.

    Args:
        file_registry (dict): the ``FileRegistry.registry`` returned by
            ``execute``.
        args_dict (dict): the arguments passed to ``execute``.
        model_spec (natcap.invest.spec.ModelSpec): the model's ``MODEL_SPEC``.
        target_html_filepath (str): path of the HTML file to create.

    Returns:
        ``None``
    """
    # Imported here: see _raster_section.
    from .wallpaper_scenarios import rasters_to_wallpaper

    rasters = rasters_to_wallpaper(args_dict)
    apply_all = model_spec.get_input("apply_all_scenarios").preprocess(
        args_dict.get("apply_all_scenarios"))

    sections = []
    for name, input_path in rasters.items():
        if apply_all:
            outputs = list(file_registry["scenario_[NAME]_[SCENARIO]"][name].items())
        else:
            outputs = [("wallpapered", file_registry["wallpaper_[NAME]"][name])]
        sections.append(_raster_section(
            name, input_path, outputs, args_dict, model_spec, apply_all))

    input_raster_stats_table = raster_utils.raster_inputs_summary(
        args_dict, model_spec).to_html(na_rep="")
    output_raster_stats_table = _output_stats(
        file_registry, args_dict["workspace_dir"]).to_html(na_rep="")

    env = jinja2.Environment(
        loader=jinja2.PackageLoader("invest_wallpaper_scenarios", "templates"),
        autoescape=jinja2.select_autoescape(),
        undefined=jinja2.StrictUndefined)
    template = env.get_template("report.html")

    with open(target_html_filepath, "w", encoding="utf-8") as target_file:
        target_file.write(template.render(
            report_script=model_spec.reporter,
            invest_version=__version__,
            report_filepath=target_html_filepath,
            model_id=model_spec.model_id,
            model_name=model_spec.model_title,
            model_description=model_spec.about,
            userguide_page=model_spec.userguide,
            timestamp=time.strftime("%Y-%m-%d %H:%M"),
            args_dict=args_dict,
            sections=sections,
            input_raster_stats_table=input_raster_stats_table,
            output_raster_stats_table=output_raster_stats_table,
            stats_table_note=report_constants.STATS_TABLE_NOTE,
            model_spec_outputs=model_spec.outputs,
            invest_reports_env=jinja_env,
        ))

    LOGGER.info(f"Created {target_html_filepath}")
