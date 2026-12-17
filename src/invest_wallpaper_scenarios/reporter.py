"""HTML report for the Wallpaper Scenarios plugin."""

import logging
import time

import jinja2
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
    input_spec = model_spec.get_input("raster_path")
    output_spec = model_spec.get_output("wallpaper_[NAME]")

    sections = []
    for name, input_path in rasters.items():
        output_path = file_registry["wallpaper_[NAME]"][name]
        datatype = _datatype(input_path)
        plot_configs = [
            RasterPlotConfig(
                raster_path=input_path, datatype=datatype, spec=input_spec,
                title=f"{name} (input)"),
            RasterPlotConfig(
                raster_path=output_path, datatype=datatype, spec=output_spec,
                title=f"{name} (wallpapered)"),
        ]
        sections.append({
            "header": f"Raster: {name}",
            "img_src": raster_utils.plot_and_base64_encode_rasters(plot_configs),
            "img_caption": raster_utils.caption_raster_list(plot_configs),
        })

    input_raster_stats_table = raster_utils.raster_inputs_summary(
        args_dict, model_spec).to_html(na_rep="")
    output_raster_stats_table = raster_utils.raster_workspace_summary(
        file_registry).to_html(na_rep="")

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
