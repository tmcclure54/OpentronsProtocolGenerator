# make_transfers_from_optimizer.py  (well_number + new transfer columns)
import os, re, sys, math
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
import pandas as pd

# ---------------------- User-tunable defaults ---------------------- #
DEFAULT_TOTAL_uL = 425.0
DEFAULT_RECEIVING_SLOT = 5
FALLBACK_SOLVENT = "DMF"
ROUND_uL = 2
TINY = 1e-9
# ------------------------------------------------------------------ #

SUBSTRATE_TARGET_M = 0.05
SALT_TARGET_M = 0.10

# Optimizer CSV must include these (now using well_number):
REQUIRED_OPT_COLS = [
    "well_number", "f_per_mol", "equiv_nucleophile",
    "effective_voltage", "solvent", "salt", "ce"
]

EXPECTED_STOCK_COLS = {
    "labware location": ["labware location", "labware locaiton"],
    "well location": ["well location", "well", "well_location"],
    "Solvent": ["Solvent", "solvent"],
    "contents": ["contents", "content"],
    "concentration": ["concentration", "conc", "M"]
}

def _pick_col(df: pd.DataFrame, candidates):
    df_cols_lower = {c.lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in df_cols_lower:
            return df_cols_lower[cand.lower()]
    raise KeyError(f"Could not find any of expected columns: {candidates} in {list(df.columns)}")

def _normalize_stocks(df: pd.DataFrame) -> pd.DataFrame:
    col_map = {canon: _pick_col(df, cands) for canon, cands in EXPECTED_STOCK_COLS.items()}
    df = df.rename(columns={v: k for k, v in col_map.items()})

    def parse_M(x):
        if pd.isna(x): return float("nan")
        if isinstance(x, (int, float)): return float(x)
        import re
        m = re.search(r"([0-9]*\.?[0-9]+)", str(x))
        return float(m.group(1)) if m else float("nan")

    df["concentration"] = df["concentration"].apply(parse_M)


    for col in ["Solvent", "contents", "well location"]:
        df[col] = df[col].astype(str).str.strip()   # <-- .str.strip(), not .strip()

    df["labware location"] = df["labware location"].astype(str).str.strip()
    df["_solvent_key"] = df["Solvent"].str.lower()
    df["_contents_key"] = df["contents"].str.lower()
    return df

def _need_stock(stocks: pd.DataFrame, solvent: str, contents: str) -> pd.Series:
    skey = str(solvent).strip().lower()
    ckey = str(contents).strip().lower()
    exact = stocks[(stocks["_solvent_key"] == skey) & (stocks["_contents_key"] == ckey)]
    if len(exact) >= 1:
        return exact.iloc[0]
    if FALLBACK_SOLVENT and skey != FALLBACK_SOLVENT.lower():
        fb = stocks[(stocks["_solvent_key"] == FALLBACK_SOLVENT.lower()) &
                    (stocks["_contents_key"] == ckey)]
        if len(fb) >= 1:
            return fb.iloc[0]
    raise KeyError(f"Missing stock for contents='{contents}' in solvent='{solvent}' "
                   f"(also tried fallback='{FALLBACK_SOLVENT}')")

def _round_pos(x, nd=2):
    r = round(float(x), nd)
    return 0.0 if abs(r) < (10 ** -(nd+1)) else r

def _stock_descriptor(stock_row: pd.Series) -> str:
    """Make 'Solvent_contents_concM' with smart omissions."""
    solvent = str(stock_row.get("Solvent", "")).strip()
    contents = str(stock_row.get("contents", "")).strip()
    conc = stock_row.get("concentration", float("nan"))

    parts = [solvent] if solvent else []
    if contents and contents.lower() != "none":
        parts.append(contents)
    if pd.notna(conc) and float(conc) > 0:
        parts.append(f"{float(conc)}M")
    return "_".join(parts) if parts else ""

def main():
    root = tk.Tk(); root.withdraw()

    messagebox.showinfo("Select files", "Select your optimizer CSV (with 'well_number').")
    opt_path = filedialog.askopenfilename(
        title="Select optimizer CSV (must include well_number)",
        filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
    )
    if not opt_path: return

    messagebox.showinfo("Select stock file", "Select 'all_stock_solutions_locations.csv'.")
    stocks_path = filedialog.askopenfilename(
        title="Select ALL STOCK SOLUTIONS LOCATIONS CSV",
        filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
    )
    if not stocks_path: return

    messagebox.showinfo("Select mapping", "Select 'well_plate_mapping.csv' (well_number → well).")
    map_path = filedialog.askopenfilename(
        title="Select WELL PLATE MAPPING CSV",
        filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
    )
    if not map_path: return

    total_uL = simpledialog.askfloat(
        "Total volume (µL)", "Enter total reaction volume per well (µL):",
        initialvalue=DEFAULT_TOTAL_uL, minvalue=1.0
    )
    if total_uL is None: return

    recv_slot = simpledialog.askinteger(
        "Receiving slot", "Enter receiving labware slot number (e.g., 5):",
        initialvalue=DEFAULT_RECEIVING_SLOT, minvalue=1, maxvalue=11
    )
    if recv_slot is None: return

    # Load files
    opt = pd.read_csv(opt_path)
    missing = [c for c in REQUIRED_OPT_COLS if c not in opt.columns]
    if missing:
        messagebox.showerror("Column error", f"Optimizer CSV missing columns: {missing}")
        return

    stocks_raw = pd.read_csv(stocks_path)
    try:
        stocks = _normalize_stocks(stocks_raw)
    except Exception as e:
        messagebox.showerror("Stocks file error", str(e)); return

    mapping = pd.read_csv(map_path)
    # Expect at least these two columns (allow case/space variants for well col)
    if "well_number" not in mapping.columns:
        messagebox.showerror("Mapping error", f"'well_number' not found in mapping columns: {list(mapping.columns)}")
        return

    well_col = None
    for cand in ["well_location", "well location", "receiving well location", "well"]:
        if cand in mapping.columns:
            well_col = cand; break
        lower = {c.lower(): c for c in mapping.columns}
        if cand.lower() in lower:
            well_col = lower[cand.lower()]; break
    if not well_col:
        messagebox.showerror("Mapping error", f"Could not find a well column in {list(mapping.columns)}")
        return

    mapping = mapping.rename(columns={well_col: "receiving well location"})
    # ensure well_number is int-like (kept as is for output)
    # Build concentrations & join mapping
    opt = opt.copy()
    opt["c_substrate_M"] = SUBSTRATE_TARGET_M
    opt["c_salt_M"] = SALT_TARGET_M
    opt["c_benzamide_M"] = 0.05 * opt["equiv_nucleophile"].astype(float)

    merged = pd.merge(
        opt,
        mapping[["well_number", "receiving well location"]],
        on="well_number",
        how="left"
    )
    if merged["receiving well location"].isna().any():
        bad = merged[merged["receiving well location"].isna()][["well_number"]]
        messagebox.showerror("Mapping error",
                             f"Missing well mapping for well_number values: {bad['well_number'].tolist()}")
        return

    merged["total_uL"] = float(total_uL)
    merged["receiving_slot"] = str(recv_slot)

    # Write conditions_with_conc.csv
    out_dir = os.path.dirname(opt_path)
    cond_out = os.path.join(out_dir, "conditions_with_conc.csv")
    merged.to_csv(cond_out, index=False)

    # Build transfers (add new columns)
    transfers = []
    for _, row in merged.iterrows():
        solvent = str(row["solvent"]).strip()
        salt_name = str(row["salt"]).strip()
        try:
            stock_sub = _need_stock(stocks, solvent, "substrate")
            stock_bnz = _need_stock(stocks, solvent, "benzamide")
            stock_salt = _need_stock(stocks, solvent, salt_name)
            stock_neat = _need_stock(stocks, solvent, "none")
        except KeyError as e:
            messagebox.showerror("Stock lookup error", f"well_number {row['well_number']}: {e}")
            return

        V_total = float(row["total_uL"])
        def vol_needed(Ct, Cs):
            if pd.isna(Cs) or Cs <= 0: raise ValueError("Stock concentration missing or non-positive.")
            return (float(Ct) / float(Cs)) * V_total

        try:
            V_sub  = vol_needed(row["c_substrate_M"],  stock_sub["concentration"])
            V_salt = vol_needed(row["c_salt_M"],       stock_salt["concentration"])
            V_bnz  = vol_needed(row["c_benzamide_M"],  stock_bnz["concentration"])
        except Exception as e:
            messagebox.showerror("Concentration error", f"well_number {row['well_number']}: {e}")
            return

        V_neat = V_total - (V_sub + V_salt + V_bnz)
        if V_neat < -1e-6:
            messagebox.showerror(
                "Volume overfill",
                (f"well_number {row['well_number']}: component volumes exceed total.\n"
                 f"Sub/Salt/Bnz = {V_sub:.3f}/{V_salt:.3f}/{V_bnz:.3f} µL vs Total {V_total:.3f} µL")
            ); return
        V_sub  = _round_pos(V_sub,  ROUND_uL)
        V_salt = _round_pos(V_salt, ROUND_uL)
        V_bnz  = _round_pos(V_bnz,  ROUND_uL)
        V_neat = _round_pos(max(0.0, V_neat), ROUND_uL)

        recv_slot_str = str(row["receiving_slot"])
        recv_well = str(row["receiving well location"]).strip()
        recv_plate_num = row["well_number"]  # NEW: receiving_well_plate_number

        def add_transfer(stock_row, vol_ul):
            if vol_ul <= 0: return
            transfers.append({
                "receiving labware location": recv_slot_str,
                "receiving well location": recv_well,
                "receiving_well_plate_number": recv_plate_num,      # NEW
                "stock labware location 1": str(stock_row["labware location"]),
                "stock well location 1": str(stock_row["well location"]),
                "stock_well_contents": _stock_descriptor(stock_row), # NEW
                "volume 1": vol_ul
            })

        add_transfer(stock_sub,  V_sub)
        add_transfer(stock_salt, V_salt)
        add_transfer(stock_bnz,  V_bnz)
        add_transfer(stock_neat, V_neat)

    transfers_df = pd.DataFrame(
        transfers,
        columns=[
            "receiving labware location",
            "receiving well location",
            "receiving_well_plate_number",
            "stock labware location 1",
            "stock well location 1",
            "stock_well_contents",
            "volume 1",
        ],
    )
    if not transfers_df.empty:
        transfers_df["volume 1"] = transfers_df["volume 1"].astype(float).round(ROUND_uL)

    xfers_out = os.path.join(out_dir, "transfers.csv")
    transfers_df.to_csv(xfers_out, index=False)

    messagebox.showinfo("Done", f"Created:\n- {cond_out}\n- {xfers_out}")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        # show a dialog if Tk is still available
        try:
            from tkinter import messagebox
            messagebox.showerror("Unhandled error", str(e))
        except Exception:
            pass
        sys.exit(1)
