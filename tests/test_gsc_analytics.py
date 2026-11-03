"""`GSCDataSource.pull_analytics`: Zahlen so, wie Google sie selbst ausweist.

Hintergrund (02.11.2026): Die Position je Suchbegriff wurde als einfacher
Schnitt ueber Zeilen mit `query, page, device, country` gerechnet. Eine einzelne
Einblendung auf Platz 90 zaehlte so viel wie hundert auf Platz 1. Ein Begriff auf
Platz 1,3 erschien als 17,6 und loeste eine falsche Warnung "Striking distance" aus.
Ausserdem fehlten in den Summen alle anonymisierten Suchen.
"""

import pytest

from seo_autopilot.agents.keyword import KeywordAgent
from seo_autopilot.sources.base import DataSourceError
from seo_autopilot.sources.gsc import GSCDataSource

# Wie Google antwortet: je Dimension eine eigene Sicht auf dieselben Daten.
GOOGLE = {
    (): [{"clicks": 119.0, "impressions": 2227.0, "ctr": 0.05, "position": 13.4}],
    ("query",): [
        {"keys": ["camping beispielort"], "clicks": 27.0, "impressions": 321.0, "position": 1.3},
        {"keys": ["camping bodensee"], "clicks": 0.0, "impressions": 238.0, "position": 11.2},
    ],
    ("page",): [
        {"keys": ["https://example.com/"], "clicks": 100.0, "impressions": 2000.0, "position": 10.0},
        {"keys": ["https://example.com/preise/"], "clicks": 19.0, "impressions": 227.0, "position": 5.0},
    ],
    ("device",): [
        {"keys": ["MOBILE"], "clicks": 80.0, "impressions": 1200.0, "position": 10.2},
        {"keys": ["DESKTOP"], "clicks": 39.0, "impressions": 1027.0, "position": 18.7},
    ],
    ("country",): [
        {"keys": ["deu"], "clicks": 110.0, "impressions": 2000.0, "position": 12.0},
    ],
    # Die alte Abfrage: seltene Treffer auf Unterseiten verzerren den Schnitt.
    ("query", "page", "device", "country"): [
        {"keys": ["camping beispielort", "https://example.com/", "MOBILE", "deu"], "clicks": 27.0, "impressions": 319.0, "position": 1.0},
        {"keys": ["camping beispielort", "https://example.com/fr/", "DESKTOP", "che"], "clicks": 0.0, "impressions": 1.0, "position": 65.0},
        {"keys": ["camping beispielort", "https://example.com/alt/", "DESKTOP", "deu"], "clicks": 0.0, "impressions": 1.0, "position": 90.0},
    ],
}


class _Antwort:
    def __init__(self, zeilen, fehler=None):
        self.zeilen, self.fehler = zeilen, fehler

    def execute(self):
        if self.fehler:
            raise self.fehler
        return {"rows": self.zeilen} if self.zeilen else {}


class _Dienst:
    """Ersatz fuer `service.searchanalytics().query(...).execute()`."""

    def __init__(self, daten=None, fehler=None):
        self.daten, self.fehler, self.anfragen = daten or {}, fehler, []

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.anfragen.append(body)
        return _Antwort(self.daten.get(tuple(body.get("dimensions", ()))), self.fehler)


def _quelle(dienst):
    quelle = GSCDataSource("/nicht/benutzt.json")
    quelle.service, quelle.authenticated = dienst, True
    return quelle


@pytest.mark.asyncio
async def test_position_je_suchbegriff_kommt_von_google_nicht_aus_dem_zeilenschnitt():
    daten = await _quelle(_Dienst(GOOGLE)).pull_analytics("sc-domain:example.com")

    begriffe = {k["query"]: k for k in daten.top_queries}
    assert begriffe["camping beispielort"]["position"] == 1.3
    assert begriffe["camping beispielort"]["clicks"] == 27
    assert begriffe["camping beispielort"]["impressions"] == 321


@pytest.mark.asyncio
async def test_markenbegriff_auf_platz_eins_loest_keine_striking_distance_aus():
    daten = await _quelle(_Dienst(GOOGLE)).pull_analytics("sc-domain:example.com")

    funde = KeywordAgent._find_striking_distance(None, daten.top_queries)

    assert [f["keyword"] for f in funde] == ["camping bodensee"]


@pytest.mark.asyncio
async def test_chance_ohne_klicks_ausserhalb_der_top_klicks_wird_gefunden():
    begriffe = [
        {"keys": [f"marke {i}"], "clicks": 50.0 - i, "impressions": 60.0, "position": 1.2}
        for i in range(12)
    ] + [
        {"keys": ["camping bodensee"], "clicks": 0.0, "impressions": 184.0, "position": 11.6}
    ]
    daten = await _quelle(_Dienst({**GOOGLE, ("query",): begriffe})).pull_analytics(
        "sc-domain:example.com"
    )

    assert len(daten.top_queries) == 10
    assert "camping bodensee" not in {k["query"] for k in daten.top_queries}
    funde = KeywordAgent._find_striking_distance(None, daten.alle_queries)
    assert [f["keyword"] for f in funde] == ["camping bodensee"]


@pytest.mark.asyncio
async def test_summen_enthalten_anonymisierte_suchen():
    daten = await _quelle(_Dienst(GOOGLE)).pull_analytics("sc-domain:example.com")

    assert daten.total_clicks == 119
    assert daten.total_impressions == 2227
    assert daten.avg_position == 13.4
    assert daten.avg_ctr == 5.34


@pytest.mark.asyncio
async def test_seiten_geraete_und_laender_behalten_ihre_form():
    daten = await _quelle(_Dienst(GOOGLE)).pull_analytics("sc-domain:example.com")

    assert daten.top_pages[0] == {
        "page": "https://example.com/",
        "clicks": 100,
        "impressions": 2000,
    }
    assert daten.by_device["MOBILE"] == {"clicks": 80, "impressions": 1200}
    assert daten.by_country["deu"] == {"clicks": 110, "impressions": 2000}


@pytest.mark.asyncio
async def test_ohne_suchdaten_kommen_nullen_statt_fehler():
    daten = await _quelle(_Dienst({})).pull_analytics("sc-domain:example.com")

    assert daten.total_clicks == 0
    assert daten.avg_position == 0
    assert daten.top_queries == []
    assert daten.by_device == {}


@pytest.mark.asyncio
async def test_api_fehler_wird_als_datenquellenfehler_gemeldet():
    quelle = _quelle(_Dienst(GOOGLE, fehler=RuntimeError("kaputt")))

    with pytest.raises(DataSourceError):
        await quelle.pull_analytics("sc-domain:example.com")
