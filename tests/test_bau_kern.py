"""Kern Phase 2 ohne ffmpeg: Bauplan, Argumentliste, FFMETADATA, Prüfung, Schlüssel (Entwurf P2, Testideen 1–4)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from hoerwerk.core.analyse import Kapitel, Strom, strom
from hoerwerk.core.bauplan import AAC_BITRATE, Bauplan, bauplan, kapitel_fuer_bau, tag_werte, waehle_kodierung
from hoerwerk.core.ffmpeg_args import argumente_cover, argumente_bau, concat_liste, ffmetadata_text
from hoerwerk.core.model import AudnexusAntwort, PlanEingabe
from hoerwerk.core.plan import plan
from hoerwerk.core.pruefung import pruefe_ausgabe
from hoerwerk.core.schluessel import bau_schluessel

KERN = Path(__file__).resolve().parents[1] / "hoerwerk" / "core"


def _probe(pfad, codec="aac", rate="44100", kanaele=1, sekunden="9.0", tags=None, kapitel=(), bild=False):
    streams = [{"index": 0, "codec_type": "audio", "codec_name": codec, "sample_rate": rate, "channels": kanaele,
                "disposition": {"attached_pic": 0}}]
    if bild:
        streams.append({"index": 1, "codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}})
    return {"format": {"filename": pfad, "duration": sekunden, "tags": tags or {}},
            "streams": streams,
            "chapters": [{"start_time": str(s / 1000), "end_time": str(e / 1000), "tags": {"title": t}}
                         for s, e, t in kapitel]}


def _s(codec="aac", rate=44100, kanaele=2):
    return Strom(pfad="/x", codec=codec, abtastrate=rate, kanaele=kanaele, bild_index=None)


def _bp(**kw) -> Bauplan:
    werte = dict(quellen=("/in/a.m4b",), kodierung="kopie", tags=(("title", "T"),),
                 kapitel=(Kapitel("Eins", 0, 3000), Kapitel("Zwei", 3000, 9000)), cover=None,
                 ziel="audiobook/A/T/T.m4b", dauer_ms=9000)
    werte.update(kw)
    return Bauplan(**werte)


EN = {"titel:A/T": "english"}


# --- Kodierung: Gegenfälle zuerst --------------------------------------------

def test_kodierung_abtastrate_verschieden_wird_kodiert():
    assert waehle_kodierung((_s(rate=44100), _s(rate=22050))) == "aac_kodieren"


def test_kodierung_kanaele_verschieden_wird_kodiert():
    assert waehle_kodierung((_s(kanaele=1), _s(kanaele=2))) == "aac_kodieren"


def test_kodierung_gemischt_wird_kodiert():
    assert waehle_kodierung((_s(), _s(codec="mp3"))) == "aac_kodieren"


def test_kodierung_ohne_dateien_wird_kodiert():
    assert waehle_kodierung(()) == "aac_kodieren"


def test_kodierung_alle_aac_gleich_wird_kopiert():
    assert waehle_kodierung((_s(), _s())) == "kopie"


def test_bitrate_ist_modulkonstante():
    baum = ast.parse((KERN / "bauplan.py").read_text())
    zuweisungen = [k for k in baum.body if isinstance(k, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "AAC_BITRATE" for t in k.targets)]
    assert len(zuweisungen) == 1 and isinstance(zuweisungen[0].value, ast.Constant)
    assert AAC_BITRATE == "64k"


# --- Kapitel gegen Dateiende ---------------------------------------------------

def test_kapitel_beginnt_genau_am_ende_ist_ausserhalb():
    _, _, befund = kapitel_fuer_bau((Kapitel("A", 0, 5000), Kapitel("B", 5000, 9000)), 5000)
    assert befund == ("kapitel-ausserhalb",)


def test_kapitel_beginnt_dahinter_ist_ausserhalb():
    _, _, befund = kapitel_fuer_bau((Kapitel("A", 0, 5000), Kapitel("B", 7000, 9000)), 6000)
    assert befund == ("kapitel-ausserhalb",)


def test_letztes_ende_gekappt_zahl_bleibt():
    liste, hinweise, befund = kapitel_fuer_bau((Kapitel("A", 0, 5000), Kapitel("B", 5000, 50000)), 12000)
    assert befund == () and hinweise == ("kapitel-ende-gekappt",)
    assert liste == (Kapitel("A", 0, 5000), Kapitel("B", 5000, 12000))


def test_kapitel_passend_unveraendert():
    k = (Kapitel("A", 0, 5000), Kapitel("B", 5000, 12000))
    assert kapitel_fuer_bau(k, 12000) == (k, (), ())


# --- Tags ----------------------------------------------------------------------

def test_tags_ohne_sprecher_und_serie():
    p = plan(PlanEingabe("x", (_probe("/in/T.m4b", tags={"title": "T", "album_artist": "A",
                                                          "artist": "Ein Sprecher", "composer": "X"}),),
                         overrides=EN))
    assert dict(tag_werte(p)) == {"title": "T", "album": "T", "artist": "A", "album_artist": "A",
                                  "language": "English"}


def test_serie_ohne_position_gruppe_ohne_nummer():
    p = plan(PlanEingabe("x", (_probe("/in/T.m4b", tags={"title": "T", "album_artist": "A"}),), overrides=EN))
    p = type(p)(**{**p.__dict__, "serie": "S", "serie_position": None})
    t = dict(tag_werte(p))
    assert t["series"] == "S" and t["grouping"] == "S" and "series-part" not in t


def _audnexus(asin, laufzeit_ms, buch_extra=None):
    buch = {"title": "Buch", "language": "german", "authors": [{"name": "Autorin"}],
            "narrators": [{"name": "Eins"}, {"name": "Zwei"}], "seriesPrimary": {"name": "S", "position": "1.5"}}
    buch.update(buch_extra or {})
    kap = {"runtimeLengthMs": laufzeit_ms, "chapters": [{"title": "K", "startOffsetMs": 0, "lengthMs": laufzeit_ms}]}
    return (AudnexusAntwort("book", asin, "de", buch), AudnexusAntwort("chapters", asin, "de", kap))


def test_sprecher_nicht_aus_unbestaetigter_ausgabe():
    # Laufzeit passt nicht (A7): weder Sprecher noch Serie aus Audnexus, Chaptarr springt ein.
    e = PlanEingabe("x", (_probe("/in/T.m4b", tags={"title": "T", "album_artist": "A"}, sekunden="9.0"),),
                    audnexus=_audnexus("B000000001", 9_000_000), asin_override="B000000001", overrides=EN,
                    chaptarr_buch={"narratorNames": ["Chaptarr Sprecher"]})
    p = plan(e)
    assert p.sprecher == "Chaptarr Sprecher" and p.serie is None and p.serie_position is None


def test_sprecher_und_serie_aus_bestaetigter_ausgabe():
    e = PlanEingabe("x", (_probe("/in/T.m4b", sekunden="9.0"),), audnexus=_audnexus("B000000001", 9000),
                    asin_override="B000000001", chaptarr_buch={"narratorNames": ["Nicht ich"]})
    t = dict(tag_werte(plan(e)))
    assert t["composer"] == "Eins, Zwei" and t["series"] == "S" and t["series-part"] == "1.5"
    assert t["grouping"] == "S #1.5" and t["language"] == "German" and t["asin"] == "B000000001"


# --- Bauplan -------------------------------------------------------------------

def test_bauplan_klaerung_wirft():
    e = PlanEingabe("x", (_probe("/in/T.m4b", tags={"title": "T", "album_artist": "A"}),))
    with pytest.raises(ValueError):
        bauplan(e, plan(e))


def test_bauplan_reihenfolge_und_cover_aus_erster_datei_mit_bild():
    tags = {"title": "T", "album_artist": "A"}
    probes = (_probe("/in/T (2 of 2).mp3", codec="mp3", sekunden="5", tags={**tags, "track": "2"}, bild=True),
              _probe("/in/T (1 of 2).mp3", codec="mp3", sekunden="5", tags={**tags, "track": "1"}))
    e = PlanEingabe("x", probes, overrides={"titel:A/T": "german"})
    b = bauplan(e, plan(e))
    assert b.quellen == ("/in/T (1 of 2).mp3", "/in/T (2 of 2).mp3")
    assert b.cover == ("/in/T (2 of 2).mp3", 1, ".jpg") and b.kodierung == "aac_kodieren"
    assert b.ziel == "hoerbuecher/A/T/T.m4b" and b.dauer_ms == 10000


def test_strom_ohne_audio():
    s = strom({"format": {"filename": "/a"}, "streams": [{"codec_type": "video", "index": 0}]})
    assert (s.codec, s.abtastrate, s.kanaele, s.bild_index) == ("", 0, 0, None)


# --- FFMETADATA, Concat, Argumente ----------------------------------------------

def test_ffmetadata_maskiert_sonderzeichen():
    b = _bp(tags=(("title", "a=b;c#d\\e\nf"), ("artist", "Ä ß")), kapitel=(Kapitel("x=1", 0, 1000),))
    assert ffmetadata_text(b) == (
        ";FFMETADATA1\ntitle=a\\=b\\;c\\#d\\\\e\\\nf\nartist=Ä ß\n\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=x\\=1\n")


def test_concat_liste_zeilenumbruch_wirft():
    with pytest.raises(ValueError):
        concat_liste(("/a/b\nc.mp3",))


def test_concat_liste_hochkomma():
    assert concat_liste(("/a/It's.mp3", "/a/b.mp3")) == "file '/a/It'\\''s.mp3'\nfile '/a/b.mp3'\n"


def test_argumente_kopie_einzeldatei():
    assert argumente_bau(_bp(), "/w/liste.txt", "/w/meta.ffmeta", "/w/aus.part") == (
        "-nostdin", "-v", "error", "-n", "-i", "/in/a.m4b", "-f", "ffmetadata", "-i", "/w/meta.ffmeta",
        "-map", "0:a:0", "-map_metadata", "1", "-map_chapters", "1", "-c:a", "copy",
        "-fflags", "+bitexact", "-flags", "+bitexact", "-f", "ipod", "-movflags", "+faststart+use_metadata_tags",
        "/w/aus.part")


def test_argumente_kodierung_mehrteilig_bettet_kein_cover_ein():
    # Cover-Nachtrag (Chris 25.11.: A): kein Bildeingang, kein -map auf Video, auch wenn der Bauplan ein Cover hat.
    b = _bp(quellen=("/in/1.mp3", "/in/2.mp3"), kodierung="aac_kodieren", cover=("/in/1.mp3", 1, ".jpg"))
    assert argumente_bau(b, "/w/liste.txt", "/w/meta.ffmeta", "/w/aus.part") == (
        "-nostdin", "-v", "error", "-n", "-f", "concat", "-safe", "0", "-i", "/w/liste.txt",
        "-f", "ffmetadata", "-i", "/w/meta.ffmeta",
        "-map", "0:a:0",
        "-map_metadata", "1", "-map_chapters", "1", "-c:a", "aac", "-b:a", "64k",
        "-fflags", "+bitexact", "-flags", "+bitexact", "-f", "ipod", "-movflags", "+faststart+use_metadata_tags",
        "/w/aus.part")


def test_argumente_cover_kopiert_bildstream():
    b = _bp(cover=("/in/1.mp3", 1, ".jpg"))
    assert argumente_cover(b, "/w/cover.jpg") == (
        "-nostdin", "-v", "error", "-n", "-i", "/in/1.mp3", "-map", "0:1", "-c", "copy", "-f", "image2", "/w/cover.jpg")


def test_argumente_cover_ohne_cover_ist_fehler():
    import pytest
    with pytest.raises(ValueError):
        argumente_cover(_bp(), "/w/cover.jpg")


def test_unbekanntes_bildformat_wird_hinweis():
    tags = {"title": "T", "album_artist": "A"}
    p = _probe("/in/T.m4a", tags=tags, bild=True)
    p["streams"][-1]["codec_name"] = "bmp"
    e = PlanEingabe("x", (p,), overrides={"titel:A/T": "german"})
    b = bauplan(e, plan(e))
    assert b.cover is None and "cover-format-unbekannt" in b.hinweise


def test_argumente_pfad_mit_minus():
    args = argumente_bau(_bp(quellen=("-x.m4b",)), "l", "m", "o")
    assert "./-x.m4b" in args and "-x.m4b" not in args


# --- Prüfung -------------------------------------------------------------------

def _aus(sekunden, kapitel):
    return _probe("/w/aus", sekunden=str(sekunden), kapitel=kapitel)


KAP = [(0, 3000, "Eins"), (3000, 9000, "Zwei")]


def test_pruefung_laufzeit_1001_ms_daneben():
    assert pruefe_ausgabe(_bp(), _aus(10.001, KAP), "") == ("laufzeit-abweichend",)


def test_pruefung_kapitel_fehlt():
    assert pruefe_ausgabe(_bp(), _aus(9, KAP[:1]), "") == ("kapitel-anzahl",)


def test_pruefung_kapiteltitel_vertauscht():
    assert pruefe_ausgabe(_bp(), _aus(9, [(0, 3000, "Zwei"), (3000, 9000, "Eins")]), "") == ("kapitel-titel",)


def test_pruefung_ffprobe_meldung_und_alles_gesammelt():
    assert pruefe_ausgabe(_bp(), _aus(20, []), "[mov] moov atom not found\n") == (
        "laufzeit-abweichend", "kapitel-anzahl", "ffprobe-meldung")


def test_pruefung_laufzeit_genau_1000_ms_daneben_bestanden():
    assert pruefe_ausgabe(_bp(), _aus(10.0, KAP), "") == ()


# --- Schlüssel -----------------------------------------------------------------

def test_schluessel_falsche_zahl_pruefsummen_wirft():
    with pytest.raises(ValueError):
        bau_schluessel(_bp(), (), "0.1.0")


def test_schluessel_aendert_sich_mit_inhalt_version_bauplan():
    k = bau_schluessel(_bp(), ("a" * 64,), "0.1.0")
    assert bau_schluessel(_bp(), ("b" * 64,), "0.1.0") != k
    assert bau_schluessel(_bp(), ("a" * 64,), "0.2.0") != k
    assert bau_schluessel(_bp(tags=(("title", "U"),)), ("a" * 64,), "0.1.0") != k


def test_schluessel_unabhaengig_vom_quellpfad():
    k = bau_schluessel(_bp(), ("a" * 64,), "0.1.0")
    assert bau_schluessel(_bp(quellen=("/anders/a.m4b",)), ("a" * 64,), "0.1.0") == k
    assert len(k) == 64 and json.loads(json.dumps(k)) == k


# --- Bitrate nie über der Quelle (Nachtrag 25.11.) --------------------------------

def test_ziel_bitrate_randfaelle():
    from hoerwerk.core.bauplan import ziel_bitrate

    def s(br):
        return Strom(pfad="/x", codec="mp3", abtastrate=44100, kanaele=1, bild_index=None, bitrate=br)

    assert ziel_bitrate(()) == 64_000                      # nichts lesbar → Obergrenze
    assert ziel_bitrate((s(0),)) == 64_000
    assert ziel_bitrate((s(56_948),)) == 56_000            # Follett gemessen
    assert ziel_bitrate((s(128_000),)) == 64_000           # nie über der Obergrenze
    assert ziel_bitrate((s(64_000), s(32_000))) == 32_000  # kleinste Quelle zählt
    assert ziel_bitrate((s(10_000),)) == 16_000            # Untergrenze
