"""Tests fuer die Search-Console-Ereignisse (ohne Netz, ohne Google)."""

import email
from datetime import date

from seo_autopilot import gsc_ereignisse as g

PROJEKTE = {
    "camping": {
        "domain": "https://camping-beispiel.de",
        "betriebsart": "autopilot",
        "source_config": {"indexnow": {"key": "abc123"}},
    },
    "tentacl-ai": {"domain": "https://tentacl.ai"},
}

MAIL_SCHEMA = {
    "id": "<m1@google>",
    "betreff": "Neue Probleme vom Typ „Ereignisse für strukturierte Daten“ für camping-beispiel.de erkannt",
    "text": (
        "Die Search Console hat festgestellt, dass Ihre Website von 7 Problem(en) des Typs "
        '„Ereignisse für strukturierte Daten“ betroffen ist.\n* Feld "image" fehlt\n'
        '* Feld "organizer" fehlt\n* Feld "endDate" fehlt\n'
    ),
}

SEITE_GUT = (
    '<script type="application/ld+json">{"@type":"ItemList","itemListElement":'
    '[{"@type":"ListItem","item":{"@type":"Event","name":"Markt","image":["x.jpg"],'
    '"organizer":{"@type":"Organization","name":"Gemeinde"},"endDate":"2026-11-01"}}]}'
    "</script>"
)
SEITE_LUECKE = (
    '<script type="application/ld+json">{"@type":"Event","name":"Fest",'
    '"endDate":"2026-11-01"}</script>'
)


def holer(seiten):
    def holen(url):
        if url not in seiten:
            raise RuntimeError("404")
        return seiten[url]

    return holen


def test_einstufen_nach_betreff():
    assert g.einstufen(MAIL_SCHEMA["betreff"], "") == ("probleme", g.WARNUNG)
    assert g.einstufen("Manuelle Maßnahme für example.com", "")[1] == g.KRITISCH
    assert (
        g.einstufen("Traffic der Google-Suche für camping-beispiel.de überwachen", "")[
            1
        ]
        == g.INFO
    )
    assert (
        g.einstufen("Präsenz von camping-beispiel.de auf Google verbessern", "")[1]
        == g.INFO
    )
    assert (
        g.einstufen("Neue Probleme mit der Seitenindexierung", "")[0] == "indexierung"
    )


def test_domain_und_projekt():
    assert g.domain_aus(MAIL_SCHEMA["betreff"], "") == "camping-beispiel.de"
    assert g.projekt_zu_domain(PROJEKTE, "www.camping-beispiel.de") == "camping"
    assert g.projekt_zu_domain(PROJEKTE, "fremd.de") is None


def test_felder_und_typ_aus_mail():
    assert g.fehlende_felder(MAIL_SCHEMA["text"]) == ["endDate", "image", "organizer"]
    assert g.schema_typ_aus(MAIL_SCHEMA["text"]) == "Event"


def test_mail_fremder_domain_wird_ignoriert():
    mail = dict(MAIL_SCHEMA, betreff="Neue Probleme für fremd.de erkannt")
    assert g.ereignis_aus_mail(mail, PROJEKTE) is None


def test_gegenprobe_schon_behoben_und_offen():
    holen = holer({"https://a/1": SEITE_GUT, "https://a/2": SEITE_LUECKE})
    gut = g.schema_gegenprobe(["https://a/1"], "Event", ["image", "organizer"], holen)
    assert gut["objekte"] == 1 and gut["fehlt"] == {}
    assert "Schon behoben" in g.gegenprobe_text(gut)
    offen = g.schema_gegenprobe(
        ["https://a/1", "https://a/2"],
        "Event",
        ["image", "organizer", "endDate"],
        holen,
    )
    assert offen["fehlt"] == {"image": 1, "organizer": 1}
    assert "noch offen" in g.gegenprobe_text(offen)


def test_mail_lauf_meldet_jede_mail_nur_einmal():
    con = g.db_oeffnen(":memory:")
    seiten = {
        "https://camping-beispiel.de/sitemap.xml": "<urlset><url><loc>https://camping-beispiel.de/v/</loc></url></urlset>",
        "https://camping-beispiel.de/v/": SEITE_GUT,
    }
    erst = g.mail_lauf(con, PROJEKTE, holer(seiten), [MAIL_SCHEMA])
    assert len(erst) == 1 and "Schon behoben" in erst[0]["reaktion"]
    assert g.mail_lauf(con, PROJEKTE, holer(seiten), [MAIL_SCHEMA]) == []


