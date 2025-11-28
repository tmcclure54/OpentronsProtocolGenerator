import shutil
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pandas as pd

import Bayes_to_LCMS_sample_prep as lcms_prep

from .pipeline import run_full_pipeline, run_protocol_stage, run_stock_prep_stage, ROOT


def _browse_file(entry: tk.Entry, title: str, pattern: str = "*.csv") -> None:
    path = filedialog.askopenfilename(title=title, filetypes=[("Files", pattern), ("All", "*.*")])
    if path:
        entry.delete(0, tk.END)
        entry.insert(0, path)


def _browse_dir(entry: tk.Entry, title: str) -> None:
    path = filedialog.askdirectory(title=title)
    if path:
        entry.delete(0, tk.END)
        entry.insert(0, path)


def _organize_outputs(
    outputs: dict[str, Path],
    dest_folder: Path,
    *,
    generate_protocol: bool,
    generate_stock_prep: bool,
    lcms_phase1: bool,
    lcms_phase2: bool,
    generate_lcms_protocol: bool,
    labware_catalog: Path | None,
    lcms_labware: Path | None,
    include_reaction_setup: bool = True,
) -> dict[str, Path]:
    """Copy outputs into organized subfolders.

    Missing optional artifacts are ignored so the organizer can run even when
    specific checkboxes are unchecked.
    """

    arranged: dict[str, Path] = {}
    dest_folder.mkdir(parents=True, exist_ok=True)
    extras_dir = dest_folder / "extras"
    organized_dirs = {"Reaction Setup", "LCMS_DilutionVialsPrep", "LCMS_ReactionDilutions", "extras"}

    def copy_output(src: Path | None, dest: Path, key: str) -> None:
        if src is None or not src.exists():
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        arranged[key] = dest

    if include_reaction_setup:
        reaction_dir = dest_folder / "Reaction Setup"
        copy_output(outputs.get("protocol") if generate_protocol else None, reaction_dir / outputs.get("protocol", Path("protocol.py")).name, "protocol")
        copy_output(outputs.get("transfers"), reaction_dir / "transfers.csv", "transfers")
        copy_output(outputs.get("stocks"), reaction_dir / "all_stock_locations.csv", "stocks")

        labware_source = labware_catalog if labware_catalog and labware_catalog.exists() else outputs.get("labware")
        copy_output(labware_source, reaction_dir / "labware information.csv", "labware")

        if generate_stock_prep:
            copy_output(outputs.get("stock_prep"), reaction_dir / "stock_prep" / "stock_prep_masses.csv", "stock_prep")

    if lcms_phase1:
        phase1_dir = dest_folder / "LCMS_DilutionVialsPrep"
        copy_output(outputs.get("phase1_stock"), phase1_dir / outputs.get("phase1_stock", Path("phase1.csv")).name, "phase1_stock")
        copy_output(outputs.get("phase1_transfers"), phase1_dir / outputs.get("phase1_transfers", Path("phase1_transfers.csv")).name, "phase1_transfers")
        if generate_lcms_protocol:
            copy_output(outputs.get("phase1_protocol"), phase1_dir / outputs.get("phase1_protocol", Path("phase1_protocol.py")).name, "phase1_protocol")
        copy_output(lcms_labware, phase1_dir / "labware_information_LCMS_prep.csv", "lcms_labware_phase1")

    if lcms_phase2:
        phase2_dir = dest_folder / "LCMS_ReactionDilutions"
        copy_output(outputs.get("phase2_stock"), phase2_dir / outputs.get("phase2_stock", Path("phase2.csv")).name, "phase2_stock")
        copy_output(outputs.get("phase2_transfers"), phase2_dir / outputs.get("phase2_transfers", Path("phase2_transfers.csv")).name, "phase2_transfers")
        if generate_lcms_protocol:
            copy_output(outputs.get("phase2_protocol"), phase2_dir / outputs.get("phase2_protocol", Path("phase2_protocol.py")).name, "phase2_protocol")
        if "combined_stock" in outputs or "combined_transfers" in outputs:
            copy_output(outputs.get("combined_stock"), phase2_dir / outputs.get("combined_stock", Path("combined_stock.csv")).name, "combined_stock")
            copy_output(outputs.get("combined_transfers"), phase2_dir / outputs.get("combined_transfers", Path("combined_transfers.csv")).name, "combined_transfers")
            if generate_lcms_protocol:
                copy_output(outputs.get("combined_protocol"), phase2_dir / outputs.get("combined_protocol", Path("combined_protocol.py")).name, "combined_protocol")
        copy_output(lcms_labware, phase2_dir / "labware_information_LCMS_prep.csv", "lcms_labware_phase2")

    for entry in dest_folder.iterdir():
        if entry.name in organized_dirs:
            continue
        target = extras_dir / entry.name
        extras_dir.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        shutil.move(str(entry), target)

    for key, path in outputs.items():
        if key in arranged:
            continue
        try:
            relative = path.relative_to(dest_folder)
        except ValueError:
            arranged[key] = path
            continue
        if relative.parts and relative.parts[0] not in organized_dirs:
            relocated = extras_dir / relative
            arranged[key] = relocated if relocated.exists() else path
        else:
            arranged[key] = path

    return arranged


