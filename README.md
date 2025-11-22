# Opentrons Protocol Generator Pipeline

This repository now includes a single orchestrator (CLI + GUI) so new users can run each stage on its own or end-to-end without repeatedly picking input files.

## Quickstart

### Full pipeline (CLI)
Run bridge → protocol generation (and optional stock prep) in one command:

```bash
python -m opentrons_protocol_generator.pipeline full \
  --bayes-csv <Bayesian optimizer CSV> \
  --all-stocks <all_possible_stocks.csv> \
  --well-map <well_plate_mapping.csv> \
  --stock-catalog <stock_labware_catalog.csv> \
  --dest ./outputs --stock-prep
```

Outputs land in `./outputs` by default:
- `all_stock_solutions_locations.csv`
- `labware information.csv`
- `transfers.csv`
- `opentrons_protocol.py` (if protocol generation enabled)
- `stock_prep/stock_prep_masses.csv` (if `--stock-prep`)

### Run individual tools (CLI)

* Bridge only:
  ```bash
  python -m opentrons_protocol_generator.pipeline bridge --bayes-csv ... --all-stocks ... --well-map ... --stock-catalog ... --dest ./outputs
  ```
* Protocol generator only:
  ```bash
  python OpentronsProtocolGenerator_V1.1.py --stocks ./outputs/all_stock_solutions_locations.csv --labware ./outputs/labware\ information.csv --transfers ./outputs/transfers.csv --dest ./outputs/opentrons_protocol.py
  ```
* Stock prep masses only:
  ```bash
  python stock_prep_calculator.py --stocks ./outputs/all_stock_solutions_locations.csv --labware ./outputs/labware\ information.csv --dest ./outputs/stock_prep
  ```
* Visualizer (pre-load files):
  ```bash
  python Visualizer.py --stocks ./outputs/all_stock_solutions_locations.csv --labware ./outputs/labware\ information.csv --transfers ./outputs/transfers.csv --labware-json CustomLabwareLibrary/*.json
  ```

### GUI orchestrator
Run a single GUI that collects inputs once and kicks off the full pipeline or individual stages:

```bash
python -m opentrons_protocol_generator.gui_launcher
```

### Legacy GUIs
Each legacy script now also supports CLI flags; if you run them without arguments they fall back to the original Tk dialogs.
