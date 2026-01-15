import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import pandas as pd
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

# ==========================
# Parameters (defaults)
# ==========================

DEFAULT_TOTAL_VOLUME_UL = 600.0   # total reaction volume per well
DEFAULT_SUBSTRATE_M = 0.05        # target substrate concentration in reaction (M)
DEFAULT_SALT_M = 0.10             # target salt concentration in reaction (M)
DEFAULT_MAX_FILL_FRACTION = 0.9   # do not fill vials above this fraction
DEFAULT_RECEIVING_SLOT = 5        # deck slot for receiving plate

# Pipette capacities (must match your protocol generator)
MAX_P300_HOLD_UL = 200.0
MAX_P1000_HOLD_UL = 900.0

# Tiprack preferences
TIPRACK_200_TITLE = "opentrons_96_filtertiprack_200ul"
TIPRACK_1000_TITLE = "opentrons_flex_96_filtertiprack_1000ul"
TIPRACK_200_PREFERRED_SLOT = 10
TIPRACK_1000_PREFERRED_SLOT = 11

# Letters for generic grid fallback
ROW_LETTERS = [chr(ord('A') + i) for i in range(8)]

# Folder containing custom labware JSON, relative to this script
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LABWARE_JSON_DIR = os.path.join(SCRIPT_DIR, "CustomLabwareLibrary")


@dataclass
class VialSpec:
    labware_title: str
    stock_key: Tuple[str, str, Optional[float]]
    stock_name: str
    plate_index: int  # 0-based within that labware type
    well: str
    prepared_volume_ul: float
    aspiratable_ul: float


# ----------------- Utility functions shared with estimator ----------------- #

_PRIORITY_SYNONYMS = [
    'priority', 'priority rank', 'priority_rank', 'priorities',
    'run first', 'run_first', 'runfirst'
]

def _coerce_priority_series(df: pd.DataFrame) -> pd.Series:
    """
    Build a numeric priority score (lower = earlier). Missing/unknown -> large number (no priority).
    Supports:
      - numeric values directly
      - strings: 'high' < 'med/medium' < 'low'
      - boolean-ish flags in 'run first' columns (true -> 0, false/NA -> large)
    """
    name_map = {c.lower(): c for c in df.columns}
    colname = None
    for k in _PRIORITY_SYNONYMS:
        if k in name_map:
            colname = name_map[k]
            break

    # No priority column → everything gets inf
    if colname is None:
        return pd.Series([float('inf')] * len(df), index=df.index, dtype='float64')

    s = df[colname]

    # Special case: run_first boolean flag
    if colname.lower() in ['run first', 'run_first', 'runfirst']:
        def truthy(v):
            if pd.isna(v): return False
            if isinstance(v, (int, float)): return v != 0
            v = str(v).strip().lower()
            return v in ('1', 'true', 't', 'yes', 'y', 'on')
        return s.map(lambda v: 0.0 if truthy(v) else float('inf'))

    # Numeric/string priority
    def to_score(v):
        if pd.isna(v): return float('inf')
        try:
            return float(v)
        except Exception:
            pass
        vstr = str(v).strip().lower()
        if vstr in ('high', 'hi', 'h', 'urgent', 'top'):
            return 0.0
        if vstr in ('med', 'medium', 'mid', 'm', 'normal'):
            return 1.0
        if vstr in ('low', 'lo', 'l'):
            return 2.0
        return float('inf')

    return s.map(to_score, na_action='ignore').astype('float64')


def _apply_priority_sort(ops_df: pd.DataFrame) -> pd.DataFrame:
    """Return operations sorted by priority (ascending). Ties keep original CSV order."""
    ops = ops_df.copy()
    ops['__row__'] = range(len(ops))  # stable tie-breaker
    ops['__priority__'] = _coerce_priority_series(ops)
    ops = ops.sort_values(['__priority__', '__row__'], kind='stable')
    return ops.drop(columns=['__priority__', '__row__'])


_MIX_FLAG_SYNONYMS = ['mix', 'mix?', 'mix after', 'mix_after', 'do mix', 'do_mix']
_MIX_REPS_SYNONYMS = ['mix reps', 'mix_reps', 'mix_n', 'mix times', 'mix_times']
_MIX_VOL_SYNONYMS  = ['mix volume', 'mix_volume', 'mix vol', 'mix_vol']
_MIX_EACH_CHUNK_SYNONYMS = ['mix each chunk', 'mix_each_chunk', 'mix per chunk', 'mix_per_chunk']


def _col_lookup_case_insensitive(df: pd.DataFrame, candidates):
    name_map = {c.lower(): c for c in df.columns}
    for k in candidates:
        if k.lower() in name_map:
            return name_map[k.lower()]
    return None


def _truthy(v) -> bool:
    if pd.isna(v): return False
    if isinstance(v, (int, float)): return v != 0
    v = str(v).strip().lower()
    return v in ('1', 'true', 't', 'yes', 'y', 'on')