def test_sitemap_ereignisse():
    heute = date(2026, 10, 31)
    sm = [
        {
            "path": "https://x/sitemap.xml",
            "errors": "2",
            "lastDownloaded": "2026-10-01T00:00:00Z",
        }
    ]
    arten = {e["art"] for e in g.sitemap_ereignisse("p", "sc-domain:x", sm, heute)}
    assert arten == {"sitemap_fehler", "sitemap_alt"}
    frisch = [
        {
            "path": "https://x/sitemap.xml",
            "errors": "0",
            "lastDownloaded": "2026-10-30T00:00:00Z",
        }
    ]
    assert g.sitemap_ereignisse("p", "sc-domain:x", frisch, heute) == []
    assert (
        g.sitemap_ereignisse("p", "sc-domain:x", [], heute)[0]["art"] == "sitemap_fehlt"
    )


def test_neu_einreichen_hoechstens_alle_sieben_tage():
    con = g.db_oeffnen(":memory:")

    class Dienst:
        aufrufe = 0

        def sitemaps(self):
            return self

        def submit(self, **kw):
            Dienst.aufrufe += 1
            return self

        def execute(self):
            return {}

    heute = date(2026, 10, 31)
    a = g.sitemap_neu_einreichen(Dienst(), con, "p", "sc", "s.xml", heute, True)
    b = g.sitemap_neu_einreichen(Dienst(), con, "p", "sc", "s.xml", heute, True)
    assert "eingereicht" in a and "schon neu eingereicht" in b and Dienst.aufrufe == 1
    c = g.sitemap_neu_einreichen(Dienst(), con, "q", "sc", "s.xml", heute, False)
    assert c.startswith("Wuerde") and Dienst.aufrufe == 1


def test_index_ereignis_nur_bei_wechsel_aus_dem_index():
    con = g.db_oeffnen(":memory:")
    con.execute(
        "INSERT INTO gsc_url_status VALUES ('p','u','PASS','Indexiert','2026-10-30')"
    )
    alt = con.execute("SELECT verdict FROM gsc_url_status").fetchone()
    assert g.index_ereignis("p", "u", alt, "PASS", "") is None
    assert g.index_ereignis("p", "u", None, "NEUTRAL", "Gecrawlt") is None
    e = g.index_ereignis("p", "u", alt, "NEUTRAL", "Gecrawlt – zurzeit nicht indexiert")
    assert e["art"] == "aus_index"


def test_tagesauswahl_wandert_und_enthaelt_startseite():
    urls = [f"https://x/{i}/" for i in range(50)]
    a = g.heutige_auswahl(urls, "https://x/", date(2026, 10, 31), 5)
    b = g.heutige_auswahl(urls, "https://x/", date(2026, 11, 1), 5)
    assert a[0] == b[0] == "https://x/" and len(a) == 5 and a[1:] != b[1:]


def test_meldung_info_wird_nicht_gesendet(capsys):
    con = g.db_oeffnen(":memory:")
    info = {
        "schluessel": "k1",
        "project_id": "camping",
        "schwere": g.INFO,
        "titel": "Hallo",
    }
    warn = {
        "schluessel": "k2",
        "project_id": "camping",
        "schwere": g.WARNUNG,
        "titel": "Neue Probleme",
        "felder": ["image"],
        "reaktion": "Schon behoben.",
    }
    g.melden(con, [info, warn], PROJEKTE, trocken=True)
    aus = capsys.readouterr().out
    assert (
        "Neue Probleme" in aus and "Hallo" not in aus and "camping-beispiel.de" in aus
    )


def test_mail_text_aus_html():
    msg = email.message_from_string(
        "Content-Type: text/html; charset=utf-8\n\n<p>Feld &quot;image&quot; fehlt</p>"
    )
    assert 'Feld "image" fehlt' in g.mail_text(msg)


