import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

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
    dest_entry = add_file_row("Output directory", str(ROOT / "outputs"), lambda e: _browse_dir(e, "Select output directory"))

    ttk.Separator(frm, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=6)

    protocol_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Generate Opentrons protocol", variable=protocol_var).pack(anchor="w")
    stock_prep_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(frm, text="Create stock prep CSV", variable=stock_prep_var).pack(anchor="w")

    def run_full():
        try:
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
            )
            msg_lines = ["Pipeline complete:"]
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

    root.mainloop()


if __name__ == "__main__":
    launch_gui()