def _extract_mix_params(op_row: pd.Series, pip_max_ul: float, total_vol_ul: float):
    """
    Mirror your protocol's mix parameter extraction.
    Returns (do_mix: bool, reps: int, mix_vol_ul: float, mix_each_chunk: bool).
    """
    # mix flag?
    mix_flag_col = _col_lookup_case_insensitive(op_row.to_frame().T, _MIX_FLAG_SYNONYMS)
    do_mix = _truthy(op_row[mix_flag_col]) if mix_flag_col else False

    # reps
    reps_col = _col_lookup_case_insensitive(op_row.to_frame().T, _MIX_REPS_SYNONYMS)
    if reps_col is not None and not pd.isna(op_row[reps_col]):
        try:
            reps = int(op_row[reps_col])
        except Exception:
            reps = 5
    else:
        reps = 5

    # volume
    vol_col = _col_lookup_case_insensitive(op_row.to_frame().T, _MIX_VOL_SYNONYMS)
    if vol_col is not None and not pd.isna(op_row[vol_col]):
        try:
            mix_vol = float(op_row[vol_col])
        except Exception:
            mix_vol = min(0.8 * pip_max_ul, total_vol_ul)
    else:
        mix_vol = min(0.8 * pip_max_ul, total_vol_ul)
    mix_vol = max(1.0, min(mix_vol, pip_max_ul))

    # mix each chunk?
    each_col = _col_lookup_case_insensitive(op_row.to_frame().T, _MIX_EACH_CHUNK_SYNONYMS)
    mix_each_chunk = _truthy(op_row[each_col]) if each_col else False

    return do_mix, reps, mix_vol, mix_each_chunk


def chunk_volumes(total_ul: float, max_ul: float) -> List[float]:
    """Split a volume into chunks that fit the pipette hold limit."""
    vols = []
    remaining = float(total_ul)
    while remaining > 0:
        v = min(max_ul, remaining)
        vols.append(round(v, 2))
        remaining -= v
    return vols


# ----------------- Tip usage estimator (no GUI, no protocol writing) ----------------- #

def estimate_tip_usage(operation_data: pd.DataFrame) -> Dict[str, int]:
    """
    Estimate the exact number of tips used by p300 and p1000, mirroring the logic in
    OpentronsProtocolGenerator_V1 (priority, pipette selection, mix behavior).
    Returns: {'p300': n_p300_tips, 'p1000': n_p1000_tips}
    """
    if operation_data.empty:
        return {'p300': 0, 'p1000': 0}

    ops = operation_data.copy()
    ops['stock labware location 1'] = ops['stock labware location 1'].astype(int)
    ops['receiving labware location'] = ops['receiving labware location'].astype(int)

    # Priority sort
    ops = _apply_priority_sort(ops).reset_index(drop=True)

    # Decide whether a P1000 will be used at all:
    # if any transfer > MAX_P300_HOLD_UL, we plan to load a P1000 and use it.
    any_big = ops['volume 1'].astype(float) > MAX_P300_HOLD_UL
    p1000_loaded = bool(any_big.any())

    current_source = {'p300': None, 'p1000': None}
    picked = {'p300': False, 'p1000': False}
    tips_used = {'p300': 0, 'p1000': 0}

    def select_pipette(total_vol_ul: float) -> str:
        """Choose 'p1000' for >200 µL if the P1000 is loaded; else 'p300'."""
        if p1000_loaded and float(total_vol_ul) > MAX_P300_HOLD_UL:
            return 'p1000'
        return 'p300'

    def _next_source_for_pipette(ops_df: pd.DataFrame, start_row_idx: int, pip_name: str):
        """
        Find the next operation (after start_row_idx) that uses 'pip_name',
        and return its (slot, well) source. If none, return None.
        """
        for i in range(start_row_idx + 1, len(ops_df)):
            nxt = ops_df.iloc[i]
            pn = select_pipette(float(nxt['volume 1']))
            if pn != pip_name:
                continue
            return (
                int(nxt['stock labware location 1']),
                str(nxt['stock well location 1']).strip()
            )
        return None

    for row_idx, op in ops.iterrows():
        src_slot = int(op['stock labware location 1'])
        src_well = str(op['stock well location 1']).strip()
        dst_slot = int(op['receiving labware location'])
        dst_well = str(op['receiving well location']).strip()
        total_vol = float(op['volume 1'])

        pip_name = select_pipette(total_vol)
        max_hold = MAX_P1000_HOLD_UL if pip_name == 'p1000' else MAX_P300_HOLD_UL

        # Mix parameters for this op
        do_mix, mix_reps, mix_vol, mix_each_chunk = _extract_mix_params(op, max_hold, total_vol)

        src_key = (src_slot, src_well)
        if current_source[pip_name] != src_key:
            # Source well changed → drop old tip (if any) and pick up a new one
            if picked[pip_name]:
                picked[pip_name] = False
            picked[pip_name] = True
            tips_used[pip_name] += 1
            current_source[pip_name] = src_key

        chunks = chunk_volumes(total_vol, max_hold)
        for i, chunk in enumerate(chunks):
            mix_now = do_mix and (mix_each_chunk or i == len(chunks) - 1)

            if mix_now:
                keep_tip = False
                if mix_each_chunk and i < len(chunks) - 1:
                    # Mix each chunk; there are more chunks coming from the same source next.
                    keep_tip = False
                else:
                    # Final chunk: look ahead to see if next use of this pipette pulls from this destination.
                    next_src = _next_source_for_pipette(ops, row_idx, pip_name)
                    keep_tip = (next_src is not None and next_src == (dst_slot, dst_well))

                if keep_tip:
                    # Keep the tip and treat the destination as the "current source"
                    current_source[pip_name] = (dst_slot, dst_well)
                else:
                    # Drop tip; a different solution will be aspirated next
                    picked[pip_name] = False
                    current_source[pip_name] = None

                # If we dropped due to mix_each_chunk and there are more chunks, pick up for next chunk
                if mix_each_chunk and i < len(chunks) - 1:
                    picked[pip_name] = True
                    tips_used[pip_name] += 1
                    current_source[pip_name] = src_key
            else:
                # No mix-triggered tip change
                pass

    return tips_used


