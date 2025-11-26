import argparse
import importlib.util
import sys
from pathlib import Path
from typing import Dict, Iterable, Optional

import pandas as pd

# Ensure repository root is on the import path so legacy scripts can be loaded
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import Bayes_to_Opentrons_Bridge_V2 as bridge  # noqa: E402
import stock_prep_calculator as stock_prep  # noqa: E402


def format_protocol_filename(base_name: str, reaction_name: str | None = None) -> str:
    prefix = f"{reaction_name.strip()}_" if reaction_name and reaction_name.strip() else ""
    return f"{prefix}{base_name}_OTProtocol.py"


def _load_protocol_module():
    proto_path = ROOT / "OpentronsProtocolGenerator_V1.1.py"
    spec = importlib.util.spec_from_file_location("opentrons_protocol_generator_v1_1", proto_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader  # type: ignore
    spec.loader.exec_module(module)  # type: ignore
    return module


def run_bridge_stage(
    bayes_csv: Path,
    all_possible_stocks_csv: Path,
    well_plate_mapping_csv: Path,
    stock_labware_catalog_csv: Path,
    dest_folder: Path,
    *,
    total_volume_ul: float,
    substrate_m: float,
    salt_m: float,
    max_fill_fraction: float,
    receiving_slot: int,
    receiving_labware_title: str,
) -> Dict[str, Path]:
    outputs = bridge.run_pipeline(
        bayes_csv=str(bayes_csv),
        all_possible_stocks_csv=str(all_possible_stocks_csv),
        well_plate_mapping_csv=str(well_plate_mapping_csv),
        stock_labware_catalog_csv=str(stock_labware_catalog_csv),
        dest_folder=str(dest_folder),
        total_volume_ul=total_volume_ul,
        substrate_m=substrate_m,
        salt_m=salt_m,
        max_fill_fraction=max_fill_fraction,
        receiving_slot=receiving_slot,
        receiving_labware_title=receiving_labware_title,
    )
    return {
        "stocks": Path(outputs.get("stock_csv", dest_folder / "all_stock_solutions_locations.csv")),
        "labware": Path(outputs.get("labware_csv", dest_folder / "labware information.csv")),
        "transfers": Path(outputs.get("transfers_csv", dest_folder / "transfers.csv")),
    }


def run_protocol_stage(
    stock_csv: Path,
    labware_csv: Path,
    transfers_csv: Path,
    destination_path: Path,
) -> None:
    proto = _load_protocol_module()
    stock_df = pd.read_csv(stock_csv)
    labware_df = pd.read_csv(labware_csv)
    operations_df = pd.read_csv(transfers_csv)
    proto.generate_protocol(stock_df, labware_df, operations_df, str(destination_path))


def run_stock_prep_stage(stock_csv: Path, labware_csv: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    stock_prep.stock_prep_main(str(stock_csv), str(output_dir), str(labware_csv))


def run_full_pipeline(
    *,
    bayes_csv: Path,
    all_possible_stocks_csv: Path,
    well_plate_mapping_csv: Path,
    stock_labware_catalog_csv: Path,
    dest_folder: Path,
    total_volume_ul: float,
    substrate_m: float,
    salt_m: float,
    max_fill_fraction: float,
    receiving_slot: int,
    receiving_labware_title: str,
    generate_protocol: bool,
    generate_stock_prep: bool,
    reaction_name: str | None = None,
) -> Dict[str, Path]:
    dest_folder.mkdir(parents=True, exist_ok=True)
    bridge_outputs = run_bridge_stage(
        bayes_csv,
        all_possible_stocks_csv,
        well_plate_mapping_csv,
        stock_labware_catalog_csv,
        dest_folder,
        total_volume_ul=total_volume_ul,
        substrate_m=substrate_m,
        salt_m=salt_m,
        max_fill_fraction=max_fill_fraction,
        receiving_slot=receiving_slot,
        receiving_labware_title=receiving_labware_title,
    )

    if generate_protocol:
        proto_out = dest_folder / format_protocol_filename("Reaction_Setup", reaction_name)
        run_protocol_stage(
            bridge_outputs["stocks"],
            bridge_outputs["labware"],
            bridge_outputs["transfers"],
            proto_out,
        )
        bridge_outputs["protocol"] = proto_out

    if generate_stock_prep:
        stock_prep_dir = dest_folder / "stock_prep"
        run_stock_prep_stage(bridge_outputs["stocks"], bridge_outputs["labware"], stock_prep_dir)
        bridge_outputs["stock_prep"] = stock_prep_dir / "stock_prep_masses.csv"

    return bridge_outputs


def _common_bridge_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bayes-csv", required=True, type=Path, help="CSV from Bayesian optimizer")
    parser.add_argument("--all-stocks", required=True, type=Path, help="all_possible_stocks.csv path")
    parser.add_argument("--well-map", required=True, type=Path, help="well_plate_mapping.csv path")
    parser.add_argument("--stock-catalog", required=True, type=Path, help="stock_labware_catalog.csv path")
    parser.add_argument("--dest", required=True, type=Path, help="Output directory")
    parser.add_argument("--total-volume", type=float, default=bridge.DEFAULT_TOTAL_VOLUME_UL, help="Total reaction volume per well (uL)")
    parser.add_argument("--substrate-m", type=float, default=bridge.DEFAULT_SUBSTRATE_M, help="Target substrate concentration (M)")
    parser.add_argument("--salt-m", type=float, default=bridge.DEFAULT_SALT_M, help="Target salt concentration (M)")
    parser.add_argument("--max-fill", type=float, default=bridge.DEFAULT_MAX_FILL_FRACTION, help="Max vial fill fraction")
    parser.add_argument("--receiving-slot", type=int, default=bridge.DEFAULT_RECEIVING_SLOT, help="Deck slot for receiving plate")
    parser.add_argument("--receiving-labware", type=str, default="ecmcustom_40_wellplate_881.3ul", help="Receiving labware title")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run Bayes→Opentrons pipeline stages")
    sub = parser.add_subparsers(dest="command", required=True)

    # bridge
    p_bridge = sub.add_parser("bridge", help="Run Bayes_to_Opentrons bridge stage")
    _common_bridge_args(p_bridge)

    # protocol generator
    p_proto = sub.add_parser("protocol", help="Generate protocol from CSVs")
    p_proto.add_argument("--stocks", required=True, type=Path, help="all_stock_solutions_locations.csv")
    p_proto.add_argument("--labware", required=True, type=Path, help="labware information.csv")
    p_proto.add_argument("--transfers", required=True, type=Path, help="transfers.csv")
    p_proto.add_argument("--dest", required=True, type=Path, help="Output .py file")

    # stock prep calculator
    p_stock = sub.add_parser("stock-prep", help="Calculate stock prep masses")
    p_stock.add_argument("--stocks", required=True, type=Path, help="all_stock_solutions_locations.csv")
    p_stock.add_argument("--labware", required=True, type=Path, help="labware information.csv")
    p_stock.add_argument("--dest", required=True, type=Path, help="Output directory for stock prep")

    # full pipeline
    p_full = sub.add_parser("full", help="Run bridge, protocol generator, and optional stock prep")
    _common_bridge_args(p_full)
    p_full.add_argument("--no-protocol", action="store_true", help="Skip protocol generation")
    p_full.add_argument("--stock-prep", action="store_true", help="Also emit stock prep masses")
    p_full.add_argument("--reaction-name", type=str, help="Optional prefix for generated protocol filenames")

    return parser


def main(argv: Optional[Iterable[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "bridge":
        outputs = run_bridge_stage(
            args.bayes_csv,
            args.all_stocks,
            args.well_map,
            args.stock_catalog,
            args.dest,
            total_volume_ul=args.total_volume,
            substrate_m=args.substrate_m,
            salt_m=args.salt_m,
            max_fill_fraction=args.max_fill,
            receiving_slot=args.receiving_slot,
            receiving_labware_title=args.receiving_labware,
        )
        for name, path in outputs.items():
            print(f"{name}: {path}")

    elif args.command == "protocol":
        run_protocol_stage(args.stocks, args.labware, args.transfers, args.dest)
        print(f"Protocol saved to: {args.dest}")

    elif args.command == "stock-prep":
        run_stock_prep_stage(args.stocks, args.labware, args.dest)
        print(f"Stock prep CSV saved under: {args.dest}")

    elif args.command == "full":
        outputs = run_full_pipeline(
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
            generate_protocol=not args.no_protocol,
            generate_stock_prep=args.stock_prep,
            reaction_name=args.reaction_name,
        )
        for name, path in outputs.items():
            print(f"{name}: {path}")


if __name__ == "__main__":
    main()
