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
    all_stocks_entry = add_file_row("all_possible_stocks.csv", "", lambda e: _browse_file(e, "Select all_possible_stocks.csv"))
    map_entry = add_file_row("well_plate_mapping.csv", "", lambda e: _browse_file(e, "Select well_plate_mapping.csv"))
    catalog_entry = add_file_row("stock_labware_catalog.csv", "", lambda e: _browse_file(e, "Select stock_labware_catalog.csv"))
    lcms_labware_entry = add_file_row(
        "labware info - LCMS Prep",
        "",
        lambda e: _browse_file(e, "Select labware information.csv for LCMS prep"),
    )
    dest_entry = add_file_row("Output directory", str(ROOT / "outputs"), lambda e: _browse_dir(e, "Select output directory"))

    reaction_row = ttk.Frame(frm)
    reaction_row.pack(fill=tk.X, pady=2)
    ttk.Label(reaction_row, text="Reaction name (prefix)", width=28, anchor="w").pack(side=tk.LEFT)
    reaction_name_entry = ttk.Entry(reaction_row, width=68)
    reaction_name_entry.pack(side=tk.LEFT, expand=True, fill=tk.X)

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    protocol_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Generate Opentrons protocol", variable=protocol_var).pack(anchor="w")
    stock_prep_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(frm, text="Create stock prep CSV", variable=stock_prep_var).pack(anchor="w")

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    ttk.Label(frm, text="LCMS sample prep outputs", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
    lcms_phase1_var = tk.BooleanVar(value=True)
    lcms_phase2_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Emit phase 1 outputs", variable=lcms_phase1_var).pack(anchor="w")
    ttk.Checkbutton(frm, text="Emit phase 2 outputs", variable=lcms_phase2_var).pack(anchor="w")
    lcms_protocol_var = tk.BooleanVar(value=False)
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

            outputs = run_full_pipeline(
                bayes_csv=Path(bayes_entry.get()),
                all_possible_stocks_csv=Path(all_stocks_entry.get()),
                well_plate_mapping_csv=Path(map_entry.get()),
                stock_labware_catalog_csv=Path(catalog_entry.get()),
                dest_folder=Path(dest_entry.get()),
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