# ----------------- Labware / stock planning helpers ----------------- #

def canonical_stock_key(solvent: str, contents: str, concentration: float) -> Tuple[str, str, Optional[float]]:
    conc_key: Optional[float]
    if concentration is None or (isinstance(concentration, float) and math.isnan(concentration)):
        conc_key = None
    else:
        conc_key = float(concentration)
    return (str(solvent).strip(), str(contents).strip(), conc_key)


def stock_display_name(solvent: str, contents: str, conc: Optional[float]) -> str:
    solvent = str(solvent).strip()
    contents = str(contents).strip()
    if conc is None or (isinstance(conc, float) and math.isnan(conc)) or contents.lower() == "none":
        return solvent
    conc_str = f"{float(conc):g}"
    return f"{solvent}_{contents}_{conc_str}M"


def generic_well_order(n_wells: int) -> List[str]:
    """Fallback well ordering if no JSON is found."""
    best_rows, best_cols, best_over = None, None, None
    for rows in range(1, min(8, n_wells) + 1):
        cols = math.ceil(n_wells / rows)
        over = rows * cols - n_wells
        if best_over is None or (over >= 0 and over < best_over):
            best_rows, best_cols, best_over = rows, cols, over

    rows = best_rows or 1
    cols = best_cols or n_wells
    wells: List[str] = []
    for r in range(rows):
        row_letter = ROW_LETTERS[r]
        for c in range(1, cols + 1):
            wells.append(f"{row_letter}{c}")
    return wells[:n_wells]


def get_labware_well_order_from_json(labware_title: str, n_wells_fallback: int) -> List[str]:
    """
    Get ordered list of wells for a labware by reading its JSON definition from
    CustomLabwareLibrary/<labware_title>.json. If JSON is missing or invalid,
    fall back to a generic grid using n_wells_fallback.
    """
    json_path = os.path.join(LABWARE_JSON_DIR, f"{labware_title}.json")
    if not os.path.exists(json_path):
        return generic_well_order(n_wells_fallback)

    with open(json_path, "r") as f:
        data = json.load(f)

    ordering = data.get("ordering")
    if isinstance(ordering, list) and ordering and isinstance(ordering[0], list):
        flat_wells: List[str] = []
        for col in ordering:
            for well in col:
                flat_wells.append(str(well))
        return flat_wells

    wells_dict = data.get("wells", {})
    if wells_dict:
        return sorted(wells_dict.keys())

    return generic_well_order(n_wells_fallback)


def slot_to_xy(slot: int) -> Tuple[int, int]:
    col = (slot - 1) % 3
    row = (slot - 1) // 3
    return col, row


# ----------------- Main pipeline ----------------- #

