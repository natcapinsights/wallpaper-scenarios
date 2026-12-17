"""HTML report for the Wallpaper Scenarios plugin."""

import logging
import os
import time

import jinja2
import pandas
import pygeoprocessing
from natcap.invest import __version__
from natcap.invest.reports import jinja_env, raster_utils, report_constants
from natcap.invest.reports.raster_utils import RasterDatatype, RasterPlotConfig
from natcap.invest.spec import ModelSpec

LOGGER = logging.getLogger(__name__)


def _datatype(raster_path: str) -> RasterDatatype:
    """Plot integer rasters (e.g. land cover) as categories, others as numbers."""
    numpy_type = pygeoprocessing.get_raster_info(raster_path)["numpy_type"]
    if numpy_type().dtype.kind in "iu":
        return RasterDatatype.nominal
    return RasterDatatype.continuous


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
    # Imported here: the model spec imports this module while it is being
    # built, so a top-level import of the model module would be circular.
    from .wallpaper_scenarios import rasters_to_wallpaper

    rasters = rasters_to_wallpaper(args_dict)
    apply_all = model_spec.get_input("apply_all_scenarios").preprocess(
        args_dict.get("apply_all_scenarios"))
    input_spec = model_spec.get_input("raster_path")

    sections = []
    for name, input_path in rasters.items():
        datatype = _datatype(input_path)
        plot_configs = [
            RasterPlotConfig(
                raster_path=input_path, datatype=datatype, spec=input_spec,
                title="input"),
        ]
        if apply_all:
            output_spec = model_spec.get_output("scenario_[NAME]_[SCENARIO]")
            for scenario, output_path in file_registry[
                    "scenario_[NAME]_[SCENARIO]"][name].items():
                plot_configs.append(RasterPlotConfig(
                    raster_path=output_path, datatype=datatype,
                    spec=output_spec, title=scenario))
        else:
            plot_configs.append(RasterPlotConfig(
                raster_path=file_registry["wallpaper_[NAME]"][name],
                datatype=datatype,
                spec=model_spec.get_output("wallpaper_[NAME]"),
                title="wallpapered"))
        sections.append({
            "header": f"Raster: {name}",
            "img_src": raster_utils.plot_and_base64_encode_rasters(plot_configs),
            "img_caption": raster_utils.caption_raster_list(plot_configs),
        })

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
