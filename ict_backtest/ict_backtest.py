# -*- coding: utf-8 -*-
# ICT à la lettre : le backtest sur les vraies bougies de Binance, pour Pythonista.
#
# Il rejoue le script Pine (v7.0) bougie de 5 min par bougie de 5 min, comme TradingView :
# mêmes niveaux, mêmes setups, mêmes ordres, mêmes sorties (stop, BE, TP1, TP2, objectif, temps).
# À chaque lancement :
#   1. il se met à jour tout seul depuis GitHub ;
#   2. il télécharge les bougies qui manquent (Binance) et les garde sur ton iPhone ;
#   3. il rejoue plusieurs réglages et affiche le bilan + la courbe des gains ;
#   4. il envoie le bilan sur GitHub (branche ict-backtest) pour que Claude le lise.
# Le token GitHub reste dans le trousseau de Pythonista : personne d'autre ne le voit.

import os
import sys
import re
import json
import math
import time
import gzip
import base64
import runpy
from array import array
from bisect import bisect_left
from collections import deque
from datetime import datetime, timezone, timedelta

VERSION = "2.4.1"
PINE = "8.3.2"

# ═══════════════ Tes réglages ═══════════════
SYMBOLES   = ["ETHUSDT", "BTCUSDT", "SOLUSDT"]  # le premier est le principal ; BTC/ETH servent aussi pour la SMT
JOURS      = 730      # jours testés (plus 14 jours de chauffe avant)
CAPITAL    = 1000.0   # ton capital (USDT)
RISQUE_PCT = 1.0      # ce que tu acceptes de perdre par trade (% du capital)
ENVOYER    = True     # envoyer le bilan sur GitHub pour Claude

# Données de recherche pour Claude : bougies d'une heure, plusieurs cryptos, plusieurs années (léger et rapide)
RECHERCHE = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT",
             "LINKUSDT", "LTCUSDT", "DOTUSDT", "TRXUSDT",
             # 18 de plus, pour voir si la v8.0 tient aussi ailleurs (plus de trades par jour, même risque)
             "ATOMUSDT", "NEARUSDT", "UNIUSDT", "ETCUSDT", "FILUSDT", "APTUSDT", "ARBUSDT", "OPUSDT", "INJUSDT",
             "SUIUSDT", "AAVEUSDT", "BCHUSDT", "XLMUSDT", "HBARUSDT", "ICPUSDT", "TAOUSDT", "ZECUSDT", "PEPEUSDT"]
RECHERCHE_JOURS = 1460
# Les cryptos que tu trades et qui ne sont pas dans la liste : testées à part (elles ne changent pas les deux groupes)
MES_CRYPTOS = ["ONDOUSDT"]
TOUTES = RECHERCHE + [x for x in MES_CRYPTOS if x not in RECHERCHE]

# Les versions comparées : (clé, nom, bougies du moteur en minutes, réglages)
V8 = dict(winMode="24 h/24", minQ="Tout", entryMode="market", minRR=3.0, maxRR=3.0, tgtR=3.0, useTP=False,
          useBE=False, maxHold=30, memBars=540, trendFilter=True)
# v8.1 : même entrée, sortie suivie (clôture de 4 h sous le plus bas des 2 derniers jours), 30 jours au plus
V81 = dict(V8, minRR=20.0, maxRR=20.0, tgtR=20.0, maxHold=180, exitMode="creux", trailN=12)
# v8.2 : même entrée, stop suiveur (clôture de 4 h à 3 ATR sous le meilleur prix du trade), 30 jours au plus
V82 = dict(V81, exitMode="suiveur", chanK=3.0)
# v8.3 : même chose, mais le stop n'est jamais à plus de 1 ATR de l'entrée (avant : derrière la mèche, 3 ATR en moyenne)
V83 = dict(V82, stopCapATR=1.0)
REGLAGES = [
    ("v83", "v8.3 : 4 h, stop 1 ATR, stop suiveur", 240, V83),
    ("v82", "v8.2 : 4 h, stop derrière la mèche, stop suiveur", 240, V82),
    ("v8", "v8.0 : 4 h, 3 R ou 5 jours", 240, V8),
]

# ═══════════════ GitHub ═══════════════
GH_OWNER = "KerTec"
GH_REPO = "ErrorFlowGuard"
GH_BRANCH = "ict-backtest"
GH_DIR = "ict_backtest"
RAW_URL = "https://raw.githubusercontent.com/%s/%s/%s/%s/ict_backtest.py" % (GH_OWNER, GH_REPO, GH_BRANCH, GH_DIR)
API = "https://api.github.com/repos/%s/%s/contents/" % (GH_OWNER, GH_REPO)
CHAUFFE = 14

NAN = float("nan")
M5 = 300000
H1 = 3600000
DAY = 86400000
WEEK = 7 * DAY
MONDAY0 = 4 * DAY  # lundi 5 janvier 1970, 0 h UTC : les semaines de TradingView commencent le lundi

try:
    import console  # noqa: F401  (Pythonista)
    IN_PYTHONISTA = True
except ImportError:
    IN_PYTHONISTA = False

# Les réglages du script Pine (valeurs par défaut de la v7.0)
DEF = dict(
    winMode="Killzones", minQ="Auto (apprend)", avoidNews=True, skipWE=True, usePO3=True, usePD=True,
    useBBreak=True, cleanOnly=False, useCont=True, bothWays=True, breakN=2, needFvg=True, entryPct=25.0,
    minRR=3.0, tgtR=4.0, maxRR=5.0, useTP=True, tp1Pct=50.0, tp2Pct=25.0, beTP1=True, useBE=True,
    maxTrades=2, needSMT=False, maxSetups=6, reclaimBars=3, confirmBars=24, validBars=12, maxHold=48,
    drLen=288, smtLen=20, stopBuf=0.1, autoMin=8, memBars=2500, feePct=0.05,
)
# Fenêtres en minutes depuis minuit, heure de New York (killzones, Asie, annonces, Silver Bullet, macros)
KZ_LON, KZ_AM, KZ_PM, ASIA, NEWS = (120, 300), (420, 660), (780, 960), (1200, 1439), (505, 520)
SB = ((180, 240), (600, 660), (840, 900))
MACROS = ((153, 180), (243, 270), (530, 550), (590, 610), (650, 670), (710, 730), (790, 820), (915, 945))
BSL_NM = ("PDH", "PWH", "Asie H", "Londres H", "dernier sommet")
SSL_NM = ("PDL", "PWL", "Asie B", "Londres B", "dernier creux")
AUTO = "Auto (apprend)"


def isna(x):
    return x != x


CONSOLE = []
RUN = {"token": None, "stamp": None}


def say(*a):
    msg = " ".join(str(x) for x in a)
    CONSOLE.append(msg)
    print(msg)
    sys.stdout.flush()


# ═══════════════ Heures : New York et Paris (changements d'heure faits à la main) ═══════════════
_bounds_cache = {}
_year_cache = {}


def _sunday_ms(y, m, n):
    # n-ième dimanche du mois (n >= 1) ou le dernier (n = -1), à 0 h UTC
    if n > 0:
        d0 = datetime(y, m, 1, tzinfo=timezone.utc)
        day = 1 + (6 - d0.weekday()) % 7 + 7 * (n - 1)
    else:
        nxt = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=timezone.utc)
        last = nxt - timedelta(days=1)
        day = last.day - (last.weekday() + 1) % 7
    return int(datetime(y, m, day, tzinfo=timezone.utc).timestamp()) * 1000


def _bounds(t):
    d = t // DAY
    y = _year_cache.get(d)
    if y is None:
        y = datetime.fromtimestamp(d * 86400, timezone.utc).year
        _year_cache[d] = y
    b = _bounds_cache.get(y)
    if b is None:
        b = (_sunday_ms(y, 3, 2) + 7 * H1, _sunday_ms(y, 11, 1) + 6 * H1,   # USA : 2 h du matin à New York
             _sunday_ms(y, 3, -1) + H1, _sunday_ms(y, 10, -1) + H1)         # Europe : 1 h UTC
        _bounds_cache[y] = b
    return b


def ny_off(t):
    b = _bounds(t)
    return -4 * H1 if b[0] <= t < b[1] else -5 * H1


def paris_off(t):
    b = _bounds(t)
    return 2 * H1 if b[2] <= t < b[3] else H1


def paris(t, fmt="%d/%m %H:%M"):
    return datetime.fromtimestamp((t + paris_off(t)) / 1000.0, timezone.utc).strftime(fmt)


def in_min(md, ab):
    a, b = ab
    return (a <= md < b) if a <= b else (md >= a or md < b)


# ═══════════════ Bougies : format compact (gzip) et téléchargement Binance ═══════════════
def _z(v):
    return "" if v == 0 else str(v)


def enc_csvgz(sym, dec, T, O, Hh, L, C):
    k = 10 ** dec
    out = ["ict5m,1,%s,%d" % (sym, dec)]
    tp = None
    cp = 0
    for i in range(len(T)):
        o = int(round(O[i] * k))
        h = int(round(Hh[i] * k))
        lo = int(round(L[i] * k))
        c = int(round(C[i] * k))
        if tp is None:
            dt = str(T[i])
        else:
            q = (T[i] - tp) // M5
            dt = "" if q == 1 else str(q)
        out.append("%s,%s,%s,%s,%s" % (dt, _z(o - cp), _z(h - o), _z(o - lo), _z(c - o)))
        tp = T[i]
        cp = c
    return gzip.compress(("\n".join(out) + "\n").encode("ascii"), 9)


def dec_csvgz(blob):
    lines = gzip.decompress(blob).decode("ascii").split("\n")
    head = lines[0].split(",")
    if head[0] != "ict5m":
        raise ValueError("format inconnu")
    sym, dec = head[2], int(head[3])
    k = 10 ** dec
    T, O, Hh, L, C = [], [], [], [], []
    tp = None
    cp = 0
    for ln in lines[1:]:
        if not ln:
            continue
        a = ln.split(",")
        t = int(a[0]) if tp is None else tp + (int(a[0]) if a[0] else 1) * M5
        o = cp + (int(a[1]) if a[1] else 0)
        h = o + (int(a[2]) if a[2] else 0)
        lo = o - (int(a[3]) if a[3] else 0)
        c = o + (int(a[4]) if a[4] else 0)
        T.append(t)
        O.append(o / k)
        Hh.append(h / k)
        L.append(lo / k)
        C.append(c / k)
        tp = t
        cp = c
    return dict(sym=sym, dec=dec, t=T, o=O, h=Hh, l=L, c=C)


HOSTS = ("https://data-api.binance.vision", "https://api.binance.com", "https://api1.binance.com",
         "https://api2.binance.com", "https://api3.binance.com")


def _decimals(s):
    s = s.rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def fetch_klines(sym, start, end, interval="5m", step=M5):
    import requests
    rows = []
    dec = 0
    t = start
    hi = 0
    nreq = 0
    while t < end:
        data = None
        err = ""
        for k in range(len(HOSTS)):
            host = HOSTS[(hi + k) % len(HOSTS)]
            try:
                r = requests.get(host + "/api/v3/klines", timeout=20,
                                 params={"symbol": sym, "interval": interval, "startTime": t, "endTime": end - 1, "limit": 1000})
                if r.status_code == 200:
                    data = r.json()
                    hi = (hi + k) % len(HOSTS)
                    break
                if r.status_code == 400:
                    raise ValueError("%s inconnu chez Binance" % sym)
                err = "HTTP %d" % r.status_code
                if r.status_code in (418, 429):
                    time.sleep(3)
            except ValueError:
                raise
            except Exception as e:  # réseau
                err = str(e)[:80]
        if data is None:
            raise IOError("Binance injoignable (%s)" % err)
        if not data:
            break
        for kl in data:
            rows.append((int(kl[0]), float(kl[1]), float(kl[2]), float(kl[3]), float(kl[4])))
            for s in kl[1:5]:
                d = _decimals(s)
                if d > dec:
                    dec = d
        t = int(data[-1][0]) + step
        nreq += 1
        if nreq % 30 == 0:
            say("   … %s jusqu'au %s" % (sym, paris(t, "%d/%m/%y")))
    return rows, min(dec, 8)


