"""Vertrag Nachtrag 26.11.: Ablage nie unter einem Ordner, den Audiobookshelf schon als Buch liest (von Jasnah).

Befund 25.11.: ``Matt Dinniman/`` trug eine lose ``.m4b``; ABS behandelt einen Ordner mit Audiodateien als ein Buch
und zog die neue Ablage ``Matt Dinniman/Carl's Doomsday Scenario/`` in diesen Eintrag. Regel: Liegt in einem Ordner
**zwischen** Bibliothekswurzel und Zielordner (ausschließlich beider) eine Audiodatei, legt hoerwerk nicht ab:
``BauFehler`` mit Kennung ``ordner-konflikt``, Klärungsart ``konflikt``, nichts gesetzt, Chaptarr unberührt. Lose
Dateien direkt in der Bibliothekswurzel (flache deutsche Ablage) zählen nicht.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoerwerk.adapters.bibliothek import BibliothekAblage
from hoerwerk.core.errors import BauFehler
from test_c_dienst import deutsches_buch, welt  # noqa: F401  (Fixture)


def test_lose_datei_im_autorordner_ist_konflikt(welt):  # noqa: F811
    p = deutsches_buch(welt)
    lose = welt["bib"]["hoerbuecher"] / "Autorin" / "Altes Buch.m4b"
    lose.parent.mkdir(parents=True)
    lose.write_bytes(b"alt")
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["klaerung"]
    fall = d.faelle()[0]
    assert "ordner-konflikt" in fall["gruende"]
    assert not (welt["bib"]["hoerbuecher"] / "Autorin" / "Probe").exists()
    assert welt["chaptarr"].nicht_ueberwacht == []


def test_lose_datei_in_der_wurzel_ist_kein_konflikt(welt):  # noqa: F811
    p = deutsches_buch(welt)
    (welt["bib"]["hoerbuecher"] / "Flach.m4b").write_bytes(b"alt")
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["abgelegt"]
    assert (welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b").is_file()


@pytest.mark.parametrize("lose", ["Autor/a.mp3", "Autor/Serie/b.M4B"])
def test_ablage_wirft_ordner_konflikt(tmp_path, lose):
    (tmp_path / "en").mkdir()
    (tmp_path / "en" / lose).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "en" / lose).write_bytes(b"x")
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: 1_800_000_000.0)
    arbeit = Path(ablage.beginne("k" * 12, "en"))
    teil = arbeit / "teil.m4b"
    teil.write_bytes(b"neu")
    with pytest.raises(BauFehler) as e:
        ablage.veroeffentliche("k" * 12, str(teil), "en/Autor/Serie/01 - T/01 - T.m4b")
    assert e.value.kennung == "ordner-konflikt"
    assert not (tmp_path / "en" / "Autor" / "Serie" / "01 - T").exists()