def run_pipeline(
    bayes_csv: str,
    all_possible_stocks_csv: str,
    well_plate_mapping_csv: str,
    stock_labware_catalog_csv: str,
    dest_folder: str,
    total_volume_ul: float = DEFAULT_TOTAL_VOLUME_UL,
    substrate_m: float = DEFAULT_SUBSTRATE_M,
    salt_m: float = DEFAULT_SALT_M,
    max_fill_fraction: float = DEFAULT_MAX_FILL_FRACTION,
    receiving_slot: int = DEFAULT_RECEIVING_SLOT,
    receiving_labware_title: str = "ecmcustom_40_wellplate_881.3ul",
) -> None:
    """
    1) Read optimizer output + stock definitions.
    2) Compute per-reaction component volumes.
    3) Aggregate stock usage and choose vial sizes/types using dead_volume_ul.
    4) Use labware JSON to determine well ordering for each labware.
    5) Place receiving & stock labware on deck (reserving tiprack slots).
    6) Build transfers.
    7) Estimate tip usage and add enough tipracks.
    8) Emit all_stock_solutions_locations.csv, labware information.csv, transfers.csv.
    """
    # ---------- Load input data ----------
    bayes_df = pd.read_csv(bayes_csv)
    stocks_df = pd.read_csv(all_possible_stocks_csv)
    well_map_df = pd.read_csv(well_plate_mapping_csv)
    labware_cat_df = pd.read_csv(stock_labware_catalog_csv)

    for col in ["Solvent", "Contents", "Concentration"]:
        if col not in stocks_df.columns:
            raise ValueError(f"'all_possible_stocks.csv' is missing required column: {col}")
    if "well_number" not in bayes_df.columns:
        raise ValueError("Bayesian optimizer CSV must contain a 'well_number' column.")
    if "equiv_nucleophile" not in bayes_df.columns:
        raise ValueError("Bayesian optimizer CSV must contain an 'equiv_nucleophile' column.")
    if "solvent" not in bayes_df.columns:
        raise ValueError("Bayesian optimizer CSV must contain a 'solvent' column.")
    if "salt" not in bayes_df.columns:
        raise ValueError("Bayesian optimizer CSV must contain a 'salt' column.")

    # Map well_number -> receiving well location
    map_well_num_col = None
    map_well_loc_col = None
    for c in well_map_df.columns:
        cl = c.strip().lower()
        if cl == "well_number":
            map_well_num_col = c
        if "well" in cl and "loc" in cl:
            map_well_loc_col = c
    if map_well_num_col is None or map_well_loc_col is None:
        raise ValueError("Could not find 'well_number' and 'well location' columns in well_plate_mapping.csv.")

    well_map_df = well_map_df[[map_well_num_col, map_well_loc_col]].copy()
    well_map_df.columns = ["well_number", "receiving well location"]

    bayes_df = bayes_df[bayes_df["well_number"].notna()].copy()
    if bayes_df.empty:
        raise ValueError("No rows in Bayesian CSV have a non-NaN 'well_number'.")

    bayes_df = bayes_df.merge(well_map_df, on="well_number", how="left")
    if bayes_df["receiving well location"].isna().any():
        missing = bayes_df[bayes_df["receiving well location"].isna()]["well_number"].unique()
        raise ValueError(f"Missing well mapping for well_number(s): {missing}")

    # ---------- Stock lookup ----------
    stock_lookup: Dict[Tuple[str, str], float] = {}
    for _, row in stocks_df.iterrows():
        solvent = str(row["Solvent"]).strip()
        contents = str(row["Contents"]).strip()
        conc = row["Concentration"]
        key = (solvent, contents)
        if key in stock_lookup and not pd.isna(conc):
            raise ValueError(f"Multiple stock definitions found for {key} in all_possible_stocks.csv")
        stock_lookup[key] = conc

    # ---------- Per-reaction volumes & aggregate stock usage ----------
    stock_usage: Dict[Tuple[str, str, Optional[float]], float] = {}
    component_records = []

    for _, row in bayes_df.iterrows():
        well_num = int(row["well_number"])
        recv_well = str(row["receiving well location"]).strip()
        solvent = str(row["solvent"]).strip()
        salt_name = str(row["salt"]).strip()
        equiv_bz = float(row["equiv_nucleophile"])

        c_sub = float(substrate_m)
        c_salt = float(salt_m)
        c_bz = equiv_bz * c_sub

        V_total = float(total_volume_ul)

        def get_conc(contents: str, solvent_override: Optional[str] = None) -> float:
            lookup_solvent = solvent if solvent_override is None else solvent_override
            key = (lookup_solvent, contents)
            if key not in stock_lookup:
                raise ValueError(
                    f"No stock found in all_possible_stocks.csv for solvent={lookup_solvent}, contents={contents}"
                )
            conc_val = stock_lookup[key]
            if pd.isna(conc_val):
                raise ValueError(
                    f"Stock for {key} has NaN concentration but is required as a non-neat reagent."
                )
            return float(conc_val)

        benzamide_contents = "benzamide"
        benzamide_solvent = solvent
        conc_sub = get_conc("substrate")
        conc_salt = get_conc(salt_name)
        conc_bz = get_conc(benzamide_contents)
        if solvent == "MeCN" and c_bz > conc_bz:
            benzamide_solvent = "MeCN_DMSO"
            if (benzamide_solvent, benzamide_contents) not in stock_lookup:
                raise ValueError(
                    "MeCN requires 'MeCN_DMSO' benzamide stock to meet target concentration, "
                    "but no matching row was found in all_possible_stocks.csv."
                )
            conc_bz = get_conc(benzamide_contents, solvent_override=benzamide_solvent)

        V_sub = V_total * c_sub / conc_sub
        V_salt = V_total * c_salt / conc_salt
        V_bz = V_total * c_bz / conc_bz

        V_components = V_sub + V_salt + V_bz
        if V_components > V_total + 1e-6 and solvent == "MeCN" and benzamide_solvent == "MeCN":
            benzamide_solvent = "MeCN_DMSO"
            if (benzamide_solvent, benzamide_contents) not in stock_lookup:
                raise ValueError(
                    "MeCN requires 'MeCN_DMSO' benzamide stock to fit volume, "
                    "but no matching row was found in all_possible_stocks.csv."
                )
            conc_bz = get_conc(benzamide_contents, solvent_override=benzamide_solvent)
            V_bz = V_total * c_bz / conc_bz
            V_components = V_sub + V_salt + V_bz

        if V_components > V_total + 1e-6:
            raise ValueError(
                f"Component volumes exceed total volume in well_number={well_num}: "
                f"{V_components:.2f} > {V_total:.2f} µL"
            )

        V_solvent = V_total - V_components

        def add_usage(solvent_inner: str, contents_inner: str, conc_val_inner) -> Tuple[str, str, Optional[float]]:
            key_inner = canonical_stock_key(solvent_inner, contents_inner, conc_val_inner)
            stock_usage[key_inner] = stock_usage.get(key_inner, 0.0)
            return key_inner

        # Substrate
        k_sub = add_usage(solvent, "substrate", conc_sub)
        stock_usage[k_sub] += V_sub
        component_records.append({
            "well_number": well_num,
            "receiving well location": recv_well,
            "component": "substrate",
            "stock_key": k_sub,
            "volume_ul": V_sub,
        })

        # Salt
        k_salt = add_usage(solvent, salt_name, conc_salt)
        stock_usage[k_salt] += V_salt
        component_records.append({
            "well_number": well_num,
            "receiving well location": recv_well,
            "component": "salt",
            "stock_key": k_salt,
            "volume_ul": V_salt,
        })

        # Benzamide
        k_bz = add_usage(benzamide_solvent, benzamide_contents, conc_bz)
        stock_usage[k_bz] += V_bz
        component_records.append({
            "well_number": well_num,
            "receiving well location": recv_well,
            "component": benzamide_contents,
            "stock_key": k_bz,
            "volume_ul": V_bz,
        })

        # Neat solvent
        conc_neat = stock_lookup.get((solvent, "none"), float("nan"))
        k_neat = add_usage(solvent, "none", conc_neat)
        stock_usage[k_neat] += V_solvent
        component_records.append({
            "well_number": well_num,
            "receiving well location": recv_well,
            "component": "solvent",
            "stock_key": k_neat,
            "volume_ul": V_solvent,
        })

    # ---------- Labware catalog with JSON-based wells ----------
    required_cat_cols = {"labware_title", "capacity_ul", "n_wells", "dead_volume_ul", "max_copies"}
    if not required_cat_cols.issubset(set(labware_cat_df.columns)):
        raise ValueError(f"'stock_labware_catalog.csv' must contain columns: {required_cat_cols}")

    labware_cat_df = labware_cat_df.copy()
    labware_cat_df["labware_title"] = labware_cat_df["labware_title"].astype(str).str.strip()
    labware_cat_df["capacity_ul"] = labware_cat_df["capacity_ul"].astype(float)
    labware_cat_df["n_wells"] = labware_cat_df["n_wells"].astype(int)
    labware_cat_df["dead_volume_ul"] = labware_cat_df["dead_volume_ul"].astype(float)
    labware_cat_df["max_copies"] = labware_cat_df["max_copies"].astype(int)

    labware_cat_by_title = {row["labware_title"]: row for _, row in labware_cat_df.iterrows()}

    labware_well_order: Dict[str, List[str]] = {}
    labware_n_wells: Dict[str, int] = {}
    for title, row in labware_cat_by_title.items():
        n_wells_csv = int(row["n_wells"])
        wells = get_labware_well_order_from_json(title, n_wells_csv)
        labware_well_order[title] = wells
        labware_n_wells[title] = len(wells)

    # ---------- Choose vial types & counts for each stock ----------
    stock_vial_plan = {}

    for stock_key, total_asp_ul in stock_usage.items():
        if total_asp_ul <= 0:
            continue

        total_needed = total_asp_ul
        best_choice = None  # (waste, labware_title, n_vials, per_vial_asp, n_wells, dead_vol)

        for _, row in labware_cat_df.iterrows():
            title = row["labware_title"]
            capacity = row["capacity_ul"]
            n_wells_plate = labware_n_wells[title]
            dead_vol = row["dead_volume_ul"]
            max_copies = int(row["max_copies"])

            per_vial_asp = capacity * max_fill_fraction - dead_vol
            if per_vial_asp <= 0:
                continue

            max_vials_global = n_wells_plate * max_copies
            min_vials = math.ceil(total_needed / per_vial_asp)
            if min_vials > max_vials_global:
                continue

            waste = per_vial_asp * min_vials - total_needed
            if best_choice is None or waste < best_choice[0]:
                best_choice = (waste, title, min_vials, per_vial_asp, n_wells_plate, dead_vol)

        if best_choice is None:
            raise ValueError(
                f"Could not find a suitable labware type for stock {stock_key} "
                f"with total_needed={total_needed:.1f} µL"
            )

        _, title, n_vials, per_vial_asp, n_wells_plate, dead_vol = best_choice
        stock_vial_plan[stock_key] = {
            "labware_title": title,
            "n_vials": n_vials,
            "per_vial_asp": per_vial_asp,
            "total_needed": total_needed,
            "n_wells_plate": n_wells_plate,
            "dead_volume_ul": dead_vol,
        }

    # Check global max_copies
    total_vials_by_labware: Dict[str, int] = {}
    for stock_key, plan in stock_vial_plan.items():
        title = plan["labware_title"]
        total_vials_by_labware[title] = total_vials_by_labware.get(title, 0) + plan["n_vials"]

    for title, total_vials in total_vials_by_labware.items():
        row = labware_cat_by_title[title]
        n_wells_plate = labware_n_wells[title]
        max_copies = int(row["max_copies"])
        plates_needed = math.ceil(total_vials / n_wells_plate)
        if plates_needed > max_copies:
            raise ValueError(
                f"Labware '{title}' requires {plates_needed} plates to host all stocks "
                f"({total_vials} vials total), but max_copies={max_copies}."
            )

    # ---------- Allocate wells (vials) within each labware type ----------
    labware_to_stock_list: Dict[str, List[Tuple[str, str, Optional[float]]]] = {}
    for stock_key, plan in stock_vial_plan.items():
        title = plan["labware_title"]
        labware_to_stock_list.setdefault(title, []).append(stock_key)

    vials: List[VialSpec] = []
    stock_to_vials: Dict[Tuple[str, str, Optional[float]], List[VialSpec]] = {}
    labware_plate_counts: Dict[str, int] = {}

    for title, stock_keys in labware_to_stock_list.items():
        wells = labware_well_order[title]
        n_wells_plate = len(wells)
        dead_vol = float(labware_cat_by_title[title]["dead_volume_ul"])

        total_vials = sum(stock_vial_plan[sk]["n_vials"] for sk in stock_keys)
        plates_needed = math.ceil(total_vials / n_wells_plate)
        labware_plate_counts[title] = plates_needed

        well_slots = []
        for plate_idx in range(plates_needed):
            for w in wells:
                well_slots.append((plate_idx, w))
        if len(well_slots) < total_vials:
            raise RuntimeError("Internal error: not enough well slots generated.")

        slot_iter = iter(well_slots)

        for stock_key in stock_keys:
            plan = stock_vial_plan[stock_key]
            n_vials = plan["n_vials"]
            total_needed = plan["total_needed"]
            per_vial_asp = plan["per_vial_asp"]

            asp_per_vial = total_needed / n_vials
            if asp_per_vial > per_vial_asp + 1e-6:
                raise RuntimeError(
                    f"Internal error: asp_per_vial exceeds capacity for stock {stock_key}"
                )
            prepared_per_vial = math.ceil((asp_per_vial + dead_vol)/10)*10

            solvent, contents, conc = stock_key
            stock_name = stock_display_name(solvent, contents, conc)

            vial_list: List[VialSpec] = []
            for _ in range(n_vials):
                plate_idx, well = next(slot_iter)
                v = VialSpec(
                    labware_title=title,
                    stock_key=stock_key,
                    stock_name=stock_name,
                    plate_index=plate_idx,
                    well=well,
                    prepared_volume_ul=prepared_per_vial,
                    aspiratable_ul=asp_per_vial,
                )
                vials.append(v)
                vial_list.append(v)
            stock_to_vials[stock_key] = vial_list

    # ---------- Assign deck slots for receiving + stock labware ----------
    plates = []
    plates.append({
        "labware_title": receiving_labware_title,
        "plate_index": 0,
        "total_aspiratable": 0.0,
        "is_receiving": True,
    })

    for title, n_plates in labware_plate_counts.items():
        for plate_idx in range(n_plates):
            total_asp = sum(
                v.aspiratable_ul
                for v in vials
                if v.labware_title == title and v.plate_index == plate_idx
            )
            plates.append({
                "labware_title": title,
                "plate_index": plate_idx,
                "total_aspiratable": total_asp,
                "is_receiving": False,
            })

    plate_to_slot: Dict[Tuple[str, int], int] = {}
    plate_to_slot[(receiving_labware_title, 0)] = int(receiving_slot)

    # Reserve receiving plate + preferred tiprack slots for now
    reserved_slots = {receiving_slot, TIPRACK_200_PREFERRED_SLOT, TIPRACK_1000_PREFERRED_SLOT}
    all_slots = list(range(1, 13))
    free_slots = [s for s in all_slots if s not in reserved_slots]

    rx, ry = slot_to_xy(receiving_slot)
    free_slots_sorted = sorted(
        free_slots, key=lambda s: (slot_to_xy(s)[0] - rx) ** 2 + (slot_to_xy(s)[1] - ry) ** 2
    )

    stock_plates = [p for p in plates if not p.get("is_receiving", False)]
    stock_plates_sorted = sorted(
        stock_plates, key=lambda p: p["total_aspiratable"], reverse=True
    )

    if len(stock_plates_sorted) > len(free_slots_sorted):
        raise ValueError(
            f"Not enough deck slots to place all stock labware "
            f"(need {len(stock_plates_sorted)}, have {len(free_slots_sorted)} after reserving tips)."
        )

    for plate, slot in zip(stock_plates_sorted, free_slots_sorted):
        key = (plate["labware_title"], plate["plate_index"])
        plate_to_slot[key] = slot

    # ---------- Build all_stock_solutions_locations ----------
    stock_location_rows = []
    for v in vials:
        slot = plate_to_slot[(v.labware_title, v.plate_index)]
        solvent, contents, conc = v.stock_key
        stock_location_rows.append({
            "labware location": slot,
            "well location": v.well,
            "Solvent": solvent,
            "contents": contents,
            "concentration": conc,
            "stock name": v.stock_name,
            "volume(ul)": v.prepared_volume_ul,
        })

    stock_locations_df = pd.DataFrame(stock_location_rows)

    # ---------- Build transfers ----------
    from collections import defaultdict

    comps_by_stock: Dict[Tuple[str, str, Optional[float]], List[dict]] = defaultdict(list)
    for rec in component_records:
        comps_by_stock[rec["stock_key"]].append(rec)

    transfer_rows = []
    for stock_key, comps in comps_by_stock.items():
        if stock_key not in stock_to_vials:
            continue
        vials_for_stock = stock_to_vials[stock_key]
        per_vial_capacity = vials_for_stock[0].aspiratable_ul if vials_for_stock else 0.0
        capacities = [per_vial_capacity for _ in vials_for_stock]

        solvent, contents, conc = stock_key
        stock_name = stock_display_name(solvent, contents, conc)

        vial_idx = 0
        for rec in comps:
            remaining = rec["volume_ul"]
            well_number = rec["well_number"]
            recv_well = rec["receiving well location"]

            while remaining > 1e-6:
                if vial_idx >= len(vials_for_stock):
                    raise RuntimeError(
                        f"Out of stock volume for {stock_key} when allocating transfers."
                    )
                avail = capacities[vial_idx]
                if avail <= 1e-6:
                    vial_idx += 1
                    continue
                take = min(remaining, avail)
                capacities[vial_idx] -= take
                remaining -= take

                vial = vials_for_stock[vial_idx]
                slot = plate_to_slot[(vial.labware_title, vial.plate_index)]

                transfer_rows.append({
                    "receiving labware location": int(receiving_slot),
                    "receiving well location": recv_well,
                    "receiving_well_plate_number": int(well_number),
                    "stock labware location 1": int(slot),
                    "stock well location 1": vial.well,
                    "stock_well_contents": stock_name,
                    "volume 1": take,
                })

    transfers_df = pd.DataFrame(transfer_rows)

    # ---------- Estimate tip usage and decide number of tipracks ----------
    tips_used = estimate_tip_usage(transfers_df)
    tips_p300 = tips_used.get('p300', 0)
    tips_p1000 = tips_used.get('p1000', 0)

    TIPS_PER_RACK = 96
    n_racks_200 = 0
    n_racks_1000 = 0

    if tips_p300 > 0:
        n_racks_200 = max(1, math.ceil(tips_p300 / TIPS_PER_RACK))
    if tips_p1000 > 0:
        n_racks_1000 = math.ceil(tips_p1000 / TIPS_PER_RACK)

    # ---------- Build labware information with tipracks ----------
    labware_info_rows = []
    labware_info_rows.append({
        "labware_title": receiving_labware_title,
        "location": int(receiving_slot),
    })
    for (title, plate_idx), slot in plate_to_slot.items():
        if title == receiving_labware_title and plate_idx == 0:
            continue
        labware_info_rows.append({
            "labware_title": title,
            "location": int(slot),
        })

    occupied_slots = set(plate_to_slot.values()) | {receiving_slot}
    all_slots = list(range(1, 13))
    free_slots = [s for s in all_slots if s not in occupied_slots]

    rx, ry = slot_to_xy(receiving_slot)
    free_slots_sorted = sorted(
        free_slots, key=lambda s: (slot_to_xy(s)[0] - rx) ** 2 + (slot_to_xy(s)[1] - ry) ** 2
    )

    # Choose slots for 200µL racks (prefer 10)
    slots_200 = []
    if n_racks_200 > 0 and TIPRACK_200_PREFERRED_SLOT in free_slots_sorted:
        slots_200.append(TIPRACK_200_PREFERRED_SLOT)
        free_slots_sorted.remove(TIPRACK_200_PREFERRED_SLOT)
    while len(slots_200) < n_racks_200 and free_slots_sorted:
        slots_200.append(free_slots_sorted.pop(0))

    # Choose slots for 1000µL racks (prefer 11)
    slots_1000 = []
    if n_racks_1000 > 0 and TIPRACK_1000_PREFERRED_SLOT in free_slots_sorted:
        slots_1000.append(TIPRACK_1000_PREFERRED_SLOT)
        free_slots_sorted.remove(TIPRACK_1000_PREFERRED_SLOT)
    while len(slots_1000) < n_racks_1000 and free_slots_sorted:
        slots_1000.append(free_slots_sorted.pop(0))

    if len(slots_200) < n_racks_200 or len(slots_1000) < n_racks_1000:
        raise ValueError(
            f"Not enough free deck slots to place required tipracks: "
            f"need {n_racks_200}x200µL + {n_racks_1000}x1000µL."
        )

    for s in slots_200:
        labware_info_rows.append({
            "labware_title": TIPRACK_200_TITLE,
            "location": int(s),
        })
    for s in slots_1000:
        labware_info_rows.append({
            "labware_title": TIPRACK_1000_TITLE,
            "location": int(s),
        })

    labware_info_df = pd.DataFrame(labware_info_rows).drop_duplicates(
        subset=["labware_title", "location"]
    )

    # ---------- Save Bayes_to_Opentrons_Bridge_Output ----------
    os.makedirs(dest_folder, exist_ok=True)
    stock_csv_out = os.path.join(dest_folder, "all_stock_solutions_locations.csv")
    labware_csv_out = os.path.join(dest_folder, "labware information.csv")
    transfers_csv_out = os.path.join(dest_folder, "transfers.csv")

    stock_locations_df.to_csv(stock_csv_out, index=False)
    labware_info_df.to_csv(labware_csv_out, index=False)
    transfers_df.to_csv(transfers_csv_out, index=False)

    print(f"Estimated tips: p300={tips_p300}, p1000={tips_p1000}")
    print(f"Added {n_racks_200}x {TIPRACK_200_TITLE} and {n_racks_1000}x {TIPRACK_1000_TITLE}")
    print(f"Saved stock locations to: {stock_csv_out}")
    print(f"Saved labware info to: {labware_csv_out}")
    print(f"Saved transfers to: {transfers_csv_out}")

    return {
        "stock_csv": stock_csv_out,
        "labware_csv": labware_csv_out,
        "transfers_csv": transfers_csv_out,
        "estimated_tips": {"p300": tips_p300, "p1000": tips_p1000},
    }


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Bayes → Opentrons bridge")
    parser.add_argument("--bayes-csv", required=True, help="CSV from Bayesian optimizer")
    parser.add_argument("--all-stocks", required=True, help="all_possible_stocks.csv")
    parser.add_argument("--well-map", required=True, help="well_plate_mapping.csv")
    parser.add_argument("--stock-catalog", required=True, help="stock_labware_catalog.csv")
    parser.add_argument("--dest", required=True, help="Output directory")
    parser.add_argument("--total-volume", type=float, default=DEFAULT_TOTAL_VOLUME_UL, help="Total reaction volume per well (µL)")
    parser.add_argument("--substrate-m", type=float, default=DEFAULT_SUBSTRATE_M, help="Target substrate concentration (M)")
    parser.add_argument("--salt-m", type=float, default=DEFAULT_SALT_M, help="Target salt concentration (M)")
    parser.add_argument("--max-fill", type=float, default=DEFAULT_MAX_FILL_FRACTION, help="Max vial fill fraction")
    parser.add_argument("--receiving-slot", type=int, default=DEFAULT_RECEIVING_SLOT, help="Deck slot for receiving plate")
    parser.add_argument("--receiving-labware", default="ecmcustom_40_wellplate_881.3ul", help="Receiving labware title")
    return parser


