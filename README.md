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
  --dest ./outputs --stock-prep [--reaction-name <prefix>]
```

If you want a starting point for the `--all-stocks` input, the repository ships with `defaults/all_possible_stocks.csv`. This
defaults file now includes a high-concentration benzamide stock in MeCN (`benzamide_high_conc` at 0.75 M) intended for workflows
that need very nucleophile-rich conditions (e.g., `equiv_nucleophile > 5`).

Outputs land in `./outputs` by default:
- `all_stock_solutions_locations.csv`
- `labware information.csv`
- `transfers.csv`
- `<reaction-name_>Reaction_Setup_OTProtocol.py` (if protocol generation enabled)
- `stock_prep/stock_prep_masses.csv` (if `--stock-prep`)

### Run individual tools (CLI)

* Bridge only:
  ```bash
  python -m opentrons_protocol_generator.pipeline bridge --bayes-csv ... --all-stocks ... --well-map ... --stock-catalog ... --dest ./outputs
  ```
* Protocol generator only:
  ```bash
  python OpentronsProtocolGenerator_V1.1.py --stocks ./outputs/all_stock_solutions_locations.csv --labware ./outputs/labware\ information.csv --transfers ./outputs/transfers.csv --dest ./outputs/Reaction_Setup_OTProtocol.py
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
python launch_gui.py
# or
python -m opentrons_protocol_generator.gui_launcher
```

### Legacy GUIs
Each legacy script now also supports CLI flags; if you run them without arguments they fall back to the original Tk dialogs.

### LCMS sample prep (phase-specific outputs)
Generate dilution-solvent (phase 1) and reaction-aliquot (phase 2) transfer files for LCMS sample prep:

```bash
python Bayes_to_LCMS_sample_prep.py --bayes-csv <bayes_optimizer.csv> --well-map <well_plate_mapping.csv> --out-dir ./outputs --mode <phase1|phase2|both>
```

To automatically build Opentrons protocol files for each stock/transfer pair, include labware metadata and set the flag:

```bash
python Bayes_to_LCMS_sample_prep.py --bayes-csv <bayes_optimizer.csv> --well-map <well_plate_mapping.csv> --labware-info <labware_information.csv> --generate-protocol --out-dir ./outputs [--reaction-name <prefix>]
```

Protocol generation will emit `<reaction-name_>DilutionVialsPrep_OTProtocol.py`, `<reaction-name_>ReactionDilutionPrep_OTProtocol.py`, and/or `opentrons_protocol_combined.py` alongside the CSV files, depending on the `--mode` selected.

Outputs by mode:

* `phase1`: `transfers_lcms_phase1.csv` and `LCMS_Prep_stock_solutions_phase1.csv` (solvent vials in slot 8 feeding receiving labware in slots 2, 4, and 5).
* `phase2`: `transfers_lcms_phase2.csv` and `LCMS_Prep_stock_solutions_phase2.csv` (reaction wells in slot 1 feeding receiving labware in slots 2, 4, and 5).
* `both`: also emits combined `transfers_lcms_sample_prep.csv` and `LCMS_Prep_stock_solutions.csv` for backward compatibility with `OpentronsProtocolGenerator_V1.1.py`.

Phase-specific transfer + stock files can be loaded independently into `OpentronsProtocolGenerator_V1.1.py` so each phase can run on its own deck layout.
