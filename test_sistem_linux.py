"""sistem.py ve kasa_linux.py (Linux sunucu desteği, 18.12.2026). Windows'ta da çalışır; Linux'a özgü dallar Linux'ta denenir."""
import base64
import os

import pytest

import giris_kasasi
import kasa_linux
import sistem


def test_veri_klasoru_ortam_degiskeni(monkeypatch, tmp_path):
    monkeypatch.setenv("KDV_VERI_KLASORU", str(tmp_path / "v"))
    assert sistem.veri_klasoru() == tmp_path / "v"
    assert sistem.veri_klasoru_hazirla().is_dir()


@pytest.mark.skipif(sistem.WINDOWS, reason="Linux dalı")
def test_veri_klasoru_linux_xdg(monkeypatch, tmp_path):
    monkeypatch.delenv("KDV_VERI_KLASORU", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert sistem.veri_klasoru() == tmp_path / "KdvOnHazirlik"
    d = sistem.veri_klasoru_hazirla()
    assert (d.stat().st_mode & 0o777) == 0o700


def test_dosya_kilidi_ikinci_kopya(tmp_path):
    yol = tmp_path / "program.lock"
    f1 = open(yol, "a+")
    sistem.dosya_kilidi(f1)
    f2 = open(yol, "a+")
    with pytest.raises(OSError):
        sistem.dosya_kilidi(f2)
    f2.close()
    f1.close()


def test_surec_canli():
    assert sistem.surec_canli(os.getpid())
    assert not sistem.surec_canli(0)
    assert not sistem.surec_canli("x")


def test_guvenli_tasi_ustune_yazmaz(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("yeni")
    b.write_text("eski")
    with pytest.raises(OSError):
        sistem.guvenli_tasi(a, b)
    assert b.read_text() == "eski" and a.is_file()
    c = tmp_path / "c"
    sistem.guvenli_tasi(a, c)
    assert c.read_text() == "yeni" and not a.exists()


def test_yalniz_windows_metni():
    assert "yalnız Windows" in sistem.yalniz_windows("X")


def _anahtar(monkeypatch, tmp_path, bayt=b"k" * 32, ad="anahtar"):
    yol = tmp_path / ad
    yol.write_bytes(bayt)
    monkeypatch.setenv("KDV_KASA_ANAHTARI", str(yol))
    return yol


def test_kasa_gidis_donus_ve_ek_veri(monkeypatch, tmp_path):
    _anahtar(monkeypatch, tmp_path)
    blob = kasa_linux.sifrele(b"gizli", b"ek1")
    assert blob.startswith(b"BOH1") and b"gizli" not in blob
    assert kasa_linux.coz(blob, b"ek1") == b"gizli"
    with pytest.raises(ValueError):
        kasa_linux.coz(blob, b"ek2")                       # ek veri (AAD) farklı
    bozuk = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(ValueError):
        kasa_linux.coz(bozuk, b"ek1")
    with pytest.raises(ValueError):
        kasa_linux.coz(b"DPAPI-blobu", b"ek1")             # Windows'tan taşınmış kayıt


def test_kasa_hex_anahtar_ve_yanlis_anahtar(monkeypatch, tmp_path):
    _anahtar(monkeypatch, tmp_path, ("ab" * 32).encode() + b"\n")
    blob = kasa_linux.sifrele(b"x", b"e")
    _anahtar(monkeypatch, tmp_path, b"z" * 32, "baska")
    with pytest.raises(ValueError):
        kasa_linux.coz(blob, b"e")


def test_kasa_kilitli(monkeypatch, tmp_path):
    monkeypatch.delenv("KDV_KASA_ANAHTARI", raising=False)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setattr(kasa_linux, "CALISMA_ANAHTARI", tmp_path / "yok.key")
    assert not kasa_linux.acik_mi()
    with pytest.raises(kasa_linux.KasaKilitli):
        kasa_linux.sifrele(b"x", b"e")
    _anahtar(monkeypatch, tmp_path, b"kisa")
    with pytest.raises(kasa_linux.KasaKilitli):
        kasa_linux.anahtar()


@pytest.mark.skipif(sistem.WINDOWS, reason="Linux'ta giris_kasasi kasa_linux'u kullanır")
def test_giris_kasasi_linux(monkeypatch, tmp_path):
    _anahtar(monkeypatch, tmp_path)
    monkeypatch.setattr(giris_kasasi, "DOSYA", tmp_path / "giris.json")
    monkeypatch.setenv("KDV_VERI_KLASORU", str(tmp_path))
    giris_kasasi.kaydet("kul", "sifre1")
    assert giris_kasasi.oku() == ("kul", "sifre1")
    monkeypatch.delenv("KDV_KASA_ANAHTARI")
    monkeypatch.setattr(kasa_linux, "CALISMA_ANAHTARI", tmp_path / "yok.key")
    assert giris_kasasi.oku() == ("kul", None)              # kilitli kasa: kayıt yok sayılır, otomatik giriş denenmez
