# deck_validator_app.py
# ... (unchanged header/comment from previous version) ...

import argparse
import json, math, os, sys, subprocess
import tkinter as tk
from collections import defaultdict
from tkinter import filedialog, messagebox, ttk

import pandas as pd
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

APP_TITLE = "Opentrons Deck Validator"

# --- default places to look for your two scripts ---
CANDIDATE_SCRIPT_DIRS = [
    os.path.dirname(os.path.abspath(__file__)),
    os.getcwd(),
    "/mnt/data",   # where you shared them here
]

BAYES_SCRIPT_NAME = "Bayes_to_Opentrons_bridge.py"       # :contentReference[oaicite:2]{index=2}
PROTO_SCRIPT_NAME = "OpentronsProtocolGenerator_V1.1.py"   # :contentReference[oaicite:3]{index=3}

# ------------------------ Deck geometry (OT-2) ------------------------
DECK_COLS = 3
DECK_ROWS = 4
SLOT_W = 1.0
SLOT_H = 1.0
SLOT_PAD = 0.05

def slot_row_col(slot_num: int):
    idx = slot_num - 1
    row = idx // DECK_COLS
    col = idx % DECK_COLS
    return row, col

def slot_rect(slot_num: int):
    row, col = slot_row_col(slot_num)
    x = col * (SLOT_W + SLOT_PAD)
    y = (DECK_ROWS - 1 - row) * (SLOT_H + SLOT_PAD)
    return x, y, SLOT_W, SLOT_H