def test_fehlender_zugriff_wird_einmal_gemeldet():
    con = g.db_oeffnen(":memory:")
    p = {"source_config": {"gsc": {"property_url": "sc-domain:camping-beispiel.de"}}}
    e = g.zugang_ereignis(
        "camping", p, "HttpError 403 User does not have sufficient permission"
    )
    assert e["art"] == "zugang_fehlt" and "tentacl-seo-bot" in e["titel"]
    assert g.ereignis_neu(con, e) is True
    assert (
        g.ereignis_neu(con, g.zugang_ereignis("camping", p, "403 forbidden again"))
        is False
    )
    assert g.zugang_ereignis("camping", p, "timeout")["art"] == "api_fehler"


def test_waechter_meldet_stillstand():
    from datetime import datetime, timezone

    from seo_autopilot import health

    jetzt = datetime(2026, 11, 3, 8, 0, tzinfo=timezone.utc)
    con = g.db_oeffnen(":memory:")
    r = health.HealthReport(zeitpunkt=jetzt)
    health._pruefe_gsc_ereignisse(con, "x gsc_ereignisse", jetzt, r)
    assert any("laeuft nicht" in b.titel for b in r.befunde)
    con.execute("INSERT INTO gsc_laeufe VALUES ('2026-11-03T07:50:00+00:00','voll')")
    r2 = health.HealthReport(zeitpunkt=jetzt)
    health._pruefe_gsc_ereignisse(con, "x gsc_ereignisse", jetzt, r2)
    assert r2.befunde == []
    r3 = health.HealthReport(zeitpunkt=jetzt)
    health._pruefe_gsc_ereignisse(con, "kein eintrag", jetzt, r3)
    assert r3.befunde == []


# ---------------------------------------------------------------------- Einbruch


def zeilen(werte, ende=date(2026, 10, 31)):
    from datetime import timedelta

    return [
        {
            "keys": [(ende - timedelta(days=len(werte) - 1 - i)).isoformat()],
            "clicks": k,
            "impressions": k * 15,
        }
        for i, k in enumerate(werte)
    ]


HEUTE = date(2026, 11, 3)


def test_ploetzlicher_einbruch_wird_erkannt_normale_tage_nicht():
    normal = g.tagesreihe(zeilen([30, 32, 28, 35, 30, 31, 29, 33]), HEUTE)
    assert g.einbruch_messen(normal, "klicks") is None
    tief = g.tagesreihe(zeilen([30, 32, 28, 35, 30, 5, 4, 6]), HEUTE)
    f = g.einbruch_messen(tief, "klicks")
    assert f["jetzt"] == 5 and f["normal"] == 30


def test_schleichender_rueckgang_ueber_die_woche_wird_erkannt():
    werte = [40] * 7 + [30, 26, 24, 22, 20, 20, 20]
    f = g.einbruch_messen(g.tagesreihe(zeilen(werte), HEUTE), "klicks")
    assert f and f["tage"] == 7


def test_wenig_verkehr_und_wenig_tage_alarmieren_nicht():
    assert (
        g.einbruch_messen(
            g.tagesreihe(zeilen([2, 3, 2, 3, 2, 0, 0, 0]), HEUTE), "klicks"
        )
        is None
    )
    assert (
        g.einbruch_messen(g.tagesreihe(zeilen([30, 30, 30, 0, 0, 0]), HEUTE), "klicks")
        is None
    )


def test_fehlende_letzte_tage_sind_kein_absturz():
    # Google zieht zwei Tage nach: am 03.11. darf der 02.11. noch fehlen.
    reihe = g.tagesreihe(zeilen([30] * 8, ende=date(2026, 11, 1)), HEUTE)
    assert reihe[-1]["tag"] == date(2026, 11, 1)
    assert g.einbruch_messen(reihe, "klicks") is None


def test_keine_zeilen_mehr_seit_tagen_ist_ein_absturz():
    # Seit dem 26.10. keine Zeile: Google laesst Nulltage weg, das ist der schlimmste Fall.
    reihe = g.tagesreihe(zeilen([30] * 10, ende=date(2026, 10, 26)), HEUTE)
    assert reihe[-1]["tag"] == date(2026, 10, 30)
    assert g.einbruch_messen(reihe, "klicks")["jetzt"] == 0


def begriffe(*paare):
    return [
        {"keys": [f"b{i}"], "impressions": imp, "position": pos}
        for i, (imp, pos) in enumerate(paare)
    ]


