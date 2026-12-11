# Rassemble les bougies envoyées par semestre (donnees/SYM_5m_AAAA-S.csv.gz) en un fichier par crypto,
# pour rejouer le backtest sans réseau :  python3 ict_backtest.py --local DOSSIER
# Usage : python3 outils/assembler.py <dossier donnees du dépôt de résultats> <dossier de sortie>
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ict_backtest as bt  # noqa: E402

src, dst = sys.argv[1], sys.argv[2]
os.makedirs(dst, exist_ok=True)
syms = sorted({os.path.basename(p).split("_5m_")[0] for p in glob.glob(os.path.join(src, "*_5m_*.csv.gz"))})
for sym in syms:
    T, O, H, L, C, dec = [], [], [], [], [], 0
    for p in sorted(glob.glob(os.path.join(src, "%s_5m_*.csv.gz" % sym))):
        with open(p, "rb") as f:
            D = bt.dec_csvgz(f.read())
        k = 0
        while k < len(D["t"]) and T and D["t"][k] <= T[-1]:
            k += 1
        T += D["t"][k:]
        O += D["o"][k:]
        H += D["h"][k:]
        L += D["l"][k:]
        C += D["c"][k:]
        dec = max(dec, D["dec"])
    with open(os.path.join(dst, "%s_5m.csv.gz" % sym), "wb") as f:
        f.write(bt.enc_csvgz(sym, dec, T, O, H, L, C))
    print("%s : %d bougies, %s → %s" % (sym, len(T), bt.paris(T[0], "%d/%m/%y"), bt.paris(T[-1], "%d/%m/%y %H:%M")))