def _pick_col(df: pd.DataFrame, candidates):
    cmap = {c.lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in cmap:
            return cmap[cand.lower()]
    return None

def _must_col(df: pd.DataFrame, candidates, human_name="column"):
    c = _pick_col(df, candidates)
    if c is None:
        raise KeyError(f"Missing required {human_name}; tried: {candidates}, in {list(df.columns)}")
    return c

def make_stock_descriptor(solvent, contents, conc):
    s = str(solvent).strip() if pd.notna(solvent) else ""
    c = str(contents).strip() if pd.notna(contents) else ""
    try:
        conc_val = float(conc)
        conc_text = f"{conc_val}M" if conc_val > 0 else ""
    except Exception:
        conc_text = ""
    parts = []
    if s: parts.append(s)
    if c and c.lower() != "none": parts.append(c)
    if conc_text: parts.append(conc_text)
    return "_".join(parts)

def normalize_stocks(stocks_raw: pd.DataFrame) -> pd.DataFrame:
    col_labware = _must_col(stocks_raw, ["labware location", "labware locaiton"], "labware location")
    col_well    = _must_col(stocks_raw, ["well location", "well", "well_location"], "well location")
    col_name    = _pick_col(stocks_raw, ["stock name", "name"])
    col_vol     = _pick_col(stocks_raw, ["volume(ul)", "volume ul", "volume_ul", "volume"])
    col_solvent = _pick_col(stocks_raw, ["Solvent", "solvent"])
    col_cont    = _pick_col(stocks_raw, ["contents", "content"])
    col_conc    = _pick_col(stocks_raw, ["concentration", "conc", "M"])

    df = stocks_raw.copy()
    df[col_labware] = df[col_labware].astype(str).str.strip()
    df[col_well]    = df[col_well].astype(str).str.strip()
    if col_name and col_name not in df: df[col_name] = ""
    if col_vol and col_vol not in df: df[col_vol] = float("nan")
    if col_solvent and col_solvent not in df: df[col_solvent] = ""
    if col_cont and col_cont not in df: df[col_cont] = ""
    if col_conc and col_conc not in df: df[col_conc] = float("nan")

    desc = []
    for _, r in df.iterrows():
        sol = r[col_solvent] if col_solvent else ""
        con = r[col_cont] if col_cont else ""
        cc  = r[col_conc] if col_conc else float("nan")
        desc.append(make_stock_descriptor(sol, con, cc))
    df["_descriptor"] = desc
    return df, {
        "labware": col_labware, "well": col_well, "name": col_name,
        "vol": col_vol, "solvent": col_solvent, "contents": col_cont, "conc": col_conc
    }

def normalize_transfers(xfers_raw: pd.DataFrame) -> (pd.DataFrame, dict):
    c_dst_slot = _must_col(xfers_raw, ["receiving labware location"], "receiving labware location")
    c_dst_well = _must_col(xfers_raw, ["receiving well location"], "receiving well location")
    c_src_slot = _must_col(xfers_raw, ["stock labware location 1"], "stock labware location 1")
    c_src_well = _must_col(xfers_raw, ["stock well location 1"], "stock well location 1")
    c_vol      = _must_col(xfers_raw, ["volume 1", "volume"], "volume 1")
    c_recv_plate_num = _pick_col(xfers_raw, ["receiving_well_plate_number"])
    c_src_desc       = _pick_col(xfers_raw, ["stock_well_contents"])

    df = xfers_raw.copy()
    for col in [c_dst_slot, c_src_slot]:
        df[col] = df[col].astype(str).str.strip()
    for col in [c_dst_well, c_src_well]:
        df[col] = df[col].astype(str).str.strip()
    df[c_vol] = df[c_vol].astype(float)

    return df, {
        "dst_slot": c_dst_slot, "dst_well": c_dst_well,
        "src_slot": c_src_slot, "src_well": c_src_well,
        "vol": c_vol, "recv_plate_num": c_recv_plate_num, "src_desc": c_src_desc
    }

def build_post_maps(xfers: pd.DataFrame, cols: dict):
    to_dst, from_src = defaultdict(list), defaultdict(list)
    for _, r in xfers.iterrows():
        dst = (str(r[cols["dst_slot"]]), str(r[cols["dst_well"]]))
        src = (str(r[cols["src_slot"]]), str(r[cols["src_well"]]))
        vol = float(r[cols["vol"]])
        desc = str(r[cols["src_desc"]]) if cols["src_desc"] else ""
        to_dst[dst].append({"src": src, "vol": vol, "desc": desc})
        from_src[src].append({"dst": dst, "vol": vol})
    return to_dst, from_src

class LabwareDef:
    def __init__(self, load_name, display_name, x_dim, y_dim, wells):
        self.load_name = load_name
        self.display_name = display_name
        self.x_dim = float(x_dim)
        self.y_dim = float(y_dim)
        self.wells = wells

def load_labware_json(path: str) -> LabwareDef:
    with open(path, "r", encoding="utf-8") as f:
        j = json.load(f)
    load_name = j.get("parameters", {}).get("loadName") or j.get("metadata", {}).get("displayName") or os.path.basename(path)
    display_name = j.get("metadata", {}).get("displayName", load_name)
    dims = j.get("dimensions", {})
    wells_j = j.get("wells", {})
    wells = {}
    for wname, wd in wells_j.items():
        wells[wname] = {
            "x": float(wd.get("x", 0.0)),
            "y": float(wd.get("y", 0.0)),
            "diameter": float(wd.get("diameter", 5.0)),
            "depth": float(wd.get("depth", 10.0)),
            "z": float(wd.get("z", 0.0)),
        }
    return LabwareDef(load_name, display_name, dims.get("xDimension", 127.76), dims.get("yDimension", 85.48), wells)

class DeckApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.minsize(1300, 720)

        # Data
        self.stocks_df = None; self.stocks_cols = None
        self.labware_df = None
        self.transfers_df = None; self.xfer_cols = None
        self.to_dst = {}; self.from_src = {}
        self.labware_defs = {}
        self.stock_index = {}

        # script paths (resolved lazily)
        self.bayes_path = None
        self.proto_path = None

        self._build_ui()

    # ---------- helpers for scripts ----------
    def _find_script(self, default_name: str):
        # Try cached
        cached = self.bayes_path if default_name == BAYES_SCRIPT_NAME else self.proto_path
        if cached and os.path.isfile(cached):
            return cached
        # Search common dirs
        for d in CANDIDATE_SCRIPT_DIRS:
            p = os.path.join(d, default_name)
            if os.path.isfile(p):
                return p
        # Ask user
        messagebox.showinfo("Locate Script", f"Please locate '{default_name}'.")
        p = filedialog.askopenfilename(title=f"Select {default_name}", filetypes=[("Python", "*.py"), ("All files", "*.*")])
        return p or None

    def _disable_topbar(self, disabled=True):
        for w in self.topbar_children:
            try:
                w.configure(state=("disabled" if disabled else "normal"))
            except Exception:
                pass

    def _run_script(self, script_path: str, title: str):
        """Run a Python script in a separate process, surfacing stdout/stderr on failure."""
        if not script_path or not os.path.isfile(script_path):
            messagebox.showerror("Script not found", f"Could not locate:\n{script_path or '(none)'}")
            return False
        self._disable_topbar(True)
        self.status.config(text=f"Running {title}…")
        self.update_idletasks()
        try:
            # Use the script's folder as CWD so any local reads/writes behave as expected.
            cwd = os.path.dirname(script_path) or None
            proc = subprocess.run([sys.executable, script_path], cwd=cwd, capture_output=True, text=True)
            if proc.returncode != 0:
                msg = f"{title} failed (exit {proc.returncode}).\n\nSTDOUT:\n{proc.stdout}\n\nSTDERR:\n{proc.stderr}"
                messagebox.showerror(f"{title} error", msg[:4000])
                return False
            else:
                messagebox.showinfo(title, f"{title} completed successfully.")
                return True
        except Exception as e:
            messagebox.showerror(f"{title} error", str(e))
            return False
        finally:
            self._disable_topbar(False)
            self.status.config(text="Ready.")

    def run_bridge_then_protocol(self):
        # find scripts (cached if already chosen)
        if not self.bayes_path:
            self.bayes_path = self._find_script(BAYES_SCRIPT_NAME)
        if not self.bayes_path: return
        if not self.proto_path:
            self.proto_path = self._find_script(PROTO_SCRIPT_NAME)
        if not self.proto_path: return

        ok = self._run_script(self.bayes_path, "Bayes→Opentrons Bridge")  # :contentReference[oaicite:4]{index=4}
        if not ok:
            return
        # Immediately run protocol generator
        self._run_script(self.proto_path, "Opentrons Protocol Generator")  # :contentReference[oaicite:5]{index=5}

    def run_protocol_only(self):
        if not self.proto_path:
            self.proto_path = self._find_script(PROTO_SCRIPT_NAME)
        if not self.proto_path: return
        self._run_script(self.proto_path, "Opentrons Protocol Generator")  # :contentReference[oaicite:6]{index=6}

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self)
        top.pack(side=tk.TOP, fill=tk.X, padx=6, pady=6)

        # Keep handles to easily disable/enable during runs
        self.topbar_children = []

        def add_button(parent, **kwargs):
            b = ttk.Button(parent, **kwargs)
            b.pack(side=tk.LEFT, padx=4)
            self.topbar_children.append(b)
            return b

        add_button(top, text="Load…", command=self.load_all)
        add_button(top, text="Save Image", command=self.save_image)

        ttk.Separator(top, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        # NEW: run buttons
        add_button(top, text="Run Bridge → Protocol", command=self.run_bridge_then_protocol)
        add_button(top, text="Run Protocol Generator", command=self.run_protocol_only)

        ttk.Separator(top, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        self.mode_var = tk.StringVar(value="pre")
        rb1 = ttk.Radiobutton(top, text="Pre-Transfers", variable=self.mode_var, value="pre", command=self.redraw)
        rb2 = ttk.Radiobutton(top, text="Post-Transfers", variable=self.mode_var, value="post", command=self.redraw)
        rb1.pack(side=tk.LEFT, padx=8); rb2.pack(side=tk.LEFT)
        self.topbar_children.extend([rb1, rb2])

        ttk.Label(top, text="Find (e.g., 5 A1):").pack(side=tk.LEFT, padx=(16,4))
        self.search_entry = ttk.Entry(top, width=12)
        self.search_entry.pack(side=tk.LEFT)
        add_button(top, text="Highlight", command=self.search_highlight)

        self.status = ttk.Label(self, text="Load your CSVs and labware JSONs to begin.")
        self.status.pack(fill=tk.X, padx=6, pady=(0,6))

        main = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        main.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(main)
        self.fig, self.ax = plt.subplots(figsize=(9.5, 6.2))
        self.canvas = FigureCanvasTkAgg(self.fig, master=left)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.toolbar = NavigationToolbar2Tk(self.canvas, left)
        self.toolbar.update()
        self.canvas.mpl_connect("button_press_event", self.on_click)

        right = ttk.Frame(main)
        ttk.Label(right, text="Details", font=("TkDefaultFont", 11, "bold")).pack(anchor="w", padx=8, pady=(8,4))
        self.info_text = tk.Text(right, width=44, height=28, wrap="word")
        self.info_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0,8))

        main.add(left, weight=3)
        main.add(right, weight=1)

        self.highlight_artist = None
        self.draw_empty_deck()

    # ---------- (drawing, click, search, save) below are identical to previous version ----------
    def load_all(self):
        try:
            messagebox.showinfo("Select Stocks CSV", "Select 'all_stock_solutions_locations.csv'.")
            stock_path = filedialog.askopenfilename(title="Stocks CSV", filetypes=[("CSV","*.csv")])
            if not stock_path: return
            stocks_raw = pd.read_csv(stock_path)
            self.stocks_df, self.stocks_cols = normalize_stocks(stocks_raw)

            messagebox.showinfo("Select Labware CSV", "Select 'labware information.csv'.")
            labware_path = filedialog.askopenfilename(title="Labware CSV", filetypes=[("CSV","*.csv")])
            if not labware_path: return
            self.labware_df = pd.read_csv(labware_path)
            c_title = _must_col(self.labware_df, ["labware_title", "labware title"], "labware_title")
            c_loc   = _must_col(self.labware_df, ["location", "slot"], "location")
            self.labware_df[c_loc] = self.labware_df[c_loc].astype(int)

            messagebox.showinfo("Select Transfers CSV", "Select 'transfers.csv'.")
            xfers_path = filedialog.askopenfilename(title="Transfers CSV", filetypes=[("CSV","*.csv")])
            if not xfers_path: return
            self.transfers_df, self.xfer_cols = normalize_transfers(pd.read_csv(xfers_path))
            self.to_dst, self.from_src = build_post_maps(self.transfers_df, self.xfer_cols)

            messagebox.showinfo("Select Labware JSON(s)", "Select one or more labware JSON definition files.")
            json_paths = filedialog.askopenfilenames(title="Labware JSON", filetypes=[("JSON","*.json")])
            self.labware_defs.clear()
            for p in json_paths:
                try:
                    lw = load_labware_json(p)
                    self.labware_defs[lw.load_name] = lw
                except Exception as e:
                    messagebox.showwarning("JSON load", f"Failed to read {os.path.basename(p)}: {e}")

            self.index_initial_stocks()
            self.status.config(text="Loaded ✓  (click a well or use Highlight)")
            self.redraw()
        except Exception as e:
            messagebox.showerror("Load error", str(e))

    def load_from_paths(self, stock_path: str, labware_path: str, xfers_path: str, json_paths):
        try:
            stocks_raw = pd.read_csv(stock_path)
            self.stocks_df, self.stocks_cols = normalize_stocks(stocks_raw)

            self.labware_df = pd.read_csv(labware_path)
            c_title = _must_col(self.labware_df, ["labware_title", "labware title"], "labware_title")
            c_loc = _must_col(self.labware_df, ["location", "slot"], "location")
            self.labware_df[c_loc] = self.labware_df[c_loc].astype(int)

            self.transfers_df, self.xfer_cols = normalize_transfers(pd.read_csv(xfers_path))
            self.to_dst, self.from_src = build_post_maps(self.transfers_df, self.xfer_cols)

            self.labware_defs.clear()
            for p in json_paths:
                lw = load_labware_json(p)
                self.labware_defs[lw.load_name] = lw

            self.index_initial_stocks()
            self.status.config(text="Loaded ✓  (click a well or use Highlight)")
            self.redraw()
        except Exception as exc:
            messagebox.showerror("Load error", str(exc))

    def index_initial_stocks(self):
        self.stock_index = {}
        L, W, N, V = (self.stocks_cols["labware"], self.stocks_cols["well"],
                      self.stocks_cols["name"], self.stocks_cols["vol"])
        for _, r in self.stocks_df.iterrows():
            key = (str(r[L]).strip(), str(r[W]).strip())
            self.stock_index[key] = {
                "name": (str(r[N]).strip() if N else ""),
                "desc": str(r["_descriptor"]),
                "vol": (float(r[V]) if V and pd.notna(r[V]) else float("nan"))
            }

    def draw_empty_deck(self):
        self.ax.clear()
        total_w = DECK_COLS*(SLOT_W+SLOT_PAD)-SLOT_PAD
        total_h = DECK_ROWS*(SLOT_H+SLOT_PAD)-SLOT_PAD
        self.ax.set_xlim(-0.05, total_w+0.05)
        self.ax.set_ylim(-0.05, total_h+0.05)
        self.ax.set_aspect("equal")
        self.ax.axis("off")
        for s in range(1, 13):
            x,y,w,h = slot_rect(s)
            rect = matplotlib.patches.FancyBboxPatch((x,y), w, h, boxstyle="round,pad=0.02,rounding_size=0.02",
                                                     linewidth=1, edgecolor="black", facecolor="#F6F6F6")
            self.ax.add_patch(rect)
            self.ax.text(x+0.03, y+h-0.08, str(s), fontsize=10, ha="left", va="top", color="#333333")
        self.canvas.draw_idle()

    def redraw(self):
        self.draw_empty_deck()
        if self.labware_df is None:
            return
        c_title = _pick_col(self.labware_df, ["labware_title", "labware title"])
        c_loc   = _pick_col(self.labware_df, ["location", "slot"])
        self.well_art = []
        for _, lw in self.labware_df.iterrows():
            loc = int(lw[c_loc])
            title = str(lw[c_title]).strip()
            self.draw_labware(loc, title)
        self.canvas.draw_idle()

    def draw_labware(self, slot: int, labware_title: str):
        x,y,w,h = slot_rect(slot)
        self.ax.text(x+w/2, y+h+0.02, f"{labware_title} (slot {slot})", fontsize=9, ha="center", va="bottom")
        bg = matplotlib.patches.FancyBboxPatch((x+0.02, y+0.02), w-0.04, h-0.12,
                                               boxstyle="round,pad=0.02,rounding_size=0.02",
                                               linewidth=1, edgecolor="#BBBBBB", facecolor="white")
        self.ax.add_patch(bg)
        area_x, area_y, area_w, area_h = x+0.05, y+0.06, w-0.10, h-0.20

        lw_def = self.labware_defs.get(labware_title)
        if not lw_def or not lw_def.wells:
            self.ax.text(area_x+area_w/2, area_y+area_h/2, "No JSON wells", fontsize=8, ha="center", va="center", color="#888")
            return

        sx = area_w / float(lw_def.x_dim)
        sy = area_h / float(lw_def.y_dim)

        for wname, wd in lw_def.wells.items():
            wx = area_x + wd["x"] * sx
            wy = area_y + wd["y"] * sy
            r  = (wd["diameter"] * 0.5) * (sx + sy)/2.0
            circ = matplotlib.patches.Circle((wx, wy), r, edgecolor="#2E86DE", facecolor="#EAF3FF", linewidth=1)
            self.ax.add_patch(circ)
            self.ax.text(wx, wy, wname, fontsize=6, ha="center", va="center", color="#1B4F72")
            self.well_art.append({"artist": circ, "slot": str(slot), "well": wname, "load_name": lw_def.load_name, "bbox": (wx, wy, r)})

    def on_click(self, event):
        if not event.inaxes: return
        mx, my = float(event.xdata), float(event.ydata)
        hit, min_d = None, 1e9
        for w in getattr(self, "well_art", []):
            wx, wy, r = w["bbox"]
            d = math.hypot(mx - wx, my - wy)
            if d <= r*1.1 and d < min_d:
                min_d = d; hit = w
        if not hit: return
        self.show_info(hit); self.highlight(hit)

    def highlight(self, w):
        try:
            if self.highlight_artist: self.highlight_artist.remove()
        except Exception: pass
        circle = matplotlib.patches.Circle((w["bbox"][0], w["bbox"][1]), w["bbox"][2]*1.25, fill=False, linewidth=2, edgecolor="#27AE60")
        self.ax.add_patch(circle); self.highlight_artist = circle; self.canvas.draw_idle()

    def show_info(self, w):
        self.info_text.delete("1.0", tk.END)
        mode = self.mode_var.get()
        slot, well = w["slot"], w["well"]
        self.info_text.insert(tk.END, f"Slot {slot} • Well {well}\n" + "-"*34 + "\n")
        key = (slot, well)
        if mode == "pre":
            S = self.stock_index.get(key)
            if S:
                nm = f"{S['name']}: " if S['name'] else ""
                self.info_text.insert(tk.END, f"{nm}{S['desc']}\n")
                if not math.isnan(S["vol"]):
                    self.info_text.insert(tk.END, f"Volume: {S['vol']:.2f} µL\n")
            else:
                self.info_text.insert(tk.END, "No stock row found.\n")
        else:
            arrivals = self.to_dst.get(key, [])
            if arrivals:
                total = sum(x["vol"] for x in arrivals)
                self.info_text.insert(tk.END, f"Incoming transfers ({len(arrivals)}):\n")
                for i, x in enumerate(arrivals, 1):
                    src_slot, src_well = x["src"]; desc = f" — {x['desc']}" if x["desc"] else ""
                    self.info_text.insert(tk.END, f"  {i}. {x['vol']:.2f} µL from {src_slot}:{src_well}{desc}\n")
                self.info_text.insert(tk.END, f"\nTotal added: {total:.2f} µL\n")
            else:
                self.info_text.insert(tk.END, "No incoming transfers.\n")

            departures = self.from_src.get(key, [])
            if departures:
                self.info_text.insert(tk.END, "\nOutgoing transfers:\n")
                used = sum(x["vol"] for x in departures)
                for i, x in enumerate(departures, 1):
                    dst_slot, dst_well = x["dst"]
                    self.info_text.insert(tk.END, f"  {i}. {x['vol']:.2f} µL → {dst_slot}:{dst_well}\n")
                S = self.stock_index.get(key)
                if S and not math.isnan(S["vol"]):
                    remain = max(0.0, S["vol"] - used)
                    self.info_text.insert(tk.END, f"\nInitial stock volume: {S['vol']:.2f} µL\nEstimated remaining: {remain:.2f} µL\n")
            S = self.stock_index.get(key)
            if S and S["desc"]:
                self.info_text.insert(tk.END, f"\nDescriptor: {S['desc']}\n")

    def search_highlight(self):
        txt = self.search_entry.get().strip()
        if not txt: return
        if ":" in txt:
            slot, well = txt.split(":", 1)
        else:
            parts = txt.split()
            if len(parts) == 2:
                slot, well = parts
            else:
                messagebox.showinfo("Find", "Enter like: 5 A1"); return
        for w in getattr(self, "well_art", []):
            if w["slot"] == str(slot).strip() and w["well"].strip().upper() == str(well).strip().upper():
                self.show_info(w); self.highlight(w); return
        messagebox.showinfo("Find", f"Not found: slot {slot} well {well}")

    def save_image(self):
        if not self.fig: return
        path = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG","*.png")], title="Save current deck image as")
        if not path: return
        self.fig.savefig(path, dpi=200)
        messagebox.showinfo("Saved", f"Saved image to:\n{path}")

def _build_cli():
    parser = argparse.ArgumentParser(description="Visualize Opentrons deck layout")
    parser.add_argument("--stocks", help="all_stock_solutions_locations.csv")
    parser.add_argument("--labware", help="labware information.csv")
    parser.add_argument("--transfers", help="transfers.csv")
    parser.add_argument("--labware-json", nargs="*", default=[], help="Labware definition JSON files")
    return parser


def main(argv=None):
    parser = _build_cli()
    args = parser.parse_args(argv)

    app = DeckApp()

    if args.stocks and args.labware and args.transfers and args.labware_json:
        app.after(100, lambda: app.load_from_paths(args.stocks, args.labware, args.transfers, args.labware_json))

    app.mainloop()


if __name__ == "__main__":
    main()
