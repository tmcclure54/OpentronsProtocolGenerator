import argparse
from pathlib import Path
from tkinter import filedialog
import pandas as pd
import sys

from opentrons_protocol_generator import pipeline


"""
Assuming a starting concentration of [substrate] = 0.05 M,
this protocol dilutes to a final concentration of [substrate] = 9.83E^-6 M (9.83 uM).

The dilution factors are:
55 uL Reaction -> 1000 mL (dilution 1)
55 uL dilution 1 -> 1000 mL (dilution 2)
65 uL dilution 2 -> 1000 mL (LCMS Sample)

The script takes inputs of:
1) Bayes optimizer CSV (rows with a well_number are analyzed).
2) labware information.csv (a single default file with the following mapping:
    labware_title,type,location
    20mlscintvials_12_wellplate_20000ul,labware,8
    opentrons_96_filtertiprack_200ul,labware,10
    ecmcustom_40_wellplate_881.3ul,labware,1
    avantorhplcvial_40_wellplate_1500ul,labware,5
    avantorhplcvial_40_wellplate_1500ul,labware,4
    opentrons_flex_96_filtertiprack_1000ul,labware,11
    avantorhplcvial_40_wellplate_1500ul,labware,2

3) well_plate_mapping.csv (default mapping for HTE Echem well plate, where well 1 = A1, Well 2 = B1, ... Well 40 = E8)

The outputs are:
* Phase 1 (dilution solvent only, loads labware slots 2, 4, 5 as receivers and 8 for solvent stocks):
    - LCMS_Prep_stock_solutions_phase1.csv (solvent vials only)
    - transfers_lcms_phase1.csv (dilution solvent operations only)
* Phase 2 (reaction aliquots, loads labware slots 1, 2, 4, 5):
    - LCMS_Prep_stock_solutions_phase2.csv (reaction wells only)
    - transfers_lcms_phase2.csv (reaction transfers only)
* Both phases (legacy combined outputs for compatibility with OpentronsProtocolGenerator_V1.1.py):
    - LCMS_Prep_stock_solutions.csv (solvent + reaction wells)
    - transfers_lcms_sample_prep.csv (solvent + reaction operations)

NOTE: Opentrons_Protocol_Generator also needs labware information.csv as an input.

"""


def _require_column(df: pd.DataFrame, *, candidates, context: str) -> str:
    """Return the first matching column name (case-insensitive) or raise."""
    for col in df.columns:
        if col.strip().lower() in candidates:
            return col
    raise ValueError(
        f"{context} is missing a required column; expected one of: {sorted(candidates)}"
    )


def find_all_active_wells(bayes_df: pd.DataFrame) -> list[int]:
    """Return all well_numbers present in the Bayes optimizer CSV."""
    well_col = _require_column(
        bayes_df,
        candidates={"well_number", "well number"},
        context="Bayes optimizer CSV",
    )

    active_wells = bayes_df[bayes_df[well_col].notna()][well_col]
    if active_wells.empty:
        raise ValueError("No active wells found in the Bayes optimizer CSV (well_number is empty).")

    return active_wells.astype(int).tolist()


def get_active_well_locations(bayes_df: pd.DataFrame, well_mapping: pd.DataFrame):
    """Return (well_numbers, well_locations) for wells present in the Bayes optimizer CSV."""
    active_well_numbers_list = find_all_active_wells(bayes_df)

    well_num_col = _require_column(
        well_mapping,
        candidates={"well_number", "well number"},
        context="well_plate_mapping.csv",
    )
    well_loc_col = _require_column(
        well_mapping,
        candidates={"well_location", "well location"},
        context="well_plate_mapping.csv",
    )

    active_locations_df = well_mapping[well_mapping[well_num_col].isin(active_well_numbers_list)].copy()
    if active_locations_df.empty:
        raise ValueError("No active wells could be mapped using well_plate_mapping.csv.")

    active_well_locations_list = active_locations_df[well_loc_col].astype(str).str.strip().tolist()

    return active_well_numbers_list, active_well_locations_list

