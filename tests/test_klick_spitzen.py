"""Bot-Klickspitzen ab 31.10.2026 (Lernschleife KW46): kennzeichnen, nicht als Wachstum zaehlen."""

from datetime import date, timedelta

import pytest

from seo_autopilot import gsc_ereignisse as g
from seo_autopilot import klick_spitzen as ks


def reihe(klicks, impressionen=None, ende=date(2026, 11, 5)):
    impressionen = impressionen or [k * 20 for k in klicks]
    n = len(klicks)
    return [
        {"tag": ende - timedelta(days=n - 1 - i), "klicks": k, "impressionen": im}
        for i, (k, im) in enumerate(zip(klicks, impressionen))
    ]


def test_spitze_bei_flachen_einblendungen_ist_bot():
    # 31.10.-02.11.: Klicks x4, Einblendungen unveraendert
    k = [20] * 10 + [80, 90, 70] + [20, 20, 20]
    im = [400] * 16
    funde = ks.spitzen_finden(reihe(k, im, ende=date(2026, 11, 5)))
    assert [f["tag"] for f in funde] == [
        date(2026, 10, 31),
        date(2026, 11, 1),
        date(2026, 11, 2),
    ]
    assert ks.ueberschuss(funde) == 60 + 70 + 50


def test_echtes_wachstum_mit_mehr_einblendungen_ist_keine_spitze():
    k = [20] * 10 + [80, 90, 70] + [20, 20, 20]
    im = [400] * 10 + [1600, 1800, 1400] + [400] * 3
    assert ks.spitzen_finden(reihe(k, im)) == []


def test_vor_dem_31_oktober_wird_nichts_gekennzeichnet():
    k = [20] * 10 + [80] + [20] * 5
    funde = ks.spitzen_finden(reihe(k, [400] * 16, ende=date(2026, 10, 20)))
    assert funde == []


def test_kleine_zahlen_sind_rauschen():
    # 1 -> 6 Klicks ist x6, aber unter MIN_MEHR_KLICKS
    assert ks.spitzen_finden(reihe([1] * 10 + [6] + [1] * 3, [50] * 14)) == []


def test_bereinigen_setzt_spitze_auf_normalwert_und_laesst_rohdaten():
    r = reihe([20] * 10 + [90] + [20] * 3, [400] * 14)
    funde = ks.spitzen_finden(r)
    sauber = ks.bereinigen(r, funde)
    assert max(t["klicks"] for t in sauber) == 20
    assert max(t["klicks"] for t in r) == 90


def test_reihe_aus_gsc_ueberspringt_unlesbare_zeilen():
    zeilen = [
        {"keys": ["2026-11-01"], "clicks": 5, "impressions": 50},
        {"keys": ["https://x.de/"], "clicks": 1, "impressions": 1},
    ]
    assert ks.reihe_aus_gsc(zeilen) == [
        {"tag": date(2026, 11, 1), "klicks": 5, "impressionen": 50}
    ]


# ---------------------------------------------------------------- Wochenvergleich


def gsc_zeilen(klicks, impressionen, ende):
    n = len(klicks)
    return [
        {
            "keys": [(ende - timedelta(days=n - 1 - i)).isoformat()],
            "clicks": k,
            "impressions": im,
        }
        for i, (k, im) in enumerate(zip(klicks, impressionen))
    ]


class NurTage:
    def __init__(self, tage):
        self.tage, self.koerper = tage, None

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.koerper = body
        return self

    def execute(self):
        return {"rows": self.tage if self.koerper["dimensions"] == ["date"] else []}


def test_woche_nach_bot_spitze_ist_kein_einbruch():
    # Woche davor mit Spitze (31.10.-02.11.), danach normal: ohne Bereinigung
    # faellt der Wochenschnitt um >40 % -> Fehlalarm "Einbruch".
    heute = date(2026, 11, 12)
    ende = date(2026, 11, 10)
    klicks = [30] * 14 + [30, 30, 30, 200, 220, 210, 30] + [30] * 7
    impressionen = [600] * len(klicks)
    tage = gsc_zeilen(klicks, impressionen, ende)
    assert tage[17]["keys"][0] == "2026-10-31"
    con = g.db_oeffnen(":memory:")
    e = g.einbruch_lauf(con, NurTage(tage), "kunde", "sc-domain:x", heute)
    arten = [x["art"] for x in e]
    assert "einbruch" not in arten
    assert arten == ["bot_spitze"]
    assert e[0]["schwere"] == g.INFO
    assert "31.10." in e[0]["details"] and "nicht als Wachstum" in e[0]["details"]
    # genau einmal melden
    assert g.einbruch_lauf(con, NurTage(tage), "kunde", "sc-domain:x", heute) == []


# ---------------------------------------------------------------- Historie


@pytest.mark.asyncio
async def test_historie_kennzeichnet_bot_spitze_im_monat(tmp_path):
    from seo_autopilot import historie as h

    class Quelle:
        async def authenticate(self):
            return True

        async def pull_range(self, prop, von, bis, dimensions=None, row_limit=5000):
            if dimensions == ["date"]:
                k = [20] * 30
                k[0], k[1] = 120, 110  # 01.11. und 02.11.
                return gsc_zeilen(k, [400] * 30, date(2026, 11, 30))
            if not dimensions:
                return [
                    {"clicks": 830, "impressions": 12000, "ctr": 0.07, "position": 8.0}
                ]
            return []

    db = str(tmp_path / "h.db")
    projekt = {
        "enabled_sources": ["gsc"],
        "source_config": {
            "gsc": {"property_url": "sc-domain:x.de", "credentials_path": "/dev/null"}
        },
    }
    erg = await h.importiere(
        db, "kunde", projekt, monate=2, heute=date(2026, 12, 10), quelle=Quelle()
    )
    assert erg.erfolgreich, erg.fehler
    spitzen = h.bot_spitzen_je_monat(db, "kunde")
    assert spitzen == {"2026-11": [("2026-11-01", 100), ("2026-11-02", 90)]}
    text = h.bericht_text(db, "kunde")
    assert "2026-11: rund 190 Klicks an 01.11., 02.11. vermutlich Bot-Verkehr" in text