def launch_gui():
    root = tk.Tk()
    root.withdraw()

    try:
        messagebox.showinfo(
            "Bayes → Opentrons Bridge",
            "Select the Bayesian optimizer CSV, all_possible_stocks.csv,\n"
            "well_plate_mapping.csv, and stock_labware_catalog.csv.\n"
            "Then choose an output folder."
        )

        bayes_csv = filedialog.askopenfilename(
            title="Select Bayesian optimizer output CSV",
            filetypes=[("CSV files", "*.csv")])
        if not bayes_csv:
            messagebox.showerror("Error", "No Bayesian optimizer CSV selected.")
            return

        all_possible_stocks_csv = filedialog.askopenfilename(
            title="Select all_possible_stocks.csv",
            filetypes=[("CSV files", "*.csv")])
        if not all_possible_stocks_csv:
            messagebox.showerror("Error", "No all_possible_stocks.csv selected.")
            return

        well_plate_mapping_csv = filedialog.askopenfilename(
            title="Select well_plate_mapping.csv",
            filetypes=[("CSV files", "*.csv")])
        if not well_plate_mapping_csv:
            messagebox.showerror("Error", "No well_plate_mapping.csv selected.")
            return

        stock_labware_catalog_csv = filedialog.askopenfilename(
            title="Select stock_labware_catalog.csv",
            filetypes=[("CSV files", "*.csv")])
        if not stock_labware_catalog_csv:
            messagebox.showerror("Error", "No stock_labware_catalog.csv selected.")
            return

        dest_folder = filedialog.askdirectory(title="Select output folder")
        if not dest_folder:
            messagebox.showerror("Error", "No output folder selected.")
            return

        total_volume = simpledialog.askfloat(
            "Total reaction volume (µL)",
            "Enter total reaction volume per well (µL):",
            initialvalue=DEFAULT_TOTAL_VOLUME_UL,
        )
        if total_volume is None:
            total_volume = DEFAULT_TOTAL_VOLUME_UL

        substrate_m = simpledialog.askfloat(
            "Substrate concentration (M)",
            "Enter target substrate concentration in reaction (M):",
            initialvalue=DEFAULT_SUBSTRATE_M,
        )
        if substrate_m is None:
            substrate_m = DEFAULT_SUBSTRATE_M

        salt_m = simpledialog.askfloat(
            "Salt concentration (M)",
            "Enter target salt concentration in reaction (M):",
            initialvalue=DEFAULT_SALT_M,
        )
        if salt_m is None:
            salt_m = DEFAULT_SALT_M

        max_fill_frac = simpledialog.askfloat(
            "Max fill fraction",
            "Enter maximum vial fill fraction (0-1):",
            initialvalue=DEFAULT_MAX_FILL_FRACTION,
        )
        if max_fill_frac is None:
            max_fill_frac = DEFAULT_MAX_FILL_FRACTION

        recv_slot = simpledialog.askinteger(
            "Receiving plate slot",
            "Enter deck slot for receiving plate:",
            initialvalue=DEFAULT_RECEIVING_SLOT,
            minvalue=1, maxvalue=12,
        )
        if recv_slot is None:
            recv_slot = DEFAULT_RECEIVING_SLOT

        receiving_labware_title = "ecmcustom_40_wellplate_881.3ul"

        run_pipeline(
            bayes_csv=bayes_csv,
            all_possible_stocks_csv=all_possible_stocks_csv,
            well_plate_mapping_csv=well_plate_mapping_csv,
            stock_labware_catalog_csv=stock_labware_catalog_csv,
            dest_folder=dest_folder,
            total_volume_ul=total_volume,
            substrate_m=substrate_m,
            salt_m=salt_m,
            max_fill_fraction=max_fill_frac,
            receiving_slot=recv_slot,
            receiving_labware_title=receiving_labware_title,
        )

        messagebox.showinfo(
            "Success",
            "Generated:\n"
            " - all_stock_solutions_locations.csv\n"
            " - labware information.csv\n"
            " - transfers.csv\n"
            f"in folder:\n{dest_folder}"
        )

    except Exception as e:
        messagebox.showerror("Error", f"Failed: {e}")
    finally:
        root.destroy()


def cli_main(argv=None):
    parser = _build_cli()
    args = parser.parse_args(argv)
    outputs = run_pipeline(
        bayes_csv=args.bayes_csv,
        all_possible_stocks_csv=args.all_stocks,
        well_plate_mapping_csv=args.well_map,
        stock_labware_catalog_csv=args.stock_catalog,
        dest_folder=args.dest,
        total_volume_ul=args.total_volume,
        substrate_m=args.substrate_m,
        salt_m=args.salt_m,
        max_fill_fraction=args.max_fill,
        receiving_slot=args.receiving_slot,
        receiving_labware_title=args.receiving_labware,
    )
    for k, v in outputs.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_main()
    else:
        launch_gui()
