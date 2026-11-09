"""
Klick-Spitzen durch Bots in der Search Console erkennen (Lernschleife KW46).

Seit dem 31.10.2026 zeigen viele Properties ploetzliche, steile Klick-Spitzen
(2- bis 6,5-fach), waehrend Einblendungen und Positionen flach bleiben. Ursache
ist automatisierter Abruf der Google-Klick-Links (Bots/Agenten) oder ein
Zaehlfehler bei Google, jedenfalls kein menschlicher Besuch. Quelle:
https://www.searchenginejournal.com/november-click-spikes-in-google-search-console-are-bot-traffic-how-to-filter-your-reports/595834/

Regel: Ein Tag ab ``SPITZEN_AB`` ist eine Spitze, wenn die Klicks mindestens
``FAKTOR`` mal so hoch sind wie der Normalwert (Median der uebrigen Tage) und
mindestens ``MIN_MEHR_KLICKS`` darueber liegen, die Einblendungen aber nicht
mitwachsen (hoechstens ``IMPRESSIONEN_FLACH`` mal Normalwert). Echtes Wachstum
bringt mehr Einblendungen mit, eine Bot-Spitze nicht.

Spitzen werden nur gekennzeichnet und fuer Vergleiche herausgerechnet, die
Rohdaten bleiben unveraendert.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Sequence

SPITZEN_AB = date(2026, 10, 31)
FAKTOR = 2.0
MIN_MEHR_KLICKS = 10
IMPRESSIONEN_FLACH = 1.5
MIN_VERGLEICHSTAGE = 5


def _median(werte: Sequence[float]) -> float:
    s = sorted(werte)
    m = len(s) // 2
    return float(s[m]) if len(s) % 2 else (s[m - 1] + s[m]) / 2


def spitzen_finden(reihe: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Tage mit Bot-Spitze. ``reihe``: [{"tag": date, "klicks": n, "impressionen": n}]."""
    funde = []
    for i, t in enumerate(reihe):
        if t["tag"] < SPITZEN_AB:
            continue
        andere = [x for j, x in enumerate(reihe) if j != i]
        if len(andere) < MIN_VERGLEICHSTAGE:
            continue
        normal = _median([x["klicks"] for x in andere])
        normal_impr = _median([x["impressionen"] for x in andere])
        klicks, impr = t["klicks"], t["impressionen"]
        if klicks < max(normal * FAKTOR, normal + MIN_MEHR_KLICKS):
            continue
        if normal_impr > 0 and impr > normal_impr * IMPRESSIONEN_FLACH:
            continue  # Einblendungen wachsen mit -> echtes Interesse, keine Spitze
        funde.append(
            {
                "tag": t["tag"],
                "klicks": klicks,
                "normal": normal,
                "impressionen": impr,
                "normal_impressionen": normal_impr,
                "ueberschuss": int(round(klicks - normal)),
            }
        )
    return funde


def bereinigen(
    reihe: Sequence[Dict[str, Any]], spitzen: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Kopie der Reihe, Spitzentage auf den Normalwert gesetzt (nur fuer Vergleiche)."""
    normal = {s["tag"]: s["normal"] for s in spitzen}
    return [
        {**t, "klicks": normal[t["tag"]]} if t["tag"] in normal else dict(t)
        for t in reihe
    ]


def tage_text(spitzen: Sequence[Dict[str, Any]]) -> str:
    return ", ".join(f"{s['tag']:%d.%m.}" for s in spitzen)


def ueberschuss(spitzen: Sequence[Dict[str, Any]]) -> int:
    return sum(s["ueberschuss"] for s in spitzen)


def reihe_aus_gsc(zeilen: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """GSC-Zeilen mit Dimension ``date`` -> Tagesreihe. Unlesbare Zeilen fallen weg."""
    reihe = []
    for z in zeilen or []:
        try:
            tag = date.fromisoformat(str((z.get("keys") or [""])[0])[:10])
        except ValueError:
            continue
        reihe.append(
            {
                "tag": tag,
                "klicks": z.get("clicks", 0) or 0,
                "impressionen": z.get("impressions", 0) or 0,
            }
        )
    return sorted(reihe, key=lambda t: t["tag"])