def create_blank_transfers_df():
    blank_transfers_df = pd.DataFrame(columns=[
        'receiving labware location',
        'receiving well location',
        'receiving_well_plate_number',
        'stock labware location 1',
        'stock well location 1',
        'stock_well_contents',
        'volume 1',
        'priority',
        'mix'
    ])
    return blank_transfers_df




def calculate_solvent_needs(active_well_numbers_list,
                            capacity_ul=13500,
                            dead_volume_ul=1250,
                            mecn_slot=8,
                            water_slot=8):
    number_of_active_wells = len(active_well_numbers_list)

    # Must match the dilution patterns you use in populate_dilution_solvent
    mecn_pattern = [945, 945, 440]   # per well
    water_pattern = [500]           # per well

    mecn_op_volumes = mecn_pattern * number_of_active_wells
    water_op_volumes = water_pattern * number_of_active_wells

    # All possible positions for MeCN + H2O vials (shared pool)
    positions = [f"{row}{col}" for row in ["A", "B", "C"] for col in range(1, 5)]
    pos_idx = 0

    # Allocate MeCN vials first
    mecn_vials, mecn_assignments, pos_idx = allocate_vials_for_operations(
        mecn_op_volumes,
        positions,
        pos_idx,
        slot=mecn_slot,
        capacity_ul=capacity_ul,
        dead_volume_ul=dead_volume_ul
    )

    # Then allocate H2O vials using the remaining positions
    water_vials, water_assignments, pos_idx = allocate_vials_for_operations(
        water_op_volumes,
        positions,
        pos_idx,
        slot=water_slot,
        capacity_ul=capacity_ul,
        dead_volume_ul=dead_volume_ul
    )

    solvent_stock_dict = {
        'MeCN': mecn_vials,
        'Water': water_vials
    }

    solvent_op_assignments = {
        'MeCN': mecn_assignments,
        'Water': water_assignments
    }

    return solvent_stock_dict, solvent_op_assignments


def allocate_vials_for_operations(operation_volumes, positions, start_idx,
                                  slot, capacity_ul=13500, dead_volume_ul=650):
    """
    Pack a sequence of operation volumes into vials at specific well positions,
    in order, without splitting any single operation.

    Args:
        operation_volumes: list of volumes (µL), in the exact order ops will run
        positions: list of well names, e.g. ["A1","A2",...,"C4"]
        start_idx: index into `positions` to start assigning from
        slot: labware slot for these vials (e.g. 8)
        capacity_ul: total vial capacity
        dead_volume_ul: dead volume per vial

    Returns:
        vials: list of dicts: {'slot', 'well', 'total_prep'}
        assignments: list of dicts, one per operation:
                     {'slot', 'well'} for that op
        next_idx: next free index in `positions`
    """
    vials = []
    assignments = []
    pos_idx = start_idx
    current_total = 0.0  # total volume currently in the open vial (incl. dead)
    current_vial_idx = -1

    for vol in operation_volumes:
        if vol + dead_volume_ul > capacity_ul:
            raise ValueError(
                f"Single operation volume {vol} µL too large for one vial "
                f"(capacity {capacity_ul} µL, dead {dead_volume_ul} µL)."
            )

        # Need first vial or current vial is full
        if current_vial_idx == -1 or current_total + vol > capacity_ul:
            if pos_idx >= len(positions):
                raise RuntimeError("Ran out of physical positions for solvent vials.")
            well_name = positions[pos_idx]
            pos_idx += 1

            vials.append({
                'slot': slot,
                'well': well_name,
                'total_prep': dead_volume_ul  # start with dead volume
            })
            current_vial_idx += 1
            current_total = dead_volume_ul

        # Add this operation's volume to the current vial
        current_total += vol
        vials[current_vial_idx]['total_prep'] += vol

        # Record which vial this operation uses
        assignments.append({
            'slot': slot,
            'well': vials[current_vial_idx]['well']
        })

    return vials, assignments, pos_idx