def test_position_vergleicht_dieselben_begriffe_nach_altem_gewicht():
    basis = begriffe((100, 1.0), (50, 4.0), (20, 10.0), (5, 80.0))
    jetzt = begriffe((5, 1.0), (2, 4.0), (1, 10.0))
    p = g.position_vergleichen(jetzt, basis)
    assert p["vorher"] == p["jetzt"] and p["begriffe"] == 3
    assert g.position_verloren(p) is False
    assert g.position_vergleichen(jetzt[:2], basis) is None


def test_position_verloren_braucht_absolut_und_anteilig():
    assert g.position_verloren({"vorher": 2.0, "jetzt": 6.0}) is True
    assert g.position_verloren({"vorher": 2.0, "jetzt": 4.0}) is False
    assert g.position_verloren({"vorher": 30.0, "jetzt": 34.0}) is False


def test_saison_weniger_suchen_bei_stabilen_plaetzen_ist_nur_warnung():
    tief = g.tagesreihe(zeilen([30, 32, 28, 35, 30, 2, 1, 2]), HEUTE)
    stabil = {"vorher": 4.0, "jetzt": 4.2, "begriffe": 8}
    e = g.einbruch_ereignisse("camping", tief, stabil, HEUTE)
    assert [x["art"] for x in e] == ["einbruch"]
    assert e[0]["schwere"] == g.WARNUNG and "Saison" in e[0]["details"]


def test_absacken_ist_kritisch_und_sagt_das_auch():
    tief = g.tagesreihe(zeilen([30, 32, 28, 35, 30, 2, 1, 2]), HEUTE)
    schlecht = {"vorher": 4.0, "jetzt": 12.0, "begriffe": 8}
    e = g.einbruch_ereignisse("camping", tief, schlecht, HEUTE)
    assert {x["art"] for x in e} == {"position_verloren", "einbruch"}
    assert all(x["schwere"] == g.KRITISCH for x in e)
    assert "Saison" not in " ".join(x["details"] for x in e)


def test_ohne_vergleichbare_plaetze_ist_starker_einbruch_kritisch():
    tief = g.tagesreihe(zeilen([30, 32, 28, 35, 30, 2, 1, 2]), HEUTE)
    e = g.einbruch_ereignisse("camping", tief, None, HEUTE)
    assert e[0]["schwere"] == g.KRITISCH


class FalscheSuche:
    """Antwortet wie searchanalytics(); `fehler` statt Zahlen simuliert einen Ausfall."""

    def __init__(self, tage, jetzt=(), basis=(), fehler=None):
        self.tage, self.jetzt, self.basis, self.fehler = tage, jetzt, basis, fehler
        self.koerper = None

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.koerper = body
        return self

    def execute(self):
        if self.fehler:
            raise self.fehler
        if self.koerper["dimensions"] == ["date"]:
            return {"rows": self.tage}
        neu = self.koerper["endDate"] == self.tage[-1]["keys"][0]
        return {"rows": list(self.jetzt if neu else self.basis)}


def test_lauf_meldet_einmal_je_woche_mit_echtem_ablauf():
    con = g.db_oeffnen(":memory:")
    dienst = FalscheSuche(
        zeilen([30, 32, 28, 35, 30, 2, 1, 2]),
        jetzt=begriffe((5, 12.0), (2, 14.0), (1, 20.0)),
        basis=begriffe((100, 2.0), (50, 4.0), (20, 9.0)),
    )
    e = g.einbruch_lauf(con, dienst, "camping", "sc-domain:x", HEUTE)
    assert {x["art"] for x in e} == {"position_verloren", "einbruch"}
    assert g.einbruch_lauf(con, dienst, "camping", "sc-domain:x", HEUTE) == []
    naechste = g.einbruch_lauf(
        con, dienst, "camping", "sc-domain:x", date(2026, 11, 10)
    )
    assert naechste


def test_messfehler_wird_gemeldet_und_nie_als_null_gelesen():
    con = g.db_oeffnen(":memory:")
    dienst = FalscheSuche([], fehler=RuntimeError("HTTP 500"))
    e = g.einbruch_lauf(con, dienst, "camping", "sc-domain:x", HEUTE)
    assert [x["art"] for x in e] == ["einbruch_messfehler"]


def test_noch_keine_daten_meldet_nichts():
    con = g.db_oeffnen(":memory:")
    assert g.einbruch_lauf(con, FalscheSuche([]), "c", "sc-domain:x", HEUTE) == []
