import argparse
import sys

import numpy as np
import pandas as pd
from tkinter import filedialog

mw_dict = {
    'substrate': 185.26,
    'benzamide': 121.1366,
    'benzamide_high_conc': 121.1366,
    'KPF6': 184.0625,
    'LiBF4': 151.905,
    'NaOTf': 156.05,
    'NaBF4': 109.79,

}


def calc_mass_contents_mg(concentration, volume_mL, contents_mw):
    contents_moles = concentration * volume_mL
    contents_mass = contents_moles * contents_mw
    return contents_mass

def stock_prep_main(stock_list_dir, stock_prep_out_dir, labware_info_filedir):

    stock_prep_df = pd.DataFrame(columns=['labware_title','labware_location','stock_well_location','solvent', 'volume(ul)','contents','mass contents (mg)'])

    labware_info_df = pd.read_csv(labware_info_filedir)



    stock_list = pd.read_csv(stock_list_dir)
    for i in range(len(stock_list)):
        entry = stock_list.iloc[i]
        stock_name = entry['stock name']
        #solvent, contents, concentration_M = parse_stock_name(stock_name)
        volume_uL = entry['volume(ul)']
        contents = entry['contents']
        concentration_M = entry['concentration']

        if entry['contents'] != (None or 'none' or 'None'):
            contents_mw = mw_dict[contents]
            volume_mL = volume_uL/1000
            stock_mass = round(calc_mass_contents_mg(concentration_M, volume_mL, contents_mw),1)

        else:
            stock_mass = None

        labware_title = labware_info_df.loc[labware_info_df['location'] == entry['labware location'],'labware_title'].iloc[0]


        if stock_mass == None:
            stock_prep_df.loc[i] = {
                'labware_title': labware_title,
                'labware_location': entry['labware location'],
                'stock_well_location': entry['well location'],
                'concentration': entry['concentration'],
                'solvent': entry['Solvent'],
                'volume(ul)': volume_uL,

            }
        if stock_mass is not None:
            stock_prep_df.loc[i] = {
                'labware_title': labware_title,
                'labware_location': entry['labware location'],
                'stock_well_location': entry['well location'],
                'concentration': entry['concentration'],
                'solvent': entry['Solvent'],
                'volume(ul)': volume_uL,
                'contents': contents,
                'mass contents (mg)': stock_mass
            }
    print()
    stock_prep_df.to_csv(stock_prep_out_dir + '/stock_prep_masses.csv', index=False)

def _build_cli():
    parser = argparse.ArgumentParser(description="Calculate stock prep masses")
    parser.add_argument("--stocks", required=True, help="all_stock_solutions_locations.csv")
    parser.add_argument("--labware", required=True, help="labware information.csv")
    parser.add_argument("--dest", required=True, help="Output directory")
    return parser


def cli_main(argv=None):
    parser = _build_cli()
    args = parser.parse_args(argv)
    stock_prep_main(args.stocks, args.dest, args.labware)
    print(f"Stock prep CSV written to: {args.dest}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_main()
    else:
        stock_list_dir = filedialog.askopenfilename(
            title="Select all_stock_solution_locations.csv file")

        labware_info_filedir = filedialog.askopenfilename(
            title='Select labware location.csv'
        )

        stock_prep_out_dir = filedialog.askdirectory(title="Select output folder")

        stock_prep_main(stock_list_dir, stock_prep_out_dir, labware_info_filedir)