def populate_dilution_solvent(transfers_df,
                              active_well_numbers_list,
                              active_well_locations_list,
                              solvent_op_assignments):
    """
    For each active receiving well, append MeCN + Water dilution operations
    to transfers_df, using precomputed vial assignments (no splitting across vials).
    """
    # Must match the patterns used in calculate_solvent_needs
    MeCN_receiving_labware_ops = [(4, 945), (5, 945), (2, 435)]
    Water_receiving_labware_ops = [(2, 500)]

    mecn_assignments = solvent_op_assignments['MeCN']
    water_assignments = solvent_op_assignments['Water']

    mecn_op_idx = 0
    water_op_idx = 0

    rows = []

    for well_num, well_loc in zip(active_well_numbers_list, active_well_locations_list):
        # === MeCN additions for this well ===
        for recv_slot, vol in MeCN_receiving_labware_ops:
            assign = mecn_assignments[mecn_op_idx]
            mecn_op_idx += 1

            rows.append({
                'receiving labware location': recv_slot,
                'receiving well location': well_loc,
                'receiving_well_plate_number': well_num,
                'stock labware location 1': assign['slot'],
                'stock well location 1': assign['well'],
                'stock_well_contents': 'MeCN',
                'volume 1': vol,
                'priority': 2
            })

        # === Water additions for this well ===
        for recv_slot, vol in Water_receiving_labware_ops:
            assign = water_assignments[water_op_idx]
            water_op_idx += 1

            rows.append({
                'receiving labware location': recv_slot,
                'receiving well location': well_loc,
                'receiving_well_plate_number': well_num,
                'stock labware location 1': assign['slot'],
                'stock well location 1': assign['well'],
                'stock_well_contents': 'Water',
                'volume 1': vol,
                'priority': 1,
            })

    new_df = pd.DataFrame(rows, columns=transfers_df.columns)
    transfers_df = pd.concat([transfers_df, new_df], ignore_index=True)

    return transfers_df




def populate_reaction_aliquot(transfers_df,
                              active_well_numbers_list,
                              active_well_locations_list):
    """
    For each active well, append reaction-aliquot transfers/mixes:

      1) 1 -> 4, 20 µL
      2) 4 -> 5, 20 µL
      3) 5 -> 2, 50 µL

    Priorities are incremented globally across all wells.
    mix = 'yes' for all of these operations.
    """

    # Define the per-well pattern: (recv_slot, stock_slot, volume)
    aliquot_ops = [
        (4, 1, 55),   # labware 1 -> 4
        (5, 4, 55),   # labware 4 -> 5
        (2, 5, 65),   # labware 5 -> 2
    ]

    # Determine starting priority
    if 'priority' in transfers_df.columns and transfers_df['priority'].notna().any():
        current_priority = int(transfers_df['priority'].max())
    else:
        current_priority = 1

    rows = []

    for well_num, well_loc in zip(active_well_numbers_list, active_well_locations_list):
        for recv_slot, stock_slot, vol in aliquot_ops:
            current_priority += 1

            rows.append({
                'receiving labware location': recv_slot,
                'receiving well location': well_loc,
                'receiving_well_plate_number': well_num,
                'stock labware location 1': stock_slot,
                'stock well location 1': well_loc,   # same well location across plates
                'stock_well_contents': 'reaction_aliquot',  # or a more specific label if you prefer
                'volume 1': vol,
                'priority': current_priority,
                'mix': 'yes'
            })

    new_df = pd.DataFrame(rows, columns=transfers_df.columns)
    transfers_df = pd.concat([transfers_df, new_df], ignore_index=True)

    return transfers_df


