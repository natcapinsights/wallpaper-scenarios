# invest-wallpaper-scenarios

An [InVEST](https://naturalcapitalproject.stanford.edu/software/invest) plugin that builds scenario rasters by tiling ("wallpapering") one region of a raster into parcels.

Each **scenario** is a polygon marking a region of a raster, such as a patch of restored forest or a farm with a given crop rotation. Each **parcel** is a polygon that names a scenario. The model fills every parcel with its scenario's region, repeated like wallpaper. It does this for each raster you list, for example several land cover maps or a land cover map and the rasters derived from it.

## Installation

In the InVEST Workbench, choose **Manage plugins**, then add this plugin from its git URL:

```
https://github.com/natcap/wallpaper-scenarios.git
```

Or install it into a Python environment that has `natcap.invest` 3.21 or later:

```
pip install git+https://github.com/natcap/wallpaper-scenarios.git
```

Then run it from the command line:

```
invest run wallpaper_scenarios --datastack datastack.json --workspace my_workspace
```

## Inputs

| Input | Description |
| --- | --- |
| Workspace | Folder where outputs are written. |
| File suffix (optional) | Text appended to all output file names. |
| Rasters table | A CSV with columns `name` and `raster_path`, one row per raster to wallpaper. `name` is used in the output file name and may contain only letters, numbers, `_` and `-`. Relative paths in `raster_path` are relative to the table. Only band 1 of each raster is used. |
| Scenarios | A polygon vector with a `scenario` text field holding a unique name per polygon. The bounding box of each polygon is the region cut from every raster to make that scenario's tile. |
| Parcels | A polygon vector with a `scenario` field naming the scenario to fill each parcel with. Parcels naming a scenario that is not in the scenarios vector are skipped, with a warning. |

Example rasters table:

```
name,raster_path
lulc_2020,rasters/lulc_2020.tif
carbon,rasters/carbon_stock.tif
```

The scenarios and parcels may be in coordinate systems other than the rasters'; they are reprojected as needed. Field names are matched case-insensitively.

## How tiles are placed

The tile pattern is anchored at each raster's upper-left corner, not at each parcel. A raster pixel at (row, col) inside a parcel takes the tile pixel at (row mod tile height, col mod tile width). Parcels next to each other therefore continue one seamless pattern. If parcels overlap, the one later in the parcels vector wins.

## Outputs

| Output | Description |
| --- | --- |
| `[name]_wallpaper.tif` | One per row of the rasters table: the raster with each parcel filled from its scenario's tile. Keeps the input's data type, nodata value and color table. |
| `intermediate_outputs/parcels_scenario_id.gpkg` | The parcels that matched a scenario, with that scenario's integer id (its position in the scenarios vector, from 1). |
| `intermediate_outputs/parcel_mask_[name].tif` | The scenario id of the parcel at each pixel (0 outside parcels). Rasters on the same grid share one mask, named after the first of them. |
| `wallpaper_scenarios_report.html` | When run from the Workbench, a report comparing each input raster with its wallpapered output. |

## Development

```
pip install -e ".[test]"
pytest tests
```