def half_years(T):
    # Découpe les bougies par semestre (UTC) : [("2025-2", début, fin), ...]
    out = []
    a = 0
    for i in range(1, len(T) + 1):
        if i == len(T) or _half(T[i]) != _half(T[a]):
            out.append((_half(T[a]), a, i))
            a = i
    return out


def _half(t):
    d = datetime.fromtimestamp(t // 1000, timezone.utc)
    return "%d-%d" % (d.year, 1 if d.month <= 6 else 2)


def data_dir():
    d = os.environ.get("ICT_HOME") or os.path.join(os.path.expanduser("~/Documents"), "ict_backtest_data")
    if not os.path.isdir(d):
        os.makedirs(d)
    return d


def load_symbol(sym, start, now, offline=False):
    path = os.path.join(data_dir(), sym + "_5m.csv.gz")
    D = None
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                D = dec_csvgz(f.read())
        except Exception:
            D = None
    if D is None:
        D = dict(sym=sym, dec=0, t=[], o=[], h=[], l=[], c=[])
    changed = False
    if not offline:
        T = D["t"]
        if not T or T[0] > start + M5:
            end_b = T[0] if T else now
            say("📥 %s : téléchargement de %d jours de bougies de 5 min…" % (sym, max(1, (end_b - start) // DAY)))
            pre = dict(t=[], o=[], h=[], l=[], c=[])
            a = start
            while a < end_b:
                b = min(a + 30 * DAY, end_b)
                rows, dec = fetch_klines(sym, a, b)
                rows = [r for r in rows if a <= r[0] < b]
                D["dec"] = max(D["dec"], dec)
                for key, j in (("t", 0), ("o", 1), ("h", 2), ("l", 3), ("c", 4)):
                    pre[key].extend(r[j] for r in rows)
                a = b
                npiece = len(pre["t"]) // (30 * 288)
                if a == end_b or npiece % 3 == 0:
                    say("   … %s jusqu'au %s" % (sym, paris(a - M5, "%d/%m/%y")))
                if pre["t"]:
                    with open(path, "wb") as f:
                        f.write(enc_csvgz(sym, D["dec"], pre["t"] + D["t"], pre["o"] + D["o"], pre["h"] + D["h"],
                                          pre["l"] + D["l"], pre["c"] + D["c"]))
            for key in ("t", "o", "h", "l", "c"):
                D[key] = pre[key] + D[key]
            changed = changed or bool(pre["t"])
        last = D["t"][-1] if D["t"] else start - M5
        if last + M5 < now:
            rows, dec = fetch_klines(sym, last + M5, now)
            rows = [r for r in rows if last < r[0] and r[0] + M5 <= now]
            D["dec"] = max(D["dec"], dec)
            for key, j in (("t", 0), ("o", 1), ("h", 2), ("l", 3), ("c", 4)):
                D[key].extend(r[j] for r in rows)
            changed = changed or bool(rows)
    k0 = bisect_left(D["t"], start)
    if k0 > 0:
        for key in ("t", "o", "h", "l", "c"):
            D[key] = D[key][k0:]
        changed = True
    if changed and D["t"]:
        with open(path, "wb") as f:
            f.write(enc_csvgz(sym, D["dec"], D["t"], D["o"], D["h"], D["l"], D["c"]))
    return D


def load_1h(sym, start, now):
    path = os.path.join(data_dir(), sym + "_1h.csv.gz")
    D = None
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                D = dec_csvgz(f.read())
        except Exception:
            D = None
    if D is None:
        D = dict(sym=sym, dec=0, t=[], o=[], h=[], l=[], c=[])
    changed = False
    if not D["t"] or D["t"][0] > start + H1:
        end_b = D["t"][0] if D["t"] else now
        if not D["t"]:
            say("   📥 %s : bougies de 1 h sur %d ans…" % (sym, max(1, (end_b - start) // (365 * DAY))))
        pre = dict(t=[], o=[], h=[], l=[], c=[])
        a = start
        while a < end_b:
            b = min(a + 365 * DAY, end_b)
            rows, dec = fetch_klines(sym, a, b, "1h", H1)
            rows = [r for r in rows if a <= r[0] < b]
            D["dec"] = max(D["dec"], dec)
            for key, j in (("t", 0), ("o", 1), ("h", 2), ("l", 3), ("c", 4)):
                pre[key].extend(r[j] for r in rows)
            a = b
        for key in ("t", "o", "h", "l", "c"):
            D[key] = pre[key] + D[key]
        changed = bool(pre["t"])
    last = D["t"][-1] if D["t"] else start - H1
    if last + H1 < now:
        rows, dec = fetch_klines(sym, last + H1, now, "1h", H1)
        rows = [r for r in rows if last < r[0] and r[0] + H1 <= now]
        D["dec"] = max(D["dec"], dec)
        for key, j in (("t", 0), ("o", 1), ("h", 2), ("l", 3), ("c", 4)):
            D[key].extend(r[j] for r in rows)
        changed = changed or bool(rows)
    if changed and D["t"]:
        with open(path, "wb") as f:
            f.write(enc_csvgz(sym, D["dec"], D["t"], D["o"], D["h"], D["l"], D["c"]))
    return D


def research_data(token):
    # Bougies d'une heure de plusieurs cryptos sur plusieurs années, envoyées au plus une fois par jour
    import hashlib
    now = int(time.time() * 1000) // H1 * H1
    mk = os.path.join(data_dir(), "envoi_recherche.json")
    try:
        with open(mk) as f:
            sent = json.load(f)
    except Exception:
        sent = {}
    say("📚 Données de recherche pour Claude (1 h, %d cryptos, %d ans)…" % (len(TOUTES), RECHERCHE_JOURS // 365))
    n_ok = 0
    loaded = {}
    for sym in TOUTES:
        try:
            D = load_1h(sym, now - RECHERCHE_JOURS * DAY, now)
        except Exception as e:
            say("   %s : %s" % (sym, str(e)[:60]))
            continue
        if not D["t"]:
            continue
        loaded[sym] = D
        blob = enc_csvgz(sym, D["dec"], D["t"], D["o"], D["h"], D["l"], D["c"])
        hsh = hashlib.sha1(gzip.decompress(blob)).hexdigest()
        prev = sent.get(sym) or ["", 0]
        if prev[0] == hsh or time.time() - prev[1] < 20 * 3600:
            n_ok += 1
            continue
        code, msg = 0, ""
        for attempt in range(2):
            try:
                code, msg = gh_put(token, GH_DIR + "/donnees_1h/%s_1h.csv.gz" % sym, blob, "Bougies 1 h %s" % sym)
                break
            except Exception as e:
                code, msg = 0, str(e)[:60]
                time.sleep(3)
        if code in (200, 201):
            sent[sym] = [hsh, time.time()]
            n_ok += 1
        else:
            say("   %s : envoi raté (%s %s), je réessaierai au prochain lancement" % (sym, code or "réseau", msg))
            if code in (401, 403, 404):
                break
        with open(mk, "w") as f:
            json.dump(sent, f)
    say("   %d cryptos à jour." % n_ok)
    return loaded


# ═══════════════ Contexte : journée de New York, semaine, tendance H1 (comme h1Ctx du Pine) ═══════════════
def build_h1ctx(T, Hh, L, C):
    bars = []
    X0 = None
    hh = ll = cc = 0.0
    for i in range(len(T)):
        X = T[i] - T[i] % H1
        if X != X0:
            if X0 is not None:
                bars.append((X0, hh, ll, cc))
            X0, hh, ll = X, Hh[i], L[i]
        else:
            if Hh[i] > hh:
                hh = Hh[i]
            if L[i] < ll:
                ll = L[i]
        cc = C[i]
    if X0 is not None:
        bars.append((X0, hh, ll, cc))
    ctx = {}
    lastD = lastW = None
    dh = dl = dc = yh = yl = yc = ph = pl = wh = wl = NAN
    ema = prevC = prevE = NAN
    alpha = 2.0 / 51
    for X, bh, bl, bc in bars:
        dNY = (X + ny_off(X)) // DAY
        if lastD is None or dNY != lastD:
            ph, pl = yh, yl
            yh, yl, yc = dh, dl, dc
            dh, dl = bh, bl
            lastD = dNY
        else:
            dh = max(dh, bh)
            dl = min(dl, bl)
        dc = bc
        w = (X - MONDAY0) // WEEK
        if lastW is None or w != lastW:
            wh = wl = NAN
            lastW = w
        whB, wlB = wh, wl
        wh = bh if isna(wh) else max(wh, bh)
        wl = bl if isna(wl) else min(wl, bl)
        ctx[X] = (yh, yl, yc, ph, pl, whB, wlB, prevC, prevE)
        ema = bc if isna(ema) else alpha * bc + (1 - alpha) * ema
        prevC, prevE = bc, ema
    return ctx


def build_weeks(T, Hh, L):
    W = {}
    for i in range(len(T)):
        w = (T[i] - MONDAY0) // WEEK
        v = W.get(w)
        if v is None:
            W[w] = [Hh[i], L[i]]
        else:
            if Hh[i] > v[0]:
                v[0] = Hh[i]
            if L[i] < v[1]:
                v[1] = L[i]
    return W


class Obj(object):
    pass


# ═══════════════ Prélude : tout ce qui ne dépend pas des réglages, une fois par bougie de 5 min ═══════════════
def prelude(D, X, drLen=None):
    T, O, Hh, L, C = D["t"], D["o"], D["h"], D["l"], D["c"]
    n = len(T)
    drLen, smtLen = (drLen or DEF["drLen"]), DEF["smtLen"]
    ctx = build_h1ctx(T, Hh, L, C)
    W = build_weeks(T, Hh, L)
    XH = array("d", [NAN]) * n
    XL = array("d", [NAN]) * n
    if X is not None:
        xi = {}
        for j, t in enumerate(X["t"]):
            xi[t] = j
        for i in range(n):
            j = xi.get(T[i])
            if j is not None:
                XH[i] = X["h"][j]
                XL[i] = X["l"][j]
    P = Obj()
    P.n, P.t, P.o, P.h, P.l, P.c = n, T, O, Hh, L, C
    P.xTrend = array("b", [0]) * n
    if X is not None:
        xT, cur, ema, tr, aX = {}, None, None, 0, 2.0 / 21
        XT, XC = X["t"], X["c"]
        for j in range(len(XT)):
            dd = XT[j] // DAY
            if cur is None:
                cur = dd
            elif dd != cur:
                dcl = XC[j - 1]
                ema = dcl if ema is None else aX * dcl + (1 - aX) * ema
                tr = 1 if dcl > ema else -1 if dcl < ema else 0
                cur = dd
            xT[XT[j]] = tr
        last = 0
        for i in range(n):
            v = xT.get(T[i])
            if v is not None:
                last = v
            P.xTrend[i] = last

    def fa():
        return array("d", [NAN]) * n

    def ba():
        return bytearray(n)

    P.atr, P.volR, P.lo6, P.hi6, P.eq, P.phER, P.midOpen = fa(), fa(), fa(), fa(), fa(), fa(), fa()
    P.sth, P.stl, P.yH, P.yL = fa(), fa(), fa(), fa()
    P.phDir, P.h1Dir, P.dBias = array("b", [0]) * n, array("b", [0]) * n, array("b", [0]) * n
    P.md = array("h", [0]) * n
    P.dTrend = array("b", [0]) * n
    P.ema20, P.ema50 = fa(), fa()
    P.fvgBear, P.fvgBull, P.smtBear, P.smtBull, P.newDay, P.gate = ba(), ba(), ba(), ba(), ba(), ba()
    P.kWE, P.kLon, P.kAm, P.kPm, P.kSB, P.kMac, P.kNews, P.kAsia = ba(), ba(), ba(), ba(), ba(), ba(), ba(), ba()
    P.bsl, P.ssl, P.pvH, P.pvL = [None] * n, [None] * n, [None] * n, [None] * n

    atrV = atrS = c5Prev = lo6 = hi6 = NAN
    dqH, dqL = deque(), deque()
    phER, phDir = NAN, 0
    lastDNY = None
    midOpen = NAN
    wasAsia = wasLon = False
    aCurH = aCurL = asiaHi = asiaLo = lCurH = lCurL = lonHi = lonLo = NAN
    lastSTH = lastSTL = swHi = swLo = NAN
    pvH, pvHn, pvL, pvLn = [], [], [], []
    snapH, snapL = (), ()
    taken = []
    prevB = prevS = None
    nanctx = (NAN,) * 9
    curD = None
    emaD = None
    trendD = 0
    aD = 2.0 / 21
    for i in range(n):
        o5, h5, l5, c5, t5 = O[i], Hh[i], L[i], C[i], T[i]
        # Tendance du jour : la clôture du dernier jour (UTC) au-dessus ou en dessous de sa moyenne 20 jours
        dd = t5 // DAY
        if curD is None:
            curD = dd
        elif dd != curD:
            dcl = C[i - 1]
            emaD = dcl if emaD is None else aD * dcl + (1 - aD) * emaD
            trendD = 1 if dcl > emaD else -1 if dcl < emaD else 0
            curD = dd
        P.dTrend[i] = trendD
        # ATR (14) et volatilité de la journée (288)
        trg = h5 - l5 if isna(c5Prev) else max(h5 - l5, abs(h5 - c5Prev), abs(l5 - c5Prev))
        atrV = trg if isna(atrV) else (atrV * 13 + trg) / 14
        atrS = trg if isna(atrS) else (atrS * 287 + trg) / 288
        P.atr[i] = atrV
        e20 = c5 if i == 0 else 2.0 / 21 * c5 + (1 - 2.0 / 21) * P.ema20[i - 1]
        e50 = c5 if i == 0 else 2.0 / 51 * c5 + (1 - 2.0 / 51) * P.ema50[i - 1]
        P.ema20[i], P.ema50[i] = e20, e50
        P.volR[i] = atrV / atrS if atrS > 0 else NAN
        c5Prev = c5
        if i >= 6:
            lo6 = min(L[i - 1], L[i - 2], L[i - 3], L[i - 4], L[i - 5], L[i - 6])
            hi6 = max(Hh[i - 1], Hh[i - 2], Hh[i - 3], Hh[i - 4], Hh[i - 5], Hh[i - 6])
        P.lo6[i], P.hi6[i] = lo6, hi6
        if i >= 2:
            if L[i - 2] > h5:
                P.fvgBear[i] = 1
            if Hh[i - 2] < l5:
                P.fvgBull[i] = 1
        # Premium / discount
        while dqH and dqH[-1][0] <= h5:
            dqH.pop()
        dqH.append((h5, i))
        while dqH[0][1] <= i - drLen:
            dqH.popleft()
        while dqL and dqL[-1][0] >= l5:
            dqL.pop()
        dqL.append((l5, i))
        while dqL[0][1] <= i - drLen:
            dqL.popleft()
        P.eq[i] = (dqH[0][0] + dqL[0][0]) / 2
        # Contexte H1 (journée de New York, semaine, tendance H1) et semaine d'avant
        cx = ctx.get(t5 - t5 % H1, nanctx)
        yH, yL, yC, pH, pL, wkH, wkL, h1C, h1E = cx
        pw = W.get((t5 - MONDAY0) // WEEK - 1)
        pwh, pwl = (pw[0], pw[1]) if pw is not None else (NAN, NAN)
        swH = yH > pH and yC <= pH
        swL = yL < pL and yC >= pL
        dBias = 1 if yC > pH else -1 if yC < pL else -1 if (swH and not swL) else 1 if (swL and not swH) else 0
        h1Dir = 1 if h1C > h1E else -1 if h1C < h1E else 0
        P.yH[i], P.yL[i], P.dBias[i], P.h1Dir[i] = yH, yL, dBias, h1Dir
        # Phase du marché
        if i >= 37:
            net = c5 - C[i - 36]
            path = 0.0
            for k in range(1, 37):
                path += abs(C[i - k + 1] - C[i - k])
            phER = abs(net) / path if path > 0 else 0.0
            sg = 1 if net > 0 else -1 if net < 0 else 0
            phDir = sg if (phER >= 0.3 and sg == h1Dir) else 0
        P.phER[i], P.phDir[i] = phER, phDir
        # SMT
        if i >= smtLen:
            hiP = loP = hiX = loX = NAN
            for k in range(1, smtLen + 1):
                a, b = Hh[i - k], L[i - k]
                hiP = a if isna(hiP) else max(hiP, a)
                loP = b if isna(loP) else min(loP, b)
                xa, xb = XH[i - k], XL[i - k]
                if not isna(xa):
                    hiX = xa if isna(hiX) else max(hiX, xa)
                if not isna(xb):
                    loX = xb if isna(loX) else min(loX, xb)
            x5h, x5l = XH[i], XL[i]
            if not isna(x5h) and not isna(hiX) and not isna(loX) and not isna(hiP):
                if h5 > hiP and x5h <= hiX:
                    P.smtBear[i] = 1
                if l5 < loP and x5l >= loX:
                    P.smtBull[i] = 1
        # Heures (New York)
        loc = t5 + ny_off(t5)
        md = (loc // 60000) % 1440
        wd = (loc // DAY + 3) % 7  # lundi = 0
        kWE = wd >= 5
        kLon, kAm, kPm, kAsia = in_min(md, KZ_LON), in_min(md, KZ_AM), in_min(md, KZ_PM), in_min(md, ASIA)
        P.md[i] = md
        P.kWE[i], P.kLon[i], P.kAm[i], P.kPm[i], P.kAsia[i] = kWE, kLon, kAm, kPm, kAsia
        P.kSB[i] = any(in_min(md, w) for w in SB)
        P.kMac[i] = any(in_min(md, w) for w in MACROS)
        P.kNews[i] = (not kWE) and in_min(md, NEWS)
        dNY = loc // DAY
        if lastDNY is None or dNY != lastDNY:
            lastDNY = dNY
            midOpen = o5
            P.newDay[i] = 1
        P.midOpen[i] = midOpen
        # Ranges d'Asie et de Londres
        if kAsia and not wasAsia:
            aCurH, aCurL = h5, l5
        elif kAsia:
            aCurH, aCurL = max(aCurH, h5), min(aCurL, l5)
        if not kAsia and wasAsia:
            asiaHi, asiaLo = aCurH, aCurL
        wasAsia = kAsia
        if kLon and not wasLon:
            lCurH, lCurL = h5, l5
        elif kLon:
            lCurH, lCurL = max(lCurH, h5), min(lCurL, l5)
        if not kLon and wasLon:
            lonHi, lonLo = lCurH, lCurL
        wasLon = kLon
        # Sommets / creux court terme (ligne rouge) et récents (liquidité)
        if i >= 4:
            m2h, m2l = Hh[i - 2], L[i - 2]
            if m2h > Hh[i] and m2h > Hh[i - 1] and m2h > Hh[i - 3] and m2h > Hh[i - 4]:
                lastSTH = m2h
            if m2l < L[i] and m2l < L[i - 1] and m2l < L[i - 3] and m2l < L[i - 4]:
                lastSTL = m2l
        P.sth[i], P.stl[i] = lastSTH, lastSTL
        chH = chL = False
        if i >= 10:
            m5h, m5l = Hh[i - 5], L[i - 5]
            pkH = pkL = True
            for k in range(1, 6):
                if Hh[i - 5 - k] >= m5h or Hh[i - 5 + k] >= m5h:
                    pkH = False
                if L[i - 5 - k] <= m5l or L[i - 5 + k] <= m5l:
                    pkL = False
            if pkH:
                swHi = m5h
                pvH.append(m5h)
                pvHn.append(i - 5)
                chH = True
            if pkL:
                swLo = m5l
                pvL.append(m5l)
                pvLn.append(i - 5)
                chL = True
        for k in range(len(pvH) - 1, -1, -1):
            if h5 > pvH[k] or i - pvHn[k] > 576:
                del pvH[k]
                del pvHn[k]
                chH = True
        for k in range(len(pvL) - 1, -1, -1):
            if l5 < pvL[k] or i - pvLn[k] > 576:
                del pvL[k]
                del pvLn[k]
                chL = True
        if len(pvH) > 40:
            del pvH[0]
            del pvHn[0]
            chH = True
        if len(pvL) > 40:
            del pvL[0]
            del pvLn[0]
            chL = True
        if chH:
            snapH = tuple(pvH)
        if chL:
            snapL = tuple(pvL)
        P.pvH[i], P.pvL[i] = snapH, snapL
        # Les liquidités du moment (une liquidité déjà prise n'en est plus une)
        b1 = NAN if (not isna(wkH) and wkH > pwh) else pwh
        s1 = NAN if (not isna(wkL) and wkL < pwl) else pwl
        bsl = [yH, b1, asiaHi, lonHi, swHi]
        ssl = [yL, s1, asiaLo, lonLo, swLo]
        for j in range(5):
            if bsl[j] in taken:
                bsl[j] = NAN
            if ssl[j] in taken:
                ssl[j] = NAN
        bsl, ssl = tuple(bsl), tuple(ssl)
        if prevB is not None and bsl == prevB:
            bsl = prevB
        if prevS is not None and ssl == prevS:
            ssl = prevS
        P.bsl[i], P.ssl[i] = bsl, ssl
        prevB, prevS = bsl, ssl
        # Fin de la bougie : une liquidité prise est consommée
        if i >= 30 and atrV > 0:
            P.gate[i] = 1
            for j in range(4):
                hx, lx = bsl[j], ssl[j]
                if not isna(hx) and h5 > hx:
                    taken.append(hx)
                if not isna(lx) and l5 < lx:
                    taken.append(lx)
            while len(taken) > 60:
                taken.pop(0)
            if not isna(swHi) and h5 > swHi:
                swHi = NAN
            if not isna(swLo) and l5 < swLo:
                swLo = NAN
    return P


# ═══════════════ Moteur : les setups, comme dans le Pine ═══════════════
class Setup(object):
    __slots__ = ("dir", "st", "lvl", "name", "major", "timing", "disp", "ext", "dExt", "bar0", "red", "cnt", "out",
                 "smt", "fTop", "fBot", "fOk", "entry", "stp", "tgt", "rsk", "rr", "ote", "grade", "acc", "skip",
                 "oBar", "oTime", "t0", "tTime", "bAl", "lqN", "lqNm", "lqLv", "model", "pw", "fillPx", "tBar",
                 "tStop", "beArm", "be", "tp1", "tp2", "hit1", "hit2", "rem", "rAcc", "pAcc", "x", "mfe", "mae", "best")

    def __init__(self):
        self.dir = self.st = self.bar0 = self.cnt = self.out = self.oBar = self.oTime = self.t0 = 0
        self.tTime = self.lqN = self.model = self.tBar = 0
        self.lvl = self.ext = self.dExt = self.red = self.fTop = self.fBot = self.entry = self.stp = NAN
        self.tgt = self.rsk = self.rr = self.lqLv = self.fillPx = self.tStop = self.tp1 = self.tp2 = NAN
        self.name = self.skip = self.lqNm = ""
        self.major = self.timing = self.smt = self.fOk = self.ote = self.acc = False
        self.beArm = self.be = self.hit1 = self.hit2 = False
        self.disp = self.pw = self.rAcc = self.pAcc = self.mfe = self.mae = 0.0
        self.best = NAN
        self.grade = 3
        self.bAl = 1
        self.rem = 1.0
        self.x = None


def bias_al(d, eb):
    return 0 if eb == 0 else 1 if d == eb else -1


def cat_of(grade, al, model):
    return 8 + grade if model == 1 else grade + (0 if al == 1 else 4)


def grade_of(p):
    return 0 if p >= 8 else 1 if p >= 6 else 2 if p >= 4 else 3


def liq_left(d, e, sp, ex, atrX, lv, nm, pv):
    lo = sp - atrX if d == 1 else e
    hi = e if d == 1 else sp + atrX
    tol = 0.05 * atrX
    n = 0
    bp = NAN
    bn = ""
    for j in range(len(lv)):
        x = lv[j]
        if not isna(x) and lo < x < hi and abs(x - ex) > tol:
            n += 1
            if isna(bp) or abs(x - e) < abs(bp - e):
                bp, bn = x, nm[j]
    if pv:
        for x in pv:
            if lo < x < hi and abs(x - ex) > tol:
                n += 1
                if isna(bp) or abs(x - e) < abs(bp - e):
                    bp, bn = x, ("creux" if d == 1 else "sommet")
        if not isna(bp):
            nEq = 0
            for x in pv:
                if abs(x - bp) <= 0.15 * atrX:
                    nEq += 1
            if nEq >= 2:
                bn = "creux égaux" if d == 1 else "sommets égaux"
    return n, bn, bp


def sess_of(P, i):
    return "LON" if P.kLon[i] else "AM" if P.kAm[i] else "PM" if P.kPm[i] else "ASIE" if P.kAsia[i] else "HORS"


COLS = ["t0", "t_ordre", "t_entree", "t_sortie", "sens", "modele", "note", "biais", "famille", "donne", "pourquoi_pas",
        "niveau", "entree", "stop", "objectif", "rr", "prix_entree", "prix_sortie", "R", "pct", "fin", "tp1", "tp2",
        "stops_restants", "ote", "smt", "macro", "deplacement", "majeur", "h1", "po3", "session", "phase", "er",
        "vol", "nom_stops", "mfe_R", "mae_R", "bougies"]


def engine(P, cfg):
    g = dict(DEF)
    g.update(cfg)
    winMode, minQ = g["winMode"], g["minQ"]
    avoidNews, skipWE, usePO3, usePD = g["avoidNews"], g["skipWE"], g["usePO3"], g["usePD"]
    useBBreak, cleanOnly, useCont, bothWays = g["useBBreak"], g["cleanOnly"], g["useCont"], g["bothWays"]
    breakN, needFvg, entryPct = g["breakN"], g["needFvg"], g["entryPct"]
    minRR, tgtR, maxRR = g["minRR"], g["tgtR"], g["maxRR"]
    useTP, tp1Pct, tp2Pct, beTP1, useBE = g["useTP"], g["tp1Pct"], g["tp2Pct"], g["beTP1"], g["useBE"]
    maxTrades, needSMT, maxSetups = g["maxTrades"], g["needSMT"], g["maxSetups"]
    reclaimBars, confirmBars, validBars, maxHold = g["reclaimBars"], g["confirmBars"], g["validBars"], g["maxHold"]
    stopBuf, autoMin, memBars, feePct = g["stopBuf"], g["autoMin"], g["memBars"], g["feePct"]
    exitMode, trailN, chanK = g.get("exitMode", "fixe"), g.get("trailN", 12), g.get("chanK", 3.0)
    emaX = P.ema50 if g.get("emaN", 20) == 50 else P.ema20
    q1 = tp1Pct / 100
    q2 = min(tp2Pct / 100, 1 - q1)
    fee = feePct / 100

    def partR(d, fill, rsk, p, q):
        return q * ((p - fill) * d - fee * (fill + p)) / rsk

    def partPct(d, fill, p, q):
        return q * (p - fill) / fill * 100 * d

    def tgt_fall(d, e, rsk):
        return e + d * min(max(tgtR, minRR), max(maxRR, minRR)) * rsk

    def pick_target(d, e, rsk, up, dn):
        best = NAN
        need = e + d * minRR * rsk
        lim = e + d * max(maxRR, minRR) * rsk
        for j in range(len(up)):
            x = up[j] if d == 1 else dn[j]
            if not isna(x) and ((need <= x <= lim) if d == 1 else (lim <= x <= need)):
                if isna(best) or (x < best if d == 1 else x > best):
                    best = x
        return tgt_fall(d, e, rsk) if isna(best) else best

    def tp_levels(d, e, rsk, tg, up, dn):
        half = e + (tg - e) * 0.5
        lo1 = e + d * rsk
        t1 = NAN
        for j in range(len(up)):
            x = up[j] if d == 1 else dn[j]
            if not isna(x) and (x - lo1) * d >= 0 and (half - x) * d >= 0:
                if isna(t1) or (x - t1) * d < 0:
                    t1 = x
        if isna(t1):
            t1 = half
        t2 = NAN
        for j in range(len(up)):
            x = up[j] if d == 1 else dn[j]
            if not isna(x) and (x - t1) * d >= 0.5 * rsk and (tg - x) * d >= 0.5 * rsk:
                if isna(t2) or (x - t2) * d < 0:
                    t2 = x
        if isna(t2):
            t2 = t1 + (tg - t1) * 0.5
        return t1, t2

    n = P.n
    T, O, Hh, L, C = P.t, P.o, P.h, P.l, P.c
    setups = []
    mem = deque()
    gN, gWn, gR = [0] * 12, [0] * 12, [0.0] * 12
    memDirty = False
    tradesToday = 0
    biasBroken = False
    bbAt = -1
    bbCnt = 0
    trades = []
    cancels = []
    orders = []

    def accept_cat(c):
        k = c % 4
        nn = gN[c]
        ex = gR[c] / nn if nn > 0 else 0.0
        if minQ == "Tout":
            return True
        if minQ == "A+":
            return k == 0
        if minQ == "A":
            return k <= 1
        if minQ == "B":
            return k <= 2
        return (ex > 0) if nn >= autoMin else k <= 1

    for i in range(n):
        if P.newDay[i]:
            tradesToday = 0
            biasBroken = False
            bbCnt = 0
        if not P.gate[i]:
            continue
        o5, h5, l5, c5, t5 = O[i], Hh[i], L[i], C[i], T[i]
        atrV = P.atr[i]
        dBias = P.dBias[i]
        # Biais cassé dans la journée
        if useBBreak and dBias != 0 and not biasBroken:
            bbCnt = bbCnt + 1 if ((c5 > P.yH[i]) if dBias == -1 else (c5 < P.yL[i])) else 0
            if bbCnt >= breakN:
                biasBroken = True
                bbAt = i
        # Mémoire glissante
        while mem and i - mem[0][0] > memBars:
            mem.popleft()
            memDirty = True
        if memDirty:
            gN, gWn, gR = [0] * 12, [0] * 12, [0.0] * 12
            for (_b, gg, r, _a) in mem:
                gN[gg] += 1
                gR[gg] += r
                if r > 0:
                    gWn[gg] += 1
            memDirty = False
        accBusy = False
        for s in setups:
            if s.acc and (s.st == 3 or s.st == 4):
                accBusy = True
        kNews, kWE = P.kNews[i], P.kWE[i]
        kBlk = (avoidNews and kNews) or (skipWE and kWE)
        h1Dir = P.h1Dir[i]
        midOpen = P.midOpen[i]
        bsl, ssl = P.bsl[i], P.ssl[i]
        fvgBear, fvgBull = P.fvgBear[i], P.fvgBull[i]
        H2, L2 = Hh[i - 2], L[i - 2]
        for s in setups:
            exitPx = NAN
            byTime = byStop = byTrail = False
            killWhy = ""
            d = s.dir
            if biasBroken and s.st < 4 and d == dBias and s.bar0 < bbAt:
                if s.st == 3:
                    killWhy = "biais cassé"
                s.st = 9
            elif s.st == 4 and i > s.tBar:
                # (analyse seulement) le plus loin que le prix est allé pour et contre le trade
                s.best = c5 if isna(s.best) else (max(s.best, c5) if d == 1 else min(s.best, c5))
                fav = (h5 - s.fillPx) if d == 1 else (s.fillPx - l5)
                adv = (s.fillPx - l5) if d == 1 else (h5 - s.fillPx)
                if fav > s.mfe:
                    s.mfe = fav
                if adv > s.mae:
                    s.mae = adv
                if (l5 <= s.tStop) if d == 1 else (h5 >= s.tStop):
                    exitPx = min(o5, s.tStop) if d == 1 else max(o5, s.tStop)
                    byStop = True
                else:
                    if useTP and not s.hit1 and not isna(s.tp1) and ((h5 >= s.tp1) if d == 1 else (l5 <= s.tp1)):
                        p1 = max(o5, s.tp1) if d == 1 else min(o5, s.tp1)
                        s.rAcc += partR(d, s.fillPx, s.rsk, p1, q1)
                        s.pAcc += partPct(d, s.fillPx, p1, q1)
                        s.rem -= q1
                        s.hit1 = True
                        if beTP1 and not s.be:
                            s.be = True
                            s.tStop = s.fillPx
                    if useTP and s.hit1 and not s.hit2 and not isna(s.tp2) and ((h5 >= s.tp2) if d == 1 else (l5 <= s.tp2)):
                        p2 = max(o5, s.tp2) if d == 1 else min(o5, s.tp2)
                        s.rAcc += partR(d, s.fillPx, s.rsk, p2, q2)
                        s.pAcc += partPct(d, s.fillPx, p2, q2)
                        s.rem -= q2
                        s.hit2 = True
                    if s.rem <= 0.0001:
                        exitPx = c5
                    elif (h5 >= s.tgt) if d == 1 else (l5 <= s.tgt):
                        exitPx = max(o5, s.tgt) if d == 1 else min(o5, s.tgt)
                    elif i - s.tBar >= maxHold:
                        exitPx = c5
                        byTime = True
                    elif exitMode == "creux" and ((c5 < min(L[i - trailN:i])) if d == 1 else (c5 > max(Hh[i - trailN:i]))):
                        exitPx = c5
                        byTrail = True
                    elif exitMode == "suiveur" and ((c5 < s.best - chanK * atrV) if d == 1 else (c5 > s.best + chanK * atrV)):
                        exitPx = c5
                        byTrail = True
                    elif exitMode == "moyenne" and ((c5 < emaX[i]) if d == 1 else (c5 > emaX[i])):
                        exitPx = c5
                        byTrail = True
                    elif useBE and not s.be:
                        if (c5 > s.red) if d == 1 else (c5 < s.red):
                            s.beArm = True
                        elif s.beArm and ((c5 > s.fillPx) if d == 1 else (c5 < s.fillPx)):
                            s.be = True
                            s.tStop = s.fillPx
            elif s.st == 3 and i > s.oBar:
                if avoidNews and kNews:
                    killWhy = "annonces"
                    s.st = 9
                elif (l5 <= s.entry) if d == 1 else (h5 >= s.entry):
                    s.fillPx = min(o5, s.entry) if d == 1 else max(o5, s.entry)
                    s.tBar = i
                    s.tTime = t5
                    s.tStop = s.stp
                    s.be = False
                    s.beArm = (c5 > s.red) if d == 1 else (c5 < s.red)
                    s.rem = 1.0
                    s.rAcc = s.pAcc = 0.0
                    s.hit1 = s.hit2 = False
                    s.best = c5
                    s.mfe = max(0.0, ((c5 - s.fillPx) if d == 1 else (s.fillPx - c5)))
                    s.mae = max(0.0, ((s.fillPx - l5) if d == 1 else (h5 - s.fillPx)))
                    s.st = 4
                    if s.acc:
                        tradesToday += 1
                    if (l5 <= s.tStop) if d == 1 else (h5 >= s.tStop):
                        exitPx = min(s.fillPx, s.tStop) if d == 1 else max(s.fillPx, s.tStop)
                        byStop = True
                elif (h5 >= s.tgt) if d == 1 else (l5 <= s.tgt):
                    killWhy = "objectif atteint sans toi"
                    s.st = 9
                elif ((h5 - s.entry) if d == 1 else (s.entry - l5)) >= 0.5 * abs(s.tgt - s.entry):
                    killWhy = "parti sans toi"
                    s.st = 9
                elif i - s.oBar > validBars:
                    killWhy = "ordre expiré"
                    s.st = 9
            elif s.st == 2:
                if (h5 > s.ext) if d == -1 else (l5 < s.ext):
                    s.ext = h5 if d == -1 else l5
                s.dExt = min(s.dExt, l5) if d == -1 else max(s.dExt, h5)
                s.disp = max(s.disp, (c5 - o5) * d / atrV)
                if s.fOk and ((c5 > s.fTop) if d == -1 else (c5 < s.fBot)):
                    s.fOk = False
                if (fvgBear if d == -1 else fvgBull) and i - 2 >= s.bar0:
                    s.fTop = L2 if d == -1 else l5
                    s.fBot = h5 if d == -1 else H2
                    s.fOk = True
                s.cnt = s.cnt + 1 if ((c5 < s.red) if d == -1 else (c5 > s.red)) else 0
                s.out = s.out + 1 if ((c5 > s.lvl) if d == -1 else (c5 < s.lvl)) else 0
                if s.cnt >= breakN and (s.fOk or not needFvg):
                    if s.fOk:
                        e = (s.fBot + entryPct / 100 * (s.fTop - s.fBot)) if d == -1 else (s.fTop - entryPct / 100 * (s.fTop - s.fBot))
                    else:
                        e = s.red
                    if g.get("entryMode") == "market":
                        e = c5
                    sp = s.ext + stopBuf * atrV if d == -1 else s.ext - stopBuf * atrV
                    if g.get("stopMode") == "bougie":
                        # Stop juste au-delà de la bougie de cassure (au moins 0,5 ATR de l'entrée)
                        sp = h5 + stopBuf * atrV if d == -1 else l5 - stopBuf * atrV
                        if abs(sp - e) < 0.5 * atrV:
                            sp = e + 0.5 * atrV if d == -1 else e - 0.5 * atrV
                    rk = (sp - e) * (1 if d == -1 else -1)
                    sp0 = sp
                    fvL = g.get("fvgLvl")
                    if s.fOk:
                        # Niveau de la FVG pour le stop : derrière son bord le plus loin (défaut) ou à une fraction (0,5 = milieu)
                        if fvL is None:
                            fvg_stop = s.fTop + stopBuf * atrV if d == -1 else s.fBot - stopBuf * atrV
                        else:
                            fvg_stop = s.fBot + fvL * (s.fTop - s.fBot) if d == -1 else s.fTop - fvL * (s.fTop - s.fBot)
                        fvg_stop = min(fvg_stop, sp0) if d == -1 else max(fvg_stop, sp0)
                    noCap = False
                    if g.get("stopMode") == "fvg" and s.fOk:
                        # Stop sur la FVG, jamais au-delà de la mèche ; trop près de l'entrée (< 0,3 ATR) : on garde l'autre stop
                        if (fvg_stop - e) * (1 if d == -1 else -1) >= 0.3 * atrV:
                            sp = fvg_stop
                            noCap = not g.get("fvgCap")
                        rk = (sp - e) * (1 if d == -1 else -1)
                    capK = g.get("stopCapATR")
                    if capK and rk > capK * atrV and not noCap:
                        # Stop rapproché : jamais plus loin que capK × ATR de l'entrée
                        rk = capK * atrV
                        sp = e + rk if d == -1 else e - rk
                    if g.get("stopFvg") and s.fOk:
                        # Jamais devant la FVG (ou son milieu) : le stop recule jusqu'à ce niveau, sans dépasser la mèche
                        fv = fvg_stop
                        if (fv - sp) * (1 if d == -1 else -1) > 0:
                            sp = fv
                            rk = (sp - e) * (1 if d == -1 else -1)
                    tgt0 = pick_target(d, e, rk, bsl, ssl) if rk > 0 else NAN
                    gone = rk > 0 and (c5 - e) * d >= 0.5 * abs(tgt0 - e)
                    if rk > 0 and not gone:
                        s.entry, s.stp, s.rsk, s.tgt = e, sp, rk, tgt0
                        if useTP:
                            s.tp1, s.tp2 = tp_levels(d, e, rk, tgt0, bsl, ssl)
                        s.rr = abs(s.tgt - e) / rk
                        leg = abs(s.ext - s.dExt)
                        o62 = s.dExt + 0.62 * leg if d == -1 else s.dExt - 0.62 * leg
                        o79 = s.dExt + 0.79 * leg if d == -1 else s.dExt - 0.79 * leg
                        s.ote = leg > 0 and ((o62 <= e <= o79) if d == -1 else (o79 <= e <= o62))
                        if d == 1:
                            s.lqN, s.lqNm, s.lqLv = liq_left(1, e, sp, s.ext, atrV, ssl, SSL_NM, P.pvL[i])
                        else:
                            s.lqN, s.lqNm, s.lqLv = liq_left(-1, e, sp, s.ext, atrV, bsl, BSL_NM, P.pvH[i])
                        # La note du setup
                        s.bAl = bias_al(d, 0 if biasBroken else dBias)
                        fvgBig = s.fOk and atrV > 0 and (s.fTop - s.fBot) / atrV >= 0.25
                        po3ok = isna(midOpen) or ((s.lvl > midOpen) if d == -1 else (s.lvl < midOpen))
                        h1ok = h1Dir == d
                        if s.model == 1:
                            pts = ((2 if s.disp >= 1.2 else 1 if s.disp >= 0.8 else 0) + (2 if s.bAl == 1 else 0)
                                   + (1 if fvgBig else 0) + (1 if s.ote else 0) + (1 if h1ok else 0)
                                   + (1 if s.timing else 0) + (1 if s.pw >= 0.5 else 0))
                            pen = 0
                        else:
                            pts = ((2 if s.major else 1) + (2 if s.smt else 0) + (1 if s.timing else 0)
                                   + (1 if s.disp >= 0.8 else 0) + (1 if fvgBig else 0) + (1 if s.ote else 0)
                                   + (1 if h1ok else 0) + (1 if po3ok else 0))
                            pen = 0 if s.bAl == 1 else 1 if s.bAl == 0 else 2
                        s.grade = grade_of(pts - pen - (1 if s.lqN > 0 else 0))
                        cG = cat_of(s.grade, s.bAl, s.model)
                        if not accept_cat(cG):
                            s.skip = "cette note perd ici" if (minQ == AUTO and gN[cG] >= autoMin) else "note trop faible"
                        elif g.get("trendFilter") and P.dTrend[i] != d:
                            s.skip = "contre la tendance du jour"
                        elif g.get("btcFilter") and P.xTrend[i] != d:
                            s.skip = "contre la tendance de BTC"
                        elif g.get("stopMaxATR") and rk > g["stopMaxATR"] * atrV:
                            s.skip = "stop trop loin"
                        elif not bothWays and s.bAl != 1:
                            s.skip = "pas dans le sens du biais"
                        elif cleanOnly and s.lqN > 0:
                            s.skip = "stops côté stop"
                        elif kBlk:
                            s.skip = "week-end" if (skipWE and kWE) else "annonces"
                        elif tradesToday >= maxTrades:
                            s.skip = "quota du jour"
                        elif accBusy:
                            s.skip = "un autre trade passe avant"
                        else:
                            s.skip = ""
                        s.acc = s.skip == ""
                        s.oBar = i
                        s.oTime = t5
                        s.st = 3
                        if g.get("entryMode") == "market":
                            # Test 1 h : entrée au marché à la clôture de la vraie cassure, pas d'ordre dans la FVG
                            s.fillPx = c5
                            s.best = c5
                            s.tBar = i
                            s.tTime = t5
                            s.tStop = s.stp
                            s.be = s.beArm = s.hit1 = s.hit2 = False
                            s.rem = 1.0
                            s.rAcc = s.pAcc = 0.0
                            s.st = 4
                            if s.acc:
                                tradesToday += 1
                        s.x = (int(po3ok), int(h1ok), sess_of(P, i), int(P.phDir[i]), P.phER[i], P.volR[i])
                        if s.acc:
                            accBusy = True
                            orders.append(t5)
                    else:
                        s.st = 9
                elif s.out >= breakN or i - s.bar0 > confirmBars or (needFvg and s.cnt >= breakN + 3):
                    s.st = 9
            elif s.st == 1:
                if (h5 > s.ext) if d == -1 else (l5 < s.ext):
                    s.ext = h5 if d == -1 else l5
                s.dExt = min(s.dExt, l5) if d == -1 else max(s.dExt, h5)
                s.disp = max(s.disp, (c5 - o5) * d / atrV)
                if (c5 < s.lvl) if d == -1 else (c5 > s.lvl):
                    s.st = 2
                    s.out = 0
                else:
                    s.out += 1
                    if s.out >= breakN or i - s.bar0 > reclaimBars:
                        s.st = 9
            if killWhy and s.acc:
                cancels.append((t5, killWhy))
            # Sortie du trade : la mémoire retient le résultat de la note, pris ou observé
            if not isna(exitPx) and s.st == 4:
                r = s.rAcc + partR(d, s.fillPx, s.rsk, exitPx, s.rem)
                pct = s.pAcc + partPct(d, s.fillPx, exitPx, s.rem)
                cg = cat_of(s.grade, s.bAl, s.model)
                mem.append((i, cg, r, s.acc))
                memDirty = True
                if byTrail:
                    fin = "suivie"
                elif byTime:
                    fin = "temps"
                elif byStop:
                    fin = ("tp2_be" if s.hit2 else "tp1_be") if s.hit1 else ("be" if s.be else "stop")
                else:
                    fin = "tp_tout" if s.rem <= 0.0001 else "objectif"
                x = s.x
                trades.append([s.t0, s.oTime, s.tTime, t5, d, s.model, s.grade, s.bAl, cg, int(s.acc), s.skip,
                               s.name, s.entry, s.stp, s.tgt, s.rr, s.fillPx, exitPx, r, pct, fin, int(s.hit1),
                               int(s.hit2), s.lqN, int(s.ote), int(s.smt), int(s.timing), s.disp, int(s.major),
                               x[1], x[0], x[2], x[3], x[4], x[5], s.lqNm, s.mfe / s.rsk, s.mae / s.rsk, i - s.tBar])
                s.st = 9
        if setups:
            setups = [s for s in setups if s.st != 9]

        # Étapes 1 à 4 : nouvelle prise de liquidité (dans le sens du biais, et dans l'autre si permis)
        eb = 0 if biasBroken else dBias
        kSB, kMac = P.kSB[i], P.kMac[i]
        kWin = (winMode == "24 h/24" or (winMode == "Silver Bullet" and kSB) or (winMode == "Macros" and kMac)
                or (winMode == "Killzones" and (P.kLon[i] or P.kAm[i] or P.kPm[i])))
        if kWin and not kBlk and (bothWays or eb != 0):
            hPrev, lPrev = Hh[i - 1], L[i - 1]
            eqv = P.eq[i]
            for d in (-1, 1):
                if not (bothWays or d == eb):
                    continue
                best = NAN
                bestN = ""
                lv = bsl if d == -1 else ssl
                for j in range(5):
                    x = lv[j]
                    if not isna(x):
                        crossed = (h5 > x and hPrev <= x) if d == -1 else (l5 < x and lPrev >= x)
                        pdOk = (not usePD) or ((x >= eqv) if d == -1 else (x <= eqv))
                        po3Ok = (not usePO3) or isna(midOpen) or ((x > midOpen) if d == -1 else (x < midOpen))
                        if crossed and pdOk and po3Ok and (isna(best) or ((x > best) if d == -1 else (x < best))):
                            best = x
                            bestN = BSL_NM[j] if d == -1 else SSL_NM[j]
                smtHere = P.smtBear[i] if d == -1 else P.smtBull[i]
                known = False
                for s in setups:
                    if s.dir == d and s.lvl == best:
                        known = True
                if not isna(best) and not known and (not needSMT or smtHere):
                    if len(setups) >= maxSetups:
                        for k in range(len(setups)):
                            sx = setups[k]
                            if sx.st <= 2 or (sx.st == 3 and not sx.acc):
                                del setups[k]
                                break
                    if len(setups) < maxSetups:
                        ns = Setup()
                        ns.dir = d
                        ns.lvl = best
                        ns.name = bestN
                        ns.major = bestN not in ("dernier sommet", "dernier creux")
                        ns.timing = bool(kMac or kSB)
                        ns.disp = max(0.0, (c5 - o5) * d / atrV)
                        ns.ext = h5 if d == -1 else l5
                        ns.dExt = l5 if d == -1 else h5
                        ns.bar0 = i
                        ns.t0 = t5
                        ns.smt = bool(smtHere)
                        ns.bAl = bias_al(d, eb)
                        sth, stl = P.sth[i], P.stl[i]
                        if d == -1:
                            ns.red = stl if (not isna(stl) and stl < c5) else P.lo6[i]
                        else:
                            ns.red = sth if (not isna(sth) and sth > c5) else P.hi6[i]
                        ns.st = 2 if ((c5 < best) if d == -1 else (c5 > best)) else 1
                        ns.out = 1 if ns.st == 1 else 0
                        setups.append(ns)

        # Modèle 2 : suite de tendance (clôture au-delà du dernier sommet / creux, vraie bougie de déplacement)
        phDir = P.phDir[i]
        if useCont and kWin and not kBlk and phDir != 0 and (bothWays or phDir == eb):
            d2 = phDir
            brk = P.sth[i] if d2 == 1 else P.stl[i]
            bd = (c5 - o5) * d2 / atrV
            cPrev = C[i - 1]
            lo6, hi6 = P.lo6[i], P.hi6[i]
            bos = (not isna(brk) and not isna(lo6) and not isna(hi6)
                   and ((c5 > brk and cPrev <= brk) if d2 == 1 else (c5 < brk and cPrev >= brk)))
            if bos and bd >= 0.6:
                known2 = False
                for s in setups:
                    if s.dir == d2 and s.lvl == brk:
                        known2 = True
                if not known2:
                    if len(setups) >= maxSetups:
                        for k in range(len(setups)):
                            sx = setups[k]
                            if sx.st <= 2 or (sx.st == 3 and not sx.acc):
                                del setups[k]
                                break
                    if len(setups) < maxSetups:
                        ns = Setup()
                        ns.model = 1
                        ns.pw = P.phER[i]
                        ns.dir = d2
                        ns.lvl = brk
                        ns.red = brk
                        ns.name = "cassure de structure"
                        ns.major = False
                        ns.timing = bool(kMac or kSB)
                        ns.disp = bd
                        ns.ext = min(lo6, l5) if d2 == 1 else max(hi6, h5)
                        ns.dExt = h5 if d2 == 1 else l5
                        ns.bar0 = i - 1
                        ns.t0 = t5 - M5
                        ns.smt = False
                        ns.bAl = bias_al(d2, eb)
                        ns.st = 2
                        ns.cnt = 1
                        ns.out = 0
                        if fvgBull if d2 == 1 else fvgBear:
                            ns.fTop = l5 if d2 == 1 else L2
                            ns.fBot = H2 if d2 == 1 else h5
                            ns.fOk = True
                        setups.append(ns)
    return dict(trades=trades, cancels=cancels, orders=orders)


# ═══════════════ Bilan ═══════════════
FAMILLE = ("avec biais", "sans/contre", "suite")
NOTES = ("A+", "A", "B", "C")
SESS = (("LON", "Londres"), ("AM", "NY matin"), ("PM", "NY après-midi"), ("ASIE", "Asie"), ("HORS", "Autres heures"))
FINS = (("stop", "Stop touché"), ("be", "Stop à l'entrée"), ("tp1_be", "TP1 puis entrée"),
        ("tp2_be", "TP1+TP2 puis entrée"), ("objectif", "Objectif"), ("temps", "Temps écoulé"), ("tp_tout", "TP1+TP2"),
        ("suivie", "Sortie suivie"))
I_T0, I_TO, I_TE, I_TX, I_DIR, I_MOD, I_NOTE, I_AL, I_CAT, I_ACC, I_SKIP = range(11)
I_R, I_FIN, I_SESS, I_PHASE, I_VOL = 18, 20, 31, 32, 34


def cat_name(c):
    return ("Suite " + NOTES[c % 4]) if c >= 8 else (NOTES[c % 4] + " " + FAMILLE[c // 4])


def stats(rows):
    n = len(rows)
    if n == 0:
        return dict(n=0)
    R = [r[I_R] for r in rows]
    w = sum(1 for x in R if x > 0)
    tot = sum(R)
    gp = sum(x for x in R if x > 0)
    gl = -sum(x for x in R if x < 0)
    st = mx = 0
    eqv = pk = dd = 0.0
    for x in R:
        st = st + 1 if x < 0 else 0
        mx = max(mx, st)
        eqv += x
        pk = max(pk, eqv)
        dd = max(dd, pk - eqv)
    return dict(n=n, gagnes=w / n, R_moy=tot / n, R_tot=tot, pf=(gp / gl if gl > 0 else None), serie=mx, creux=dd)


def group(rows, keyf, keys=None):
    out = {}
    for r in rows:
        out.setdefault(keyf(r), []).append(r)
    ks = keys if keys is not None else sorted(out)
    return [(k, stats(out[k])) for k in ks if k in out]


def phase_of(r):
    ph = r[I_PHASE]
    return "range" if ph == 0 else "avec la tendance" if ph == r[I_DIR] else "contre la tendance"


def vol_of(r):
    v = r[I_VOL]
    return "?" if isna(v) else "calme" if v <= 0.7 else "agité" if v >= 1.4 else "normal"


def summarize(out, t_start):
    rows = sorted((r for r in out["trades"] if r[I_TO] >= t_start), key=lambda r: (r[I_TX], r[I_TO]))
    acc = [r for r in rows if r[I_ACC]]
    canc = {}
    for t, why in out["cancels"]:
        if t >= t_start:
            canc[why] = canc.get(why, 0) + 1
    res = dict(
        stats=stats(acc),
        ordres_donnes=sum(1 for t in out["orders"] if t >= t_start),
        annules=canc,
        par_modele=group(acc, lambda r: "suite" if r[I_MOD] == 1 else "retournement"),
        par_note=[(cat_name(k), s) for k, s in group(acc, lambda r: r[I_CAT])],
        par_session=[(dict(SESS)[k], s) for k, s in group(acc, lambda r: r[I_SESS], [k for k, _ in SESS])],
        par_sens=group(acc, lambda r: "achat" if r[I_DIR] == 1 else "vente"),
        par_phase=group(acc, phase_of),
        par_vol=group(acc, vol_of),
        par_fin=[(dict(FINS)[k], s) for k, s in group(acc, lambda r: r[I_FIN], [k for k, _ in FINS])],
        tous_par_note=[(cat_name(k), s) for k, s in group(rows, lambda r: r[I_CAT])],
        tous=stats(rows),
    )
    return res, acc, rows


def fr(x, d=1, plus=False):
    if x is None or isna(x):
        return "—"
    s = ("%+.*f" if plus else "%.*f") % (d, x)
    sign = ""
    if s[0] in "+-":
        sign, s = s[0], s[1:]
    ent, _, dc = s.partition(".")
    grp = []
    while len(ent) > 3:
        grp.insert(0, ent[-3:])
        ent = ent[:-3]
    grp.insert(0, ent)
    return sign + " ".join(grp) + ("," + dc if dc else "")


def line_stats(s, risk):
    if not s or s.get("n", 0) == 0:
        return ["  aucun trade"]
    pf = s["pf"]
    return [
        "  %d trades · %s %% gagnés" % (s["n"], fr(100 * s["gagnes"], 0)),
        "  %s R par trade · total %s R" % (fr(s["R_moy"], 2, True), fr(s["R_tot"], 1, True)),
        "  = %s $ · facteur de profit %s" % (fr(s["R_tot"] * risk, 0, True), fr(pf, 2) if pf is not None else "∞"),
        "  Pire série : %d pertes · creux %s R" % (s["serie"], fr(-s["creux"], 1)),
    ]


def table(items, width=16):
    out = []
    for name, s in items:
        if s.get("n", 0) == 0:
            continue
        out.append("  %-*s %4d tr %3s %% %s R" % (width, name[:width], s["n"], fr(100 * s["gagnes"], 0),
                                                 fr(s["R_moy"], 2, True)))
    return out


def plot_equity(sym, curves, path):
    try:
        import matplotlib
        if not IN_PYTHONISTA:
            matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except Exception:
        return False
    colors = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac")
    fig, ax = plt.subplots(figsize=(6.4, 4.4), dpi=110)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for k, (label, rows) in enumerate(curves):
        if not rows:
            continue
        xs, ys, acc = [], [], 0.0
        for r in rows:
            acc += r[I_R]
            xs.append(datetime.fromtimestamp(r[I_TX] / 1000.0, timezone.utc))
            ys.append(acc)
        ax.plot(xs, ys, color=colors[k % 5], lw=2, label=label)
        ax.annotate("%s R" % fr(ys[-1], 0, True), (xs[-1], ys[-1]), xytext=(4, 0), textcoords="offset points",
                    fontsize=7, color="#333333", va="center")
    ax.axhline(0, color="#999999", lw=0.8)
    ax.grid(axis="y", color="#e6e6e6", lw=0.6)
    ax.set_title("%s : gains cumulés (en R, frais compris)" % sym, fontsize=9, color="#191919")
    ax.set_ylabel("R", fontsize=8, color="#666666")
    ax.tick_params(labelsize=7, colors="#666666")
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=7))
    span = max((r[I_TX] for _, rows in curves for r in rows), default=0) - min((r[I_TX] for _, rows in curves for r in rows), default=0)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%y" if span > 300 * DAY else "%d/%m"))
    ax.legend(fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=2)
    fig.subplots_adjust(left=0.09, right=0.89, top=0.92, bottom=0.22)
    fig.savefig(path)
    if IN_PYTHONISTA:
        plt.show()
    plt.close(fig)
    return True


def rnd(v, d=6):
    if isinstance(v, float):
        if isna(v):
            return None
        return round(v, d)
    return v


def compact(rows):
    return [[rnd(v, 6) for v in r] for r in rows]


# ═══════════════ GitHub : jeton (trousseau Pythonista), mise à jour, envoi ═══════════════
def ask_token(text):
    # Fenêtre de Pythonista ; le token va dans le trousseau. Annuler = rien ne change.
    try:
        import console as _c
        tok = _c.password_alert("Token GitHub", text)
    except KeyboardInterrupt:
        return None
    except Exception:
        try:
            tok = input("Token GitHub (Entrée pour passer) : ")
        except Exception:
            return None
    tok = (tok or "").strip()
    if tok:
        try:
            import keychain
            keychain.set_password("ict_backtest", "github", tok)
        except ImportError:
            pass
    return tok or None


def get_token(ask):
    try:
        import keychain
    except ImportError:
        return os.environ.get("ICT_GH_TOKEN")
    tok = keychain.get_password("ict_backtest", "github")
    if tok or not ask:
        return tok
    return ask_token("Colle ton token (il reste dans le trousseau de Pythonista). Annule pour ne rien envoyer.")


def forget_token():
    try:
        import keychain
        keychain.delete_password("ict_backtest", "github")
    except Exception:
        pass


def gh_headers(token, accept="application/vnd.github+json"):
    h = {"Accept": accept, "User-Agent": "ict-backtest", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = "Bearer " + token
    return h


def self_update(token):
    if os.environ.get("ICT_NO_UPDATE") == "1":
        return False
    me = globals().get("__file__")
    if not me or not os.path.isfile(me):
        return False
    try:
        import requests
    except ImportError:
        return False
    src = None
    try:
        r = requests.get(API + GH_DIR + "/ict_backtest.py", params={"ref": GH_BRANCH}, timeout=15,
                         headers=gh_headers(token, "application/vnd.github.raw"))
        if r.status_code == 200:
            src = r.content.decode("utf-8")
    except Exception:
        pass
    if src is None:
        try:
            r = requests.get(RAW_URL, params={"t": str(int(time.time()))}, timeout=15)
            if r.status_code == 200:
                src = r.content.decode("utf-8")
        except Exception:
            pass
    if not src or "VERSION = " not in src:
        say("(mise à jour : GitHub injoignable, je garde cette version)")
        return False
    try:
        with open(me, encoding="utf-8") as f:
            cur = f.read()
    except Exception:
        cur = ""
    if src.replace("\r\n", "\n") == cur.replace("\r\n", "\n"):
        return False
    try:
        compile(src, me, "exec")
    except SyntaxError:
        say("(mise à jour ignorée : fichier reçu incomplet)")
        return False
    with open(me, "w", encoding="utf-8") as f:
        f.write(src)
    m = re.search(r'^VERSION = "([^"]+)"', src, re.M)
    say("🔄 Nouvelle version installée (%s). Je relance…\n" % (m.group(1) if m else "?"))
    os.environ["ICT_NO_UPDATE"] = "1"
    try:
        runpy.run_path(me, run_name="__main__")
    finally:
        os.environ.pop("ICT_NO_UPDATE", None)
    return True


def _gh_msg(r):
    try:
        return str(r.json().get("message", ""))[:120]
    except Exception:
        return r.text[:120] if hasattr(r, "text") else ""


# Où écrire : ErrorFlowGuard si le token est celui de KerTec, sinon un dépôt public du compte du token
TARGET = {"owner": GH_OWNER, "repo": GH_REPO, "branch": GH_BRANCH, "login": "", "scopes": None}
OWN_REPO = "ict-backtest-resultats"
_STATE = {"asked": False, "refused": False, "told": False}
TOKEN_URL = "github.com/settings/tokens/new?scopes=public_repo&description=ict-backtest"


def setup_target(token):
    # Demande à GitHub à qui appartient le token, et choisit le dépôt où écrire. Renvoie (ok, raison).
    import requests
    r = requests.get("https://api.github.com/user", headers=gh_headers(token), timeout=20)
    if r.status_code != 200:
        return False, "%d : %s" % (r.status_code, _gh_msg(r))
    login = r.json().get("login") or ""
    TARGET["login"] = login
    TARGET["scopes"] = r.headers.get("X-OAuth-Scopes")
    if login.lower() == GH_OWNER.lower():
        TARGET.update(owner=GH_OWNER, repo=GH_REPO, branch=GH_BRANCH)
        return True, ""
    base = "https://api.github.com/repos/%s/%s" % (login, OWN_REPO)
    r = requests.get(base, headers=gh_headers(token), timeout=20)
    if r.status_code == 404:
        r = requests.post("https://api.github.com/user/repos", headers=gh_headers(token), timeout=30,
                          json={"name": OWN_REPO, "private": False, "auto_init": True,
                                "description": "Bilans du backtest ICT à la lettre (Pythonista)"})
        if r.status_code not in (200, 201):
            return False, "création de %s/%s refusée (%d : %s)" % (login, OWN_REPO, r.status_code, _gh_msg(r))
        time.sleep(2)
    elif r.status_code != 200:
        return False, "%s/%s : %d : %s" % (login, OWN_REPO, r.status_code, _gh_msg(r))
    try:
        branch = r.json().get("default_branch") or "main"
    except Exception:
        branch = "main"
    TARGET.update(owner=login, repo=OWN_REPO, branch=branch)
    say("ℹ️ Ton token est sur le compte GitHub « %s », pas sur %s." % (login, GH_OWNER))
    say("   J'envoie les bilans dans github.com/%s/%s." % (login, OWN_REPO))
    return True, ""


def gh_put(token, path, blob, msg):
    # Renvoie (code HTTP, message de GitHub)
    import requests
    url = "https://api.github.com/repos/%s/%s/contents/%s" % (TARGET["owner"], TARGET["repo"], path)
    code, text = 0, ""
    for attempt in range(2):
        sha = None
        r = requests.get(url, params={"ref": TARGET["branch"]}, timeout=20,
                         headers=gh_headers(token, "application/vnd.github.object"))
        if r.status_code == 200:
            sha = r.json().get("sha")
        elif r.status_code in (401, 403):
            return r.status_code, _gh_msg(r)
        body = {"message": msg, "content": base64.b64encode(blob).decode("ascii"), "branch": TARGET["branch"]}
        if sha:
            body["sha"] = sha
        r = requests.put(url, json=body, timeout=90, headers=gh_headers(token))
        code, text = r.status_code, ("" if r.status_code in (200, 201) else _gh_msg(r))
        # Dépôt tout juste créé, ou deux envois qui se croisent : GitHub demande parfois quelques secondes
        if code == 409 or (code == 404 and TARGET["repo"] == OWN_REPO):
            time.sleep(3)
            continue
        break
    return code, text


def explain_token():
    if TARGET["login"]:
        say("   Ce token est celui du compte « %s »." % TARGET["login"])
    sc = TARGET["scopes"]
    if sc is None:
        say("   C'est un token « fine-grained » : prends plutôt un token classique.")
    elif "public_repo" not in sc and "repo" not in sc.replace("public_repo", ""):
        say("   La case public_repo n'est pas cochée (droits : %s)." % (sc or "aucun"))


def flush_pending(token, loc):
    # Envoie les bilans pas encore envoyés. Si GitHub refuse, demande un nouveau token (une fois par lancement).
    # Renvoie (token, nombre envoyé, tout est parti ?).
    mk = os.path.join(data_dir(), "bilans_envoyes.json")
    try:
        with open(mk) as f:
            done = set(json.load(f))
    except Exception:
        done = set()
    if not os.path.isdir(loc):
        return token, 0, True
    pending = sorted(f for f in os.listdir(loc) if f.endswith(".json") and f not in done)
    sent = 0
    i = 0
    while i < len(pending):
        fname = pending[i]
        with open(os.path.join(loc, fname), "rb") as f:
            b = f.read()
        err = None
        for attempt in range(3):
            try:
                code, msg = gh_put(token, GH_DIR + "/resultats/" + fname, b, "Bilan backtest %s" % fname[:-5])
                err = None
                break
            except Exception as e:
                err = e
                time.sleep(3 * (attempt + 1))
        if err is not None:
            say("Pas de réseau (%s) : bilan gardé sur ton iPhone, il partira au prochain lancement." % str(err)[:60])
            return token, sent, False
        if code in (200, 201):
            done.add(fname)
            with open(mk, "w") as f:
                json.dump(sorted(done), f)
            sent += 1
            i += 1
            continue
        if code in (401, 403, 404) and not _STATE["asked"]:
            _STATE["asked"] = True
            say("❌ GitHub refuse l'écriture dans %s/%s (%d : %s)." % (TARGET["owner"], TARGET["repo"], code, msg))
            explain_token()
            _STATE["told"] = True
            new = ask_token("Ce token ne peut pas écrire. Colle un NOUVEAU token (Annule pour garder l'ancien).")
            if new:
                token = new
                ok, why = setup_target(token)
                if ok:
                    continue
                say("❌ GitHub refuse aussi ce token (%s)." % why)
        gh_error(code, msg)
        _STATE["refused"] = True
        return token, sent, False
    return token, sent, True


def gh_error(code, msg):
    if code in (401, 403, 404):
        if code == 401:
            forget_token()
        if not _STATE["told"]:
            say("❌ GitHub refuse l'écriture (%d : %s)." % (code, msg))
            explain_token()
        say("   Crée un token classique (la bonne case est déjà cochée) :")
        say("   " + TOKEN_URL)
        say("   Puis relance et colle-le : j'enverrai aussi les bilans gardés ici.")
    else:
        say("❌ GitHub a répondu %s (%s) : bilan gardé sur ton iPhone." % (code, msg))


# ═══════════════ Suivi de la v8.0 : le vrai test, sur des bougies que personne n'avait vues ═══════════════
V8_DEBUT = 1796990400000  # 11/12/2026 12 h UTC : la v8.0 a été choisie avec les données d'avant


def suivi_v8(d1h):
    if not d1h:
        return
    res = {}
    for sym in TOUTES:
        D = d1h.get(sym)
        if D is None or not D["t"]:
            continue
        oth = d1h.get("ETHUSDT" if sym == "BTCUSDT" else "BTCUSDT")
        try:
            P = prelude(to_tf(D, 4 * H1), to_tf(oth, 4 * H1), drLen=6)
            res[sym] = [[r for r in engine(P, cfg)["trades"] if r[I_ACC]] for cfg in (V8, V82, V83)]
        except Exception as e:
            say("   %s : %s" % (sym, str(e)[:60]))
    if not res:
        return
    say("")
    say("📈 Suivi de la v8.3 depuis le 11/12/26 (bougies jamais vues) :")
    tot, parts = [], []
    for sym in TOUTES:
        if sym not in res:
            continue
        fw = [r[I_R] for r in res[sym][2] if r[I_TO] >= V8_DEBUT]
        tot += fw
        if fw:
            parts.append("%s %d %s" % (sym[:-4], len(fw), fr(sum(fw), 1, True)))
    for k in range(0, len(parts), 4):
        say("   " + " · ".join(parts[k:k + 4]))
    if tot:
        say("   Total : %d trades · %s R par trade · %s R" % (len(tot), fr(sum(tot) / len(tot), 2, True), fr(sum(tot), 1, True)))
    else:
        say("   Pas encore de trade fini depuis le 11/12.")
    say("🔎 Les 3 sorties sur 4 ans (frais compris) :")
    mes = [x for x in MES_CRYPTOS if x not in RECHERCHE]
    for grp, syms in (("12 premières cryptos", RECHERCHE[:12]), ("%d nouvelles cryptos" % len(RECHERCHE[12:]), RECHERCHE[12:]),
                      ("tes cryptos (" + " ".join(x[:-4] for x in mes) + ")", mes)):
        syms = [x for x in syms if x in res]
        if not syms:
            continue
        for k, name in ((0, "v8.0 fixe"), (1, "v8.2 suiveur"), (2, "v8.3 stop 1 ATR")):
            R = [r[I_R] for x in syms for r in res[x][k]]
            win = sum(1 for x in syms if sum(r[I_R] for r in res[x][k]) > 0)
            if R:
                say("   %s · %s : %d trades · %s R/trade · total %s R · %d/%d cryptos gagnantes" % (
                    grp, name, len(R), fr(sum(R) / len(R), 2, True), fr(sum(R), 0, True), win, len(syms)))


def send_console():
    # Le texte de la console, pour que Claude le lise sans copier-coller
    tok, stamp = RUN["token"], RUN["stamp"]
    if not tok or not stamp or _STATE["refused"]:
        return
    blob = ("\n".join(CONSOLE) + "\n").encode("utf-8")
    for attempt in range(3):
        try:
            code, msg = gh_put(tok, GH_DIR + "/console/" + stamp + "_v" + VERSION + ".txt", blob, "Console " + stamp)
            if code in (200, 201):
                return
        except Exception:
            pass
        time.sleep(3)


# ═══════════════ Lancement ═══════════════
def to_tf(D, ms):
    # Bougies de ms millisecondes (1 h, 4 h…) à partir des bougies de 5 min
    if D is None:
        return None
    T, O, Hh, L, C = [], [], [], [], []
    for t, o, h, lo, c in zip(D["t"], D["o"], D["h"], D["l"], D["c"]):
        b = t - t % ms
        if T and T[-1] == b:
            if h > Hh[-1]:
                Hh[-1] = h
            if lo < L[-1]:
                L[-1] = lo
            C[-1] = c
        else:
            T.append(b)
            O.append(o)
            Hh.append(h)
            L.append(lo)
            C.append(c)
    return dict(sym=D["sym"], dec=D["dec"], t=T, o=O, h=Hh, l=L, c=C)


def run(data, t_start, risk, only=None):
    results, accs, alls = {}, {}, {}
    for sym in SYMBOLES:
        if sym not in data or not data[sym]["t"]:
            continue
        other = "ETHUSDT" if sym == "BTCUSDT" else "BTCUSDT"
        t1 = time.time()
        results[sym], accs[sym], alls[sym] = {}, {}, {}
        preludes = {}
        for key, label, tf, cfg in REGLAGES:
            if only and key not in only:
                continue
            if tf not in preludes:
                if tf == 5:
                    preludes[tf] = prelude(data[sym], data.get(other))
                else:
                    ms = tf * 60000
                    preludes[tf] = prelude(to_tf(data[sym], ms), to_tf(data.get(other), ms), drLen=max(2, DAY // ms))
            out = engine(preludes[tf], cfg)
            res, acc, rows = summarize(out, t_start)
            res["nom"] = label
            results[sym][key] = res
            accs[sym][key] = acc
            alls[sym][key] = rows
        say("   %s rejoué en %s s" % (sym, fr(time.time() - t1, 1)))
    return results, accs, alls


def report(results, data, t_start, risk):
    L = []
    for si, sym in enumerate(results):
        D = data[sym]
        k0 = bisect_left(D["t"], t_start)
        L.append("")
        L.append("━━ %s · %s → %s ━━" % (sym, paris(D["t"][k0], "%d/%m/%y"), paris(D["t"][-1], "%d/%m/%y")))
        for key, res in results[sym].items():
            L.append("▶ " + res["nom"])
            L.extend(line_stats(res["stats"], risk))
            if si > 0:
                continue
            pm = dict(res["par_modele"])
            parts = []
            for nm, lab in (("retournement", "Retournement"), ("suite", "Suite")):
                s = pm.get(nm)
                if s and s.get("n"):
                    parts.append("%s %d tr %s R" % (lab, s["n"], fr(s["R_moy"], 2, True)))
            if parts:
                L.append("  " + " · ".join(parts))
        if si > 0:
            continue
        main = results[sym].get("v83") or next(iter(results[sym].values()))
        L.append("")
        L.append("Chaque note (tous les setups simulés, %s) :" % main["nom"].split(" :")[0])
        L.extend(table(main["tous_par_note"]))
        L.append("")
        L.append("Par heure (%s) :" % main["nom"].split(" (")[0])
        L.extend(table(main["par_session"]))
        L.append("Le marché au moment de l'ordre :")
        L.extend(table(main["par_phase"] + main["par_vol"], 18))
        L.append("Comment finissent les trades :")
        for name, s in main["par_fin"]:
            L.append("  %-20s %4d tr %s R" % (name, s["n"], fr(s["R_moy"], 2, True)))
    return L


def _main():
    t_run = time.time()
    local = "--local" in sys.argv
    say("══ ICT à la lettre v%s · backtest %s ══" % (PINE, VERSION))
    upload = not local and ENVOYER and os.environ.get("ICT_NO_UPLOAD") != "1"
    # Le token n'est demandé qu'une fois (il reste ensuite dans le trousseau de Pythonista)
    token = get_token(upload) if not local else None
    RUN["token"] = token if upload else None
    if not local and self_update(token):
        RUN["token"] = None
        return
    # Des bilans d'avant pas encore partis ? On les envoie d'abord : si le token ne marche pas, on le sait tout de suite
    if upload and token:
        try:
            ok, why = setup_target(token)
        except Exception as e:
            ok, why = False, "pas de réseau : %s" % str(e)[:60]
        if not ok and why.startswith(("401", "403", "404")):
            _STATE["asked"] = True
            say("❌ GitHub refuse ce token (%s)." % why)
            new = ask_token("GitHub refuse ce token. Colle un NOUVEAU token (Annule pour ne rien envoyer).")
            if new:
                token = new
                RUN["token"] = token
                ok, why = setup_target(token)
        if ok:
            loc0 = os.path.join(data_dir(), "resultats")
            token, n0, ok0 = flush_pending(token, loc0)
            RUN["token"] = token
            if n0:
                say("📤 %d bilan%s d'avant envoyé%s." % (n0, "s" if n0 > 1 else "", "s" if n0 > 1 else ""))
        else:
            _STATE["refused"] = True
            say("❌ Pas d'envoi possible (%s)." % why)
            say("   Crée un token classique : " + TOKEN_URL)
    now = int(time.time() * 1000) // M5 * M5
    if local:
        os.environ["ICT_HOME"] = sys.argv[sys.argv.index("--local") + 1]
    data = {}
    syms = list(SYMBOLES)
    for s in ("BTCUSDT", "ETHUSDT"):
        if s not in syms:
            syms.append(s)
    for sym in syms:
        try:
            if local:
                with open(os.path.join(data_dir(), sym + "_5m.csv.gz"), "rb") as f:
                    data[sym] = dec_csvgz(f.read())
            else:
                data[sym] = load_symbol(sym, now - (JOURS + CHAUFFE) * DAY, now)
        except Exception as e:
            say("⚠️ %s : %s" % (sym, e))
    if local and data:
        now = max(D["t"][-1] for D in data.values() if D["t"]) + M5
    t_start = now - JOURS * DAY
    risk = CAPITAL * RISQUE_PCT / 100
    say("⚙️ Je rejoue le script bougie par bougie…")
    results, accs, alls = run(data, t_start, risk)
    if not results:
        say("Rien à tester (pas de bougies).")
        return
    say("Risque : %s %% de %s $ = %s $ par trade" % (fr(RISQUE_PCT, 1), fr(CAPITAL, 0), fr(risk, 2)))
    for ln in report(results, data, t_start, risk):
        say(ln)
    sym0 = next(iter(results))
    png = os.path.join(data_dir(), "courbe_%s.png" % sym0)
    curves = [(results[sym0][k]["nom"], accs[sym0][k]) for k in results[sym0]]
    if os.environ.get("ICT_NO_PLOT") != "1":
        plot_equity(sym0, curves, png)
    # Le fichier pour Claude
    stamp = datetime.now(timezone.utc)
    RUN["stamp"] = stamp.strftime("%Y-%m-%d_%H%M%S")
    payload = dict(
        script="ict_backtest", version=VERSION, pine=PINE, lance_le=stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        appareil=sys.platform, python=sys.version.split()[0],
        reglages=dict(SYMBOLES=SYMBOLES, JOURS=JOURS, CAPITAL=CAPITAL, RISQUE_PCT=RISQUE_PCT, CHAUFFE=CHAUFFE),
        donnees={s: dict(de=D["t"][0], a=D["t"][-1], bougies=len(D["t"]), dec=D["dec"]) for s, D in data.items() if D["t"]},
        debut_stats=t_start, colonnes=COLS,
        resultats={s: {k: {kk: vv for kk, vv in v.items()} for k, v in r.items()} for s, r in results.items()},
        trades={sym0: {k: compact(v) for k, v in accs[sym0].items()}},
        duree_s=round(time.time() - t_run, 1),
    )
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    name = stamp.strftime("%Y-%m-%d_%H%M%S") + "_v" + VERSION + ".json"
    loc = os.path.join(data_dir(), "resultats")
    if not os.path.isdir(loc):
        os.makedirs(loc)
    with open(os.path.join(loc, name), "wb") as f:
        f.write(blob)
    if not upload:
        say("\nBilan gardé ici : %s" % os.path.join(loc, name))
        return
    if not token:
        say("\nPas de token : bilan gardé sur ton iPhone (%s)." % name)
        return
    if _STATE["refused"]:
        say("\nBilan gardé sur ton iPhone : il partira quand le token marchera.")
        return
    say("\n📤 Envoi du bilan à Claude…")
    token, n1, ok1 = flush_pending(token, loc)
    RUN["token"] = token
    if not ok1:
        return
    where = "" if TARGET["repo"] == GH_REPO else " sur github.com/%s/%s" % (TARGET["owner"], TARGET["repo"])
    say("✅ Envoyé%s%s. Dis à Claude « c'est lancé »." % (" (%d bilans)" % n1 if n1 > 1 else "", where))
    # Les bougies, pour que Claude teste ses améliorations sur les mêmes données : un fichier par semestre,
    # renvoyé seulement s'il a changé
    import hashlib
    mk = os.path.join(data_dir(), "envoi_bougies.json")
    try:
        with open(mk) as f:
            sent = json.load(f)
    except Exception:
        sent = {}
    for sym, D in data.items():
        if not isinstance(sent.get(sym), dict):
            sent[sym] = {}
        for key, a, b in half_years(D["t"]):
            blob2 = enc_csvgz(sym, D["dec"], D["t"][a:b], D["o"][a:b], D["h"][a:b], D["l"][a:b], D["c"][a:b])
            hsh = hashlib.sha1(gzip.decompress(blob2)).hexdigest()
            if sent[sym].get(key) == hsh:
                continue
            try:
                code2, msg2 = gh_put(token, GH_DIR + "/donnees/%s_5m_%s.csv.gz" % (sym, key), blob2, "Bougies %s %s" % (sym, key))
            except Exception as e:
                say("   bougies %s %s : %s" % (sym, key, str(e)[:60]))
                break
            if code2 in (200, 201):
                sent[sym][key] = hsh
                say("   bougies %s %s envoyées (%d ko)" % (sym, key, len(blob2) // 1024))
            else:
                say("   bougies %s %s : GitHub a répondu %s (%s)" % (sym, key, code2, msg2))
                break
        with open(mk, "w") as f:
            json.dump(sent, f)
    d1h = None
    try:
        d1h = research_data(token)
    except Exception as e:
        say("   recherche : %s" % str(e)[:80])
    try:
        suivi_v8(d1h)
    except Exception as e:
        say("   suivi : %s" % str(e)[:80])
    say("Fait en %s s." % fr(time.time() - t_run, 0))


def main():
    try:
        _main()
    except Exception:
        import traceback
        say("❌ Erreur du script :")
        for ln in traceback.format_exc().rstrip().split("\n")[-8:]:
            say("   " + ln)
    finally:
        if RUN["stamp"] is None:
            RUN["stamp"] = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
        send_console()


if __name__ == "__main__":
    main()