def build_solvent_stock_df(solvent_stock_dict):
    rows = []

    # MeCN vials
    for vial in solvent_stock_dict['MeCN']:
        rows.append({
            'stock name': 'MeCN',
            'volume(ul)': round(vial['total_prep'], 2),
            'labware location': vial['slot'],
            'well location': vial['well']
        })

    # H2O vials
    for vial in solvent_stock_dict['Water']:
        rows.append({
            'stock name': 'H2O',
            'volume(ul)': round(vial['total_prep'], 2),
            'labware location': vial['slot'],
            'well location': vial['well']
        })

    return pd.DataFrame(
        rows,
        columns=['stock name', 'volume(ul)', 'labware location', 'well location']
    )


def build_reaction_stock_df(active_well_numbers_list,
                            active_well_locations_list,
                            reaction_labware_slot=1,
                            reaction_well_volume_ul=500):
    rows = []

    for well_num, well_loc in zip(active_well_numbers_list, active_well_locations_list):
        rows.append({
            'stock name': f"well_{well_num}",
            'volume(ul)': reaction_well_volume_ul,
            'labware location': reaction_labware_slot,
            'well location': well_loc
        })

    return pd.DataFrame(
        rows,
        columns=['stock name', 'volume(ul)', 'labware location', 'well location']
    )


def build_stock_solutions_df(solvent_stock_dict,
                              active_well_numbers_list,
                              active_well_locations_list,
                              reaction_labware_slot=1,
                              reaction_well_volume_ul=500):
    """
    Build a 'stock solutions' style DataFrame with columns:
    ['stock name', 'volume(ul)', 'labware location', 'well location'].

    Includes:
      - One row per MeCN vial
      - One row per H2O vial
      - One row per active reaction well (well_n)
    """

    stock_df = pd.concat(
        [
            build_solvent_stock_df(solvent_stock_dict),
            build_reaction_stock_df(
                active_well_numbers_list,
                active_well_locations_list,
                reaction_labware_slot=reaction_labware_slot,
                reaction_well_volume_ul=reaction_well_volume_ul,
            ),
        ],
        ignore_index=True,
    )
    return stock_df


def build_phase1_transfers(bayes_df, well_mapping):
    """Build dilution-solvent-only transfers and solvent stock data."""
    active_well_numbers_list, active_well_locations_list = get_active_well_locations(bayes_df, well_mapping)
    solvent_stock_dict, solvent_op_assignments = calculate_solvent_needs(active_well_numbers_list)

    transfers_df = create_blank_transfers_df()
    transfers_df = populate_dilution_solvent(
        transfers_df,
        active_well_numbers_list,
        active_well_locations_list,
        solvent_op_assignments,
    )

    solvent_stock_df = build_solvent_stock_df(solvent_stock_dict)

    return transfers_df, solvent_stock_df, active_well_numbers_list, active_well_locations_list, solvent_stock_dict


def build_phase2_transfers(bayes_df,
                           well_mapping,
                           *,
                           active_well_numbers_list=None,
                           active_well_locations_list=None,
                           starting_transfers_df=None,
                           reaction_labware_slot=1,
                           reaction_well_volume_ul=500):
    """Build reaction-aliquot-only transfers and reaction stock data."""
    if active_well_numbers_list is None or active_well_locations_list is None:
        active_well_numbers_list, active_well_locations_list = get_active_well_locations(bayes_df, well_mapping)

    transfers_df = starting_transfers_df.copy() if starting_transfers_df is not None else create_blank_transfers_df()
    transfers_df = populate_reaction_aliquot(
        transfers_df,
        active_well_numbers_list,
        active_well_locations_list,
    )

    reaction_stock_df = build_reaction_stock_df(
        active_well_numbers_list,
        active_well_locations_list,
        reaction_labware_slot=reaction_labware_slot,
        reaction_well_volume_ul=reaction_well_volume_ul,
    )

    return transfers_df, reaction_stock_df, active_well_numbers_list, active_well_locations_list



