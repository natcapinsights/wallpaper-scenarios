# invest-wallpaper-scenarios

An [InVEST](https://naturalcapitalproject.stanford.edu/software/invest) plugin that builds scenario rasters by tiling ("wallpapering") one region of a raster into user-defined parcels.

Each **scenario** is a polygon marking a region of a raster to use as a wallpapering tile, such as a residential neighborhood or a park consisting of a mix of grassland, forest, and developed areas. Each **parcel** is a polygon outlining the area of a raster to replace with a particular scenario. The model fills every parcel with its scenario's tile, repeated like wallpaper, for any number of input rasters (for example, several land cover maps or a land cover map and accompanying soil, DEM, precipitation, erosivity, etc.).

## How it works

![Three maps of the same landscape. 1: two scenario boxes, one around a field with tree rows labeled agroforestry and one around a tree-ringed pond labeled wetland. 2: three parcel polygons, two labeled agroforestry and one wetland. 3: the output, with the two agroforestry parcels filled with repeating tree rows and the wetland parcel filled with a grid of tree-ringed ponds.](docs/figures/how_it_works.png)

The model takes two polygon vectors; both use a `scenario` field in different roles:

1. **Scenarios (where to copy from):** Each polygon outlines a source tile from which to create a wallpaper: here, a field with tree rows (`agroforestry`) and a pond ringed by trees (`wetland`). The pixels inside its rectangular bounding box become that scenario's *tile*. There is one polygon per scenario, named according to the `scenario` field.
2. **Parcels (where to paste to):** Each polygon delineates an area to convert, and its `scenario` value identifies which scenario to convert it to. Parcels can be any shape and many parcels can use the same scenario.
3. **Output:** Each parcel is filled with its scenario's tile, repeated. Everything outside the parcels, including the scenario regions themselves, is unchanged.

By default the model wallpapers one raster. To wallpaper several at once, such as a land cover map and a carbon map that should stay consistent with each other, list them in a rasters table instead. The same scenario and parcel polygons are applied to every raster.

### Applying every scenario to all parcels

To compare different scenarios across the same parcels, check **Apply every scenario to all parcels**. The parcels' `scenario` field is then ignored (it doesn't need to exist), and the model makes one raster per scenario, with *every* parcel filled from that scenario's tile. With the example above, you'd get one raster with all three parcels converted to agroforestry and another with all three converted to wetland:

![Three maps of the same landscape. 1: the agroforestry and wetland scenario boxes and the three parcel outlines, with a note that the parcels' scenario field is ignored. 2: lulc_scenarios/agroforestry.tif, with all three parcels filled with repeating tree rows. 3: lulc_scenarios/wetland.tif, with all three parcels filled with a grid of tree-ringed ponds.](docs/figures/apply_all_scenarios.png)

```text
workspace/
  lulc_scenarios/
    agroforestry.tif
    wetland.tif
```

Each input raster gets its own folder, so with a rasters table you get `lulc_2020_scenarios/`, `carbon_scenarios/` and so on, each with the same set of scenario rasters. Because scenario names become file names in this mode, they can't contain `< > : " / \ | ? *`, start or end with a space, end with a period, or differ from another name only in case.

## Installation

In the InVEST Workbench, choose **Manage plugins**, then add this plugin from its git URL:

```text
https://github.com/natcapinsights/wallpaper-scenarios.git
```

Or install it into a Python environment that has `natcap.invest` 3.21 or later:

```shell
pip install git+https://github.com/natcapinsights/wallpaper-scenarios.git
```

Then run it from the command line:

```shell
invest run wallpaper_scenarios --datastack datastack.json --workspace my_workspace
```

## Inputs

| Input | Description |
| --- | --- |
| Workspace | Folder where outputs are written. |
| File suffix (optional) | Text appended to all output file names. |
| Raster | The raster to wallpaper, e.g. a land cover map. Only band 1 is used. The output is named after this file. |
| Use a rasters table (optional) | Check this to wallpaper several rasters, listed in a rasters table, instead of a single raster. |
| Rasters table (only if using a rasters table) | A CSV with columns `name` and `raster_path`, one row per raster to wallpaper. `name` is used in the output file name and may contain only letters, numbers, `_` and `-`. Relative paths in `raster_path` are relative to the table. Only band 1 of each raster is used. |
| Scenarios | A polygon vector with a `scenario` text field holding a unique name per polygon. The bounding box of each polygon is the region cut from every raster to make that scenario's tile. |
| Parcels | A polygon vector with a `scenario` field naming the scenario to fill each parcel with. Parcels naming a scenario that is not in the scenarios vector are skipped, with a warning. |
| Apply every scenario to all parcels (optional) | Check this to ignore the parcels' `scenario` field and instead make one raster per scenario, with every parcel filled from that scenario. See [Applying every scenario to all parcels](#applying-every-scenario-to-all-parcels). |

Example rasters table:

```csv
name,raster_path
lulc_2020,rasters/lulc_2020.tif
carbon,rasters/carbon_stock.tif
```

The scenarios and parcels may be in coordinate systems other than the rasters'; they are reprojected as needed. Field names are matched case-insensitively.

## How tiles are placed

![A pixel grid. A 3-by-4 scenario box holds tile pixels A to L. Dashed lines divide the whole raster into 3-by-4 cells starting at its upper-left corner. Two adjacent parcels are filled with the letters A to L in the position each pixel holds within its dashed cell, so the pattern runs across both parcels without a seam.](docs/figures/tile_placement.png)

Picture the whole raster covered in copies of the tile, laid edge to edge starting at its upper-left corner (the dashed cells above). Each parcel pixel takes the tile pixel from the copy it falls in: the pixel at (row, col) takes tile pixel (row mod tile height, col mod tile width).

So:

- The pattern is anchored to the raster, not to each parcel or to the scenario box. A parcel's edge can cut through a tile, as the partial ponds at the edges of the wetland parcel above show.
- Parcels next to each other continue one seamless pattern (parcels 1 and 2 above).
- If parcels overlap, the one later in the parcels vector wins.

For a seamless repeat, draw the scenario box so that the pattern inside it tiles cleanly. In the example, the agroforestry box is a whole number of tree-row spacings wide.

## Outputs

| Output | Description |
| --- | --- |
| `[name]_wallpaper.tif` | Unless applying every scenario to all parcels. One per raster, where `[name]` is the raster's file name without extension (single raster) or its `name` in the rasters table: the raster with each parcel filled from its scenario's tile. Keeps the input's data type, nodata value and color table. |
| `[name]_scenarios/[scenario].tif` | Only when applying every scenario to all parcels. One folder per raster (`[name]` as above), holding one raster per scenario with every parcel filled from that scenario's tile. |
| `intermediate_outputs/parcels_scenario_id.gpkg` | Unless applying every scenario to all parcels. The parcels that matched a scenario, with that scenario's integer id (its position in the scenarios vector, from 1). |
| `intermediate_outputs/parcel_mask_[name].tif` | The scenario id of the parcel at each pixel (0 outside parcels), or 1 for every parcel when applying every scenario to all parcels. Rasters on the same grid share one mask, named after the first of them. |
| `wallpaper_scenarios_report.html` | When run from the Workbench, a report with, for each raster: maps of the scenario tile boxes and the parcels over the input raster, an enlarged view of each scenario's tile, and the input next to its wallpapered output (or outputs, one per scenario). Integer rasters are drawn in their color table's colors, with category names in the legend if the raster has them. |

## Development

```shell
pip install -e ".[test]"
pytest tests
```

The figures in this README are made by running the plugin on a synthetic landscape:

```shell
python docs/make_figures.py
```
