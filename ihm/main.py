from pathlib import Path
import tkinter as tk
from interface import ThermalIHM
from liaison import LiaisonSerie
from stockage import Stockage


def main():
    root = tk.Tk()
    liaison = LiaisonSerie()
    stockage = Stockage(Path(__file__).resolve().parent / 'mesures.sqlite3')
    app = ThermalIHM(root, liaison, stockage)
    try:
        root.mainloop()
    finally:
        liaison.close()
        stockage.close()


if __name__ == '__main__':
    main()
