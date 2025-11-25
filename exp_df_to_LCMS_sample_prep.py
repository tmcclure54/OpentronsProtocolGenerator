from tkinter import filedialog
import pandas as pd
import math
import os


"""
Assuming a starting concentration of [substrate] = 0.05 M,
this protocol dilutes to a final concentration of [substrate] = 9.08E-6 M (9.08 uM).

The dilution factors are:
55 uL Reaction -> 1000 mL (dilution 1)
55 uL dilution 1 -> 1000 mL (dilution 2)
65 uL dilution 2 -> 1000 mL (LCMS Sample)

The script takes inputs of:
1) experiment_df.csv (where 'Run DC' = True for all wells to analyze).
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
1) LCMS_Prep_stock_solutions.csv (used for 'stock_solutions.csv' for Opentrons_protocol_Generator)
2) 'transfers_lcms_sample_prep.csv' (used for 'transfers.csv' for Opentrons_Protocol_Generator)

NOTE: Opentrons_Protocol_Generator also needs labware information.csv as an input.

"""



def find_all_active_wells(exp_df):

    # rows where RUN DC is True
    mask = exp_df['Run DC'] # mask = new dataframe consisting only of rows where 'RUN DC' is TRUE

    exp_df_run_dc = exp_df[mask]

    # corresponding well numbers (as a Python list of ints)
    active_well_numbers_list = exp_df_run_dc['Well Number'].astype(int).tolist()

    return active_well_numbers_list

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
    MeCN_receiving_labware_ops = [(4, 945), (5, 945), (2, 440)]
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

    # Reaction wells: only for active wells
    for well_num, well_loc in zip(active_well_numbers_list, active_well_locations_list):
        rows.append({
            'stock name': f"well_{well_num}",
            'volume(ul)': reaction_well_volume_ul,      # adjust if needed
            'labware location': reaction_labware_slot,  # usually 1
            'well location': well_loc
        })

    stock_df = pd.DataFrame(
        rows,
        columns=['stock name', 'volume(ul)', 'labware location', 'well location']
    )
    return stock_df


def main_loop(exp_df, well_mapping):
    active_well_numbers_list = find_all_active_wells(exp_df)

    active_locations_df = well_mapping[well_mapping['well_number'].isin(active_well_numbers_list)].copy()
    active_well_locations_list = active_locations_df['well_location'].astype(str).str.strip().tolist()

    solvent_stock_dict, solvent_op_assignments = calculate_solvent_needs(active_well_numbers_list)

    transfers_df = create_blank_transfers_df()

    # 1) dilution solvent operations
    transfers_df = populate_dilution_solvent(
        transfers_df,
        active_well_numbers_list,
        active_well_locations_list,
        solvent_op_assignments
    )

    # 2) reaction aliquot operations
    transfers_df = populate_reaction_aliquot(
        transfers_df,
        active_well_numbers_list,
        active_well_locations_list
    )

    stock_df = build_stock_solutions_df(
        solvent_stock_dict,
        active_well_numbers_list,
        active_well_locations_list,
        reaction_labware_slot=1,  # adjust if your reaction plate is elsewhere
        reaction_well_volume_ul=500  # or whatever you prefer
    )

    return transfers_df, stock_df





if __name__ == "__main__":
    exp_df_dir = filedialog.askopenfilename(title = 'Select the DC experiment_df.csv',filetypes=[("CSV files", "*.csv")])
    exp_df = pd.read_csv(exp_df_dir)


    labware_info_dir = filedialog.askopenfilename(title = 'Select the labware_information.csv',filetypes=[("CSV files", "*.csv")])
    labware_info = pd.read_csv(labware_info_dir)

    well_mapping_dir = filedialog.askopenfilename(title = 'select well_plate_mapping.csv', filetypes=[("CSV files", "*.csv")])
    well_mapping = pd.read_csv(well_mapping_dir)

    out_dir = filedialog.askdirectory(title = 'select output directory')



    transfers_df, stock_df = main_loop(exp_df, well_mapping)

    out_path_stocks = os.path.join(out_dir, "LCMS_Prep_stock_solutions.csv")
    stock_df.to_csv(out_path_stocks, index=False)
    print(f"Saved stock solutions to: {out_path_stocks}")

    out_path_transfers = os.path.join(out_dir, "transfers_lcms_sample_prep.csv")
    transfers_df.to_csv(out_path_transfers, index=False)
    print(f"Saved stock solutions to: {out_path_transfers}")