def launch_gui():
    root = tk.Tk()
    root.title("Bayes → Opentrons Orchestrator")

    frm = ttk.Frame(root, padding=10)
    frm.grid(row=0, column=0, sticky="nsew")
    root.columnconfigure(0, weight=1)

    def add_file_row(label, default, browse_func):
        row = ttk.Frame(frm)
        row.pack(fill=tk.X, pady=2)
        ttk.Label(row, text=label, width=28, anchor="w").pack(side=tk.LEFT)
        ent = ttk.Entry(row, width=68)
        ent.pack(side=tk.LEFT, expand=True, fill=tk.X)
        if default:
            ent.insert(0, default)
        ttk.Button(row, text="Browse", command=lambda: browse_func(ent)).pack(side=tk.LEFT, padx=4)
        return ent

    bayes_entry = add_file_row("Bayes optimizer CSV", "", lambda e: _browse_file(e, "Select bayes CSV"))
    all_stocks_entry = add_file_row("all_possible_stocks.csv", str(ROOT / "defaults" / "all_possible_stocks.csv"), lambda e: _browse_file(e, "Select all_possible_stocks.csv"))
    map_entry = add_file_row("well_plate_mapping.csv", str(ROOT / r"defaults/well_plate_mapping.csv"), lambda e: _browse_file(e, "Select well_plate_mapping.csv"))
    catalog_entry = add_file_row("stock_labware_catalog.csv", str(ROOT / r"defaults/stock_labware_catalog.csv"), lambda e: _browse_file(e, "Select stock_labware_catalog.csv"))
    lcms_labware_entry = add_file_row(
        "labware info - LCMS Prep",
        str(ROOT / "defaults/LCMS_Prep_labware information.csv"),
        lambda e: _browse_file(e, "Select labware information.csv for LCMS prep"),
    )
    dest_entry = add_file_row("Output directory", "", lambda e: _browse_dir(e, "Select output directory"))

    reaction_row = ttk.Frame(frm)
    reaction_row.pack(fill=tk.X, pady=2)
    ttk.Label(reaction_row, text="Reaction name (prefix)", width=28, anchor="w").pack(side=tk.LEFT)
    reaction_name_entry = ttk.Entry(reaction_row, width=68)
    reaction_name_entry.pack(side=tk.LEFT, expand=True, fill=tk.X)

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    protocol_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Generate Opentrons protocol", variable=protocol_var).pack(anchor="w")
    stock_prep_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Create stock prep CSV", variable=stock_prep_var).pack(anchor="w")

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    ttk.Label(frm, text="LCMS sample prep outputs", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
    lcms_phase1_var = tk.BooleanVar(value=True)
    lcms_phase2_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Emit phase 1 outputs", variable=lcms_phase1_var).pack(anchor="w")
    ttk.Checkbutton(frm, text="Emit phase 2 outputs", variable=lcms_phase2_var).pack(anchor="w")
    lcms_protocol_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        frm,
        text="Generate LCMS prep Opentrons protocols",
        variable=lcms_protocol_var,
    ).pack(anchor="w")

    def run_full():
        try:
            phase1 = lcms_phase1_var.get()
            phase2 = lcms_phase2_var.get()
            generate_lcms_protocol = lcms_protocol_var.get()

            lcms_requested = phase1 or phase2 or generate_lcms_protocol
            if generate_lcms_protocol and not (phase1 or phase2):
                messagebox.showerror("Error", "Select at least one LCMS phase when generating protocols.")
                return

            if generate_lcms_protocol:
                labware_info_val = lcms_labware_entry.get().strip()
                if not labware_info_val:
                    messagebox.showerror(
                        "Error",
                        "labware info - LCMS Prep is required when generating protocols.",
                    )
                    return
                labware_info_path = Path(labware_info_val)
                if not labware_info_path.exists():
                    messagebox.showerror("Error", f"labware info not found: {labware_info_path}")
                    return
            else:
                labware_info_path = None

            lcms_mode = "both" if phase1 and phase2 else "phase1" if phase1 else "phase2"

            reaction_name = reaction_name_entry.get().strip()
            dest_folder = Path(dest_entry.get())
            catalog_path = Path(catalog_entry.get())

            outputs = run_full_pipeline(
                bayes_csv=Path(bayes_entry.get()),
                all_possible_stocks_csv=Path(all_stocks_entry.get()),
                well_plate_mapping_csv=Path(map_entry.get()),
                stock_labware_catalog_csv=catalog_path,
                dest_folder=dest_folder,
                total_volume_ul=bridge_defaults("total"),
                substrate_m=bridge_defaults("substrate"),
                salt_m=bridge_defaults("salt"),
                max_fill_fraction=bridge_defaults("fill"),
                receiving_slot=bridge_defaults("slot"),
                receiving_labware_title="ecmcustom_40_wellplate_881.3ul",
                generate_protocol=protocol_var.get(),
                generate_stock_prep=stock_prep_var.get(),
                reaction_name=reaction_name,
            )

            if lcms_requested:
                lcms_outputs = lcms_prep.write_phase_outputs(
                    pd.read_csv(bayes_entry.get()),
                    pd.read_csv(map_entry.get()),
                    Path(dest_entry.get()),
                    mode=lcms_mode,
                    generate_protocol=generate_lcms_protocol,
                    labware_info=labware_info_path,
                    reaction_name=reaction_name,
                )
                outputs.update(lcms_outputs)

            outputs = _organize_outputs(
                outputs,
                dest_folder,
                generate_protocol=protocol_var.get(),
                generate_stock_prep=stock_prep_var.get(),
                lcms_phase1=phase1,
                lcms_phase2=phase2,
                generate_lcms_protocol=generate_lcms_protocol,
                labware_catalog=catalog_path,
                lcms_labware=labware_info_path,
            )

            msg_lines = ["Pipeline complete:"]
            for name, path in outputs.items():
                msg_lines.append(f"- {name}: {path}")
            messagebox.showinfo("Success", "\n".join(msg_lines))
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def run_lcms_prep():
        try:
            phase1 = lcms_phase1_var.get()
            phase2 = lcms_phase2_var.get()
            if not (phase1 or phase2):
                messagebox.showerror("Error", "Select at least one LCMS phase to generate.")
                return

            mode = "both" if phase1 and phase2 else "phase1" if phase1 else "phase2"

            bayes_value = bayes_entry.get().strip()
            well_map_value = map_entry.get().strip()
            dest_value = dest_entry.get().strip()

            bayes_path = Path(bayes_value)
            well_map_path = Path(well_map_value)
            out_dir = Path(dest_value)

            for label, path in (
                ("Bayes optimizer CSV", bayes_path),
                ("well_plate_mapping.csv", well_map_path),
            ):
                if not path.name:
                    messagebox.showerror("Error", f"{label} is required.")
                    return
                if not path.exists():
                    messagebox.showerror("Error", f"{label} was not found: {path}")
                    return

            if not dest_value:
                messagebox.showerror("Error", "Output directory is required.")
                return
            if not out_dir.exists():
                messagebox.showerror("Error", f"Output directory does not exist: {out_dir}")
                return

            bayes_df = pd.read_csv(bayes_path)
            well_map_df = pd.read_csv(well_map_path)

            labware_info_val = lcms_labware_entry.get().strip()
            labware_info = Path(labware_info_val) if labware_info_val else None
            reaction_name = reaction_name_entry.get().strip()

            generate_protocol = lcms_protocol_var.get()
            if generate_protocol and labware_info is None:
                messagebox.showerror(
                    "Error",
                    "labware info - LCMS Prep is required when generating protocols.",
                )
                return

            outputs = lcms_prep.write_phase_outputs(
                bayes_df,
                well_map_df,
                out_dir,
                mode=mode,
                generate_protocol=generate_protocol,
                labware_info=labware_info,
                reaction_name=reaction_name,
            )

            outputs = _organize_outputs(
                outputs,
                out_dir,
                generate_protocol=generate_protocol,
                generate_stock_prep=False,
                lcms_phase1=phase1,
                lcms_phase2=phase2,
                generate_lcms_protocol=generate_protocol,
                labware_catalog=None,
                lcms_labware=labware_info,
                include_reaction_setup=False,
            )

            msg_lines = ["LCMS sample prep complete:"]
            for name, path in outputs.items():
                msg_lines.append(f"- {name}: {path}")
            messagebox.showinfo("Success", "\n".join(msg_lines))
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def bridge_defaults(kind: str):
        import Bayes_to_Opentrons_Bridge_V2 as bridge

        if kind == "total":
            return bridge.DEFAULT_TOTAL_VOLUME_UL
        if kind == "substrate":
            return bridge.DEFAULT_SUBSTRATE_M
        if kind == "salt":
            return bridge.DEFAULT_SALT_M
        if kind == "fill":
            return bridge.DEFAULT_MAX_FILL_FRACTION
        if kind == "slot":
            return bridge.DEFAULT_RECEIVING_SLOT
        raise ValueError(kind)

    ttk.Button(frm, text="Run full pipeline", command=run_full).pack(pady=8)

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    ttk.Label(frm, text="Run individual stages", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")

    def run_protocol_only():
        try:
            stocks = filedialog.askopenfilename(title="Select all_stock_solutions_locations.csv", filetypes=[("CSV", "*.csv")])
            labware = filedialog.askopenfilename(title="Select labware information.csv", filetypes=[("CSV", "*.csv")])
            transfers = filedialog.askopenfilename(title="Select transfers.csv", filetypes=[("CSV", "*.csv")])
            dest = filedialog.asksaveasfilename(defaultextension=".py", filetypes=[("Python", "*.py")], title="Save protocol as")
            if not (stocks and labware and transfers and dest):
                return
            run_protocol_stage(Path(stocks), Path(labware), Path(transfers), Path(dest))
            messagebox.showinfo("Success", f"Protocol written to:\n{dest}")
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def run_stock_prep_only():
        try:
            stocks = filedialog.askopenfilename(title="Select all_stock_solutions_locations.csv", filetypes=[("CSV", "*.csv")])
            labware = filedialog.askopenfilename(title="Select labware information.csv", filetypes=[("CSV", "*.csv")])
            dest = filedialog.askdirectory(title="Select output folder")
            if not (stocks and labware and dest):
                return
            run_stock_prep_stage(Path(stocks), Path(labware), Path(dest))
            messagebox.showinfo("Success", f"Stock prep saved under:\n{dest}")
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    btns = ttk.Frame(frm)
    btns.pack(fill=tk.X, pady=4)
    ttk.Button(btns, text="Only: Protocol Generator", command=run_protocol_only).pack(side=tk.LEFT, padx=4)
    ttk.Button(btns, text="Only: Stock Prep", command=run_stock_prep_only).pack(side=tk.LEFT, padx=4)
    ttk.Button(btns, text="Only: LCMS Sample Prep", command=run_lcms_prep).pack(side=tk.LEFT, padx=4)

    root.mainloop()


if __name__ == "__main__":
    launch_gui()
