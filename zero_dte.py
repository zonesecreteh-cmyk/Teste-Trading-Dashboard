#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zero_dte.py — niveaux 0DTE (options qui expirent aujourd'hui) pour l'indicateur Ninja ProjetElectronGamma.
Ajouté le 24/12/2026 (Projet Electron, NJ-325). Ne modifie pas flow_engine : réutilise sa lecture de la
chaîne d'options, garde seulement l'échéance du jour (heure de New York, séries PM : SPXW, NDXP) et écrit
snapshots/{SYM}_0dte_{AAAA-MM-JJ}.json :
  - spot, heure, échéance ;
  - les options près du prix (type, prix d'exercice, contrats ouverts, volatilité) : l'indicateur Ninja
    recalcule avec elles le gamma en direct, au prix du moment et au temps qui reste ;
  - les niveaux calculés ici à l'heure du relevé (call wall, put wall, bascule), pour contrôle.
Même convention de signe que flow_engine (dealers longs calls, courts puts : standard SpotGamma).

Usage : py zero_dte.py            (SPX et NDX)
        py zero_dte.py SPX
"""
import sys, json, os, math, datetime as dt
from zoneinfo import ZoneInfo
import flow_engine as fe

NY = ZoneInfo("America/New_York")
BAND = 0.05                       # options gardées : ±5 % autour du prix
T_MIN = 1.0 / (365.25 * 24)       # plancher : 1 heure (sous ce seuil, le gamma explose)
PM_ROOTS = {"SPX": "SPXW", "NDX": "NDXP"}
OUT = os.path.join(fe.BASE_DIR, "snapshots")


def gamma(S, K, T, iv):
    T = max(T, T_MIN)
    s = iv * math.sqrt(T)
    d1 = (math.log(S / K) + 0.5 * iv * iv * T) / s
    return math.exp(-0.5 * d1 * d1) / (math.sqrt(2 * math.pi) * S * s)


def exposure(opts, S, T):
    """GEX par prix d'exercice (millions de $ par 1 % de mouvement) et total."""
    by = {}
    for typ, K, oi, iv in opts:
        sign = fe.SIGN_CALL if typ == "C" else fe.SIGN_PUT
        g = sign * gamma(S, K, T, iv) * oi * 100.0 * S * S * 0.01 / 1e6
        by[K] = by.get(K, 0.0) + g
    return by, sum(by.values())


def flip(opts, S, T, span=0.03, steps=241):
    """Prix où le gamma total change de signe ; le passage le plus proche du prix actuel."""
    best, prev = None, None
    for i in range(steps):
        p = S * (1 - span) + i * (2 * span * S) / (steps - 1)
        g = exposure(opts, p, T)[1]
        if prev is not None and (g >= 0) != (prev[1] >= 0):
            z = prev[0] + (p - prev[0]) * prev[1] / (prev[1] - g)
            if best is None or abs(z - S) < abs(best - S):
                best = z
        prev = (p, g)
    return round(best, 2) if best is not None else None


def run(sym):
    cfg = fe.ASSETS[sym]
    d = fe._fetch_cboe_json(f"https://cdn.cboe.com/api/global/delayed_quotes/options/{cfg['cboe']}.json")["data"]
    S = float(d["current_price"])
    now = dt.datetime.now(dt.timezone.utc)
    root = PM_ROOTS[sym]
    chain = {}
    for o in d["options"]:
        m = fe.OCC.search(o["option"])
        if not m or m.group(1) != root:
            continue
        _, yymmdd, cp, k8 = m.groups()
        day = dt.datetime.strptime(yymmdd, "%y%m%d").date()
        exp = dt.datetime(day.year, day.month, day.day, 16, 0, tzinfo=NY).astimezone(dt.timezone.utc)
        if exp <= now:
            continue
        chain.setdefault(exp, []).append((cp, int(k8) / 1000.0, o))
    if not chain:
        raise RuntimeError(f"{sym} : aucune échéance trouvée")
    exp = min(chain)                                   # échéance du jour (ou la prochaine après 16 h NY)
    opts = []
    for cp, K, o in chain[exp]:
        oi, iv = o.get("open_interest") or 0.0, o.get("iv")
        if not oi or iv is None or iv <= 0 or abs(K - S) > BAND * S:
            continue
        iv = float(iv) / (100.0 if float(iv) > 3 else 1.0)
        opts.append((cp, K, float(oi), round(iv, 5)))
    T = (exp - now).total_seconds() / (365.25 * 86400)
    by, total = exposure(opts, S, T)
    pos = [(k, v) for k, v in by.items() if v > 0]
    neg = [(k, v) for k, v in by.items() if v < 0]
    snap = {
        "asset": sym, "spot": S, "timestamp": now.isoformat(timespec="seconds"),
        "expiry": exp.isoformat(timespec="seconds"), "sign_call": fe.SIGN_CALL, "sign_put": fe.SIGN_PUT,
        "levels": {
            "call_wall": max(pos, key=lambda kv: kv[1])[0] if pos else None,
            "put_wall": min(neg, key=lambda kv: kv[1])[0] if neg else None,
            "flip": flip(opts, S, T), "gex_total_musd": round(total, 1),
        },
        "n_options": len(opts),
        "options": [list(x) for x in sorted(opts, key=lambda x: (x[1], x[0]))],
    }
    os.makedirs(OUT, exist_ok=True)
    name = os.path.join(OUT, f"{sym}_0dte_{now.astimezone(NY).date().isoformat()}.json")
    tmp = name + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False)
    os.replace(tmp, name)
    lv = snap["levels"]
    print(f"{sym} 0DTE {exp.astimezone(NY):%d/%m %H:%M} NY : spot {S}, {len(opts)} options, "
          f"call wall {lv['call_wall']}, put wall {lv['put_wall']}, bascule {lv['flip']}, gamma {lv['gex_total_musd']} M$")


if __name__ == "__main__":
    for s in (sys.argv[1:] or ["SPX", "NDX"]):
        try:
            run(s.upper())
        except Exception as e:
            print(f"{s} : échec — {e}")
