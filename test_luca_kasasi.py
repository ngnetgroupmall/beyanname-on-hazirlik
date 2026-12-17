"""luca_kasasi: iki hesap (ana/ikinci) birbirini bozmaz; eski tek kayıtlı dosya ana hesap olarak okunur (DPAPI'siz, geçici dosyayla)."""
import base64
import importlib
import json

import pytest

import giris_kasasi
import luca_kasasi


@pytest.fixture(autouse=True)
def kasa(tmp_path, monkeypatch):
    importlib.reload(luca_kasasi)                   # test_luca_havuz modül düzeyinde oku'yu değiştiriyor: gerçek işlevler geri alınır
    monkeypatch.setattr(giris_kasasi, "_dpapi", lambda b, sifrele: bytes(reversed(b)))     # sahte şifreleme
    monkeypatch.setattr(luca_kasasi, "DOSYA", tmp_path / "luca_giris.json")


def test_dosya_yokken_bos():
    assert luca_kasasi.oku() == ("", "", None)
    assert luca_kasasi.oku("ikinci") == ("", "", None)


def test_eski_bicim_ana_olarak_okunur():
    eski = {"musteri_no": "430", "kullanici": "a", "parola_dpapi": base64.b64encode(bytes(reversed(b"p1"))).decode()}
    luca_kasasi.DOSYA.write_text(json.dumps(eski), encoding="utf-8")
    assert luca_kasasi.oku() == ("430", "a", "p1")
    assert not luca_kasasi.tanimli("ikinci")


def test_hesaplar_birbirini_bozmaz():
    luca_kasasi.kaydet("430", "a", "p1")
    luca_kasasi.kaydet("855", "b", "p2", hesap="ikinci")
    assert luca_kasasi.oku() == ("430", "a", "p1")
    assert luca_kasasi.oku("ikinci") == ("855", "b", "p2")
    v = json.loads(luca_kasasi.DOSYA.read_text(encoding="utf-8"))
    assert v["musteri_no"] == "430" and "ikinci" in v["hesaplar"]        # eski sürüm ana kaydı okumaya devam eder
    luca_kasasi.kaydet("431", "c", "p3")
    assert luca_kasasi.oku() == ("431", "c", "p3") and luca_kasasi.oku("ikinci") == ("855", "b", "p2")


def test_silme_yalniz_kendi_hesabini():
    luca_kasasi.kaydet("430", "a", "p1")
    luca_kasasi.kaydet("855", "b", "p2", hesap="ikinci")
    luca_kasasi.sil("ikinci")
    assert luca_kasasi.oku() == ("430", "a", "p1") and not luca_kasasi.tanimli("ikinci")
    luca_kasasi.kaydet("855", "b", "p2", hesap="ikinci")
    luca_kasasi.sil()
    assert luca_kasasi.oku() == ("", "", None) and luca_kasasi.oku("ikinci") == ("855", "b", "p2")
    luca_kasasi.sil("ikinci")
    assert not luca_kasasi.DOSYA.exists()


def test_bilinmeyen_hesap():
    with pytest.raises(ValueError):
        luca_kasasi.oku("ucuncu")