def main_loop(bayes_df, well_mapping):
    phase1_transfers, _, active_well_numbers_list, active_well_locations_list, solvent_stock_dict = build_phase1_transfers(bayes_df, well_mapping)
    combined_transfers, _, _, _ = build_phase2_transfers(
        bayes_df,
        well_mapping,
        active_well_numbers_list=active_well_numbers_list,
        active_well_locations_list=active_well_locations_list,
        starting_transfers_df=phase1_transfers,
        reaction_labware_slot=1,
        reaction_well_volume_ul=500,
    )

    stock_df = build_stock_solutions_df(
        solvent_stock_dict,
        active_well_numbers_list,
        active_well_locations_list,
        reaction_labware_slot=1,  # adjust if your reaction plate is elsewhere
        reaction_well_volume_ul=500  # or whatever you prefer
    )

    return combined_transfers, stock_df





def _generate_protocols_for_outputs(
    outputs: dict[str, Path], labware_info: Path, reaction_name: str | None
) -> dict[str, Path]:
    """Generate Opentrons protocol files for any stock/transfer pairs in outputs."""

    protocol_outputs: dict[str, Path] = {}

    proto_targets = [
        ("phase1", "phase1_stock", "phase1_transfers", "DilutionVialsPrep"),
        ("phase2", "phase2_stock", "phase2_transfers", "ReactionDilutionPrep"),
        ("combined", "combined_stock", "combined_transfers", "opentrons_protocol_combined.py"),
    ]

    for prefix, stock_key, transfer_key, filename in proto_targets:
        if stock_key in outputs and transfer_key in outputs:
            if filename.endswith(".py"):
                dest = outputs[transfer_key].with_name(filename)
            else:
                dest = outputs[transfer_key].with_name(
                    pipeline.format_protocol_filename(filename, reaction_name)
                )
            pipeline.run_protocol_stage(outputs[stock_key], labware_info, outputs[transfer_key], dest)
            protocol_outputs[f"{prefix}_protocol"] = dest

    return protocol_outputs


def write_phase_outputs(
    bayes_df,
    well_mapping,
    out_dir: Path,
    *,
    mode: str = "both",
    generate_protocol: bool = False,
    labware_info: Path | None = None,
    reaction_name: str | None = None,
):
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {}

    phase1_data = None
    phase2_data = None

    if mode in {"phase1", "both"}:
        phase1_transfers, phase1_stock_df, active_nums, active_locs, solvent_stock_dict = build_phase1_transfers(
            bayes_df,
            well_mapping,
        )
        phase1_transfer_path = out_dir / "transfers_lcms_phase1.csv"
        phase1_stock_path = out_dir / "LCMS_Prep_stock_solutions_phase1.csv"
        phase1_transfers.to_csv(phase1_transfer_path, index=False)
        phase1_stock_df.to_csv(phase1_stock_path, index=False)
        outputs["phase1_transfers"] = phase1_transfer_path
        outputs["phase1_stock"] = phase1_stock_path
        phase1_data = (phase1_transfers, active_nums, active_locs, solvent_stock_dict)

    if mode in {"phase2", "both"}:
        active_nums = phase1_data[1] if phase1_data else None
        active_locs = phase1_data[2] if phase1_data else None
        phase2_transfers, phase2_stock_df, active_nums, active_locs = build_phase2_transfers(
            bayes_df,
            well_mapping,
            active_well_numbers_list=active_nums,
            active_well_locations_list=active_locs,
            reaction_labware_slot=1,
            reaction_well_volume_ul=500,
        )
        phase2_transfer_path = out_dir / "transfers_lcms_phase2.csv"
        phase2_stock_path = out_dir / "LCMS_Prep_stock_solutions_phase2.csv"
        phase2_transfers.to_csv(phase2_transfer_path, index=False)
        phase2_stock_df.to_csv(phase2_stock_path, index=False)
        outputs["phase2_transfers"] = phase2_transfer_path
        outputs["phase2_stock"] = phase2_stock_path
        phase2_data = (phase2_transfers, active_nums, active_locs)

    if mode == "both" and phase1_data and phase2_data:
        phase1_transfers, active_nums, active_locs, solvent_stock_dict = phase1_data
        combined_transfers = populate_reaction_aliquot(
            phase1_transfers.copy(),
            active_nums,
            active_locs,
        )
        combined_stock_df = build_stock_solutions_df(
            solvent_stock_dict,
            active_nums,
            active_locs,
            reaction_labware_slot=1,
            reaction_well_volume_ul=500,
        )
        combined_transfer_path = out_dir / "transfers_lcms_sample_prep.csv"
        combined_stock_path = out_dir / "LCMS_Prep_stock_solutions.csv"
        combined_transfers.to_csv(combined_transfer_path, index=False)
        combined_stock_df.to_csv(combined_stock_path, index=False)
        outputs["combined_transfers"] = combined_transfer_path
        outputs["combined_stock"] = combined_stock_path

    if generate_protocol:
        if labware_info is None:
            raise ValueError("labware_info is required when generate_protocol is True")

        if not labware_info.exists():
            raise FileNotFoundError(f"labware_info not found: {labware_info}")

        outputs.update(_generate_protocols_for_outputs(outputs, labware_info, reaction_name))

    return outputs


def _cli_parser():
    parser = argparse.ArgumentParser(
        description="Generate LCMS prep transfer files for dilution (phase1) and reaction aliquots (phase2).",
    )
    parser.add_argument("--bayes-csv", type=Path, required=True, help="Bayes optimizer CSV with well_number column")
    parser.add_argument("--well-map", type=Path, required=True, help="well_plate_mapping.csv")
    parser.add_argument("--labware-info", type=Path, help="labware_information.csv for protocol generation")
    parser.add_argument(
        "--generate-protocol",
        action="store_true",
        help="Also generate Opentrons protocols for each emitted stock/transfer pair",
    )
    parser.add_argument(
        "--mode",
        choices=["phase1", "phase2", "both"],
        default="both",
        help=(
            "Which outputs to generate: phase1 (dilution solvent only), "
            "phase2 (reaction aliquots only), or both (also emits legacy combined files)."
        ),
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="Destination folder for CSV outputs")
    parser.add_argument("--reaction-name", type=str, help="Optional prefix for generated protocol filenames")
    return parser


def main(argv=None):
    if argv is None and len(sys.argv) == 1:
        bayes_df_dir = filedialog.askopenfilename(title='Select the Bayes optimizer CSV', filetypes=[("CSV files", "*.csv")])
        bayes_df = pd.read_csv(bayes_df_dir)

        filedialog.askopenfilename(title='Select the labware_information.csv', filetypes=[("CSV files", "*.csv")])

        well_mapping_dir = filedialog.askopenfilename(title='select well_plate_mapping.csv', filetypes=[("CSV files", "*.csv")])
        well_mapping = pd.read_csv(well_mapping_dir)

        out_dir = Path(filedialog.askdirectory(title='select output directory'))

        outputs = write_phase_outputs(bayes_df, well_mapping, out_dir, mode="both")
    else:
        args = _cli_parser().parse_args(argv)
        bayes_df = pd.read_csv(args.bayes_csv)
        well_mapping = pd.read_csv(args.well_map)
        if args.generate_protocol and not args.labware_info:
            raise SystemExit("--labware-info is required when --generate-protocol is set")

        outputs = write_phase_outputs(
            bayes_df,
            well_mapping,
            args.out_dir,
            mode=args.mode,
            generate_protocol=args.generate_protocol,
            labware_info=args.labware_info,
            reaction_name=args.reaction_name,
        )

    for label, path in outputs.items():
        print(f"{label}: {path}")


if __name__ == "__main__":
    main()



