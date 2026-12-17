"""Beyanname durumu ekranları: taslak / onay bekleyen PDF 'verilmiş' sayılmaz (pano + dönem notu tek kuraldan); KDV2 borcu
bilinmiyorken görülen ödeme 'Ödendi' yazılmaz. Gerçek firma klasörüne dokunulmaz (tmp_path)."""
from datetime import date

import pytest

import cikti
import onhazirlik
import pano

VERILMIS = ["Örnek Kasım 2025 KDV1 Beyanname (VKN 1000000001).pdf",
            "Örnek Kasım 2025 KDV1 Beyanname (VKN 1000000001) (17-46-47).pdf",
            "Örnek Kasım 2025 KDV1 Beyanname Onaylı id 223841897 (VKN 1000000001).pdf",
            "Örnek Haziran 2025 KDV1 Beyanname Düzeltme 13.08.2025 (VKN 1000000001).pdf"]
VERILMEMIS = ["Örnek Kasım 2025 KDV1 Beyanname Taslak (VKN 1000000001).pdf",
              "Örnek Kasım 2025 KDV1 Beyanname Taslak id 223841897 (indirme 10.12.2025) (VKN 1000000001).pdf",
              "Örnek Kasım 2025 KDV1 Beyanname TASLAK 10.12.2025 id224302487 (VKN 1000000001).pdf",
              "Örnek Kasım 2025 KDV1 Beyanname Onay Bekliyor (beyan 224302487).pdf",
              "Örnek Kasım 2025 KDV1 Tahakkuk (VKN 1000000001).pdf",
              "Örnek Kasım 2025 KDV2 Beyanname (VKN 1000000001).pdf",           # başka tür
              "Örnek Kasım 2025 KDV10 Beyanname (VKN 1000000001).pdf"]


@pytest.mark.parametrize("ad", VERILMIS)
def test_verilmis_ad(ad):
    assert cikti.verilmis_beyanname_adi(ad, "KDV1")


@pytest.mark.parametrize("ad", VERILMEMIS)
def test_verilmemis_ad(ad):
    assert not cikti.verilmis_beyanname_adi(ad, "KDV1")


@pytest.fixture
def firma(tmp_path, monkeypatch):
    monkeypatch.setattr(cikti, "FIRMALAR", tmp_path)
    onhazirlik._ONCEKI_ONBELLEK.clear()
    (tmp_path / "Örnek" / "KDV" / "2025-11" / "04_Beyannameler").mkdir(parents=True)
    (tmp_path / "Örnek" / "Beyannameler" / "MUHSGK" / "2025-11").mkdir(parents=True)
    return tmp_path / "Örnek"


def test_taslak_ve_onay_bekleyen_hicbir_ekranda_verilmis_degil(firma):
    kdv, muh = firma / "KDV" / "2025-11" / "04_Beyannameler", firma / "Beyannameler" / "MUHSGK" / "2025-11"
    (kdv / "Örnek Kasım 2025 KDV1 Beyanname Taslak (VKN 1000000001).pdf").touch()
    (kdv / "Örnek Kasım 2025 KDV2 Beyanname Taslak (VKN 1000000001).pdf").touch()
    (muh / "Örnek Kasım 2025 MUHSGK Beyanname Taslak (VKN 1000000001).pdf").touch()
    (muh / "Örnek Kasım 2025 MUHSGK Beyanname Onay Bekliyor (beyan 123456).pdf").touch()
    assert cikti.verilen_beyannameler("Örnek", 2025, 11) == []
    assert pano._beyan_pdfleri(firma, 11, 2025) == set()
    assert onhazirlik.onceki_durumu("Örnek", 11, 2025)["beyanname"] == []
    assert pano.beyan_hucresi("KDV1", 11, 2025, pano._beyan_pdfleri(firma, 11, 2025), {})[0] == "—"


def test_onayli_beyanname_tum_ekranlarda_verilmis(firma):
    kdv, muh = firma / "KDV" / "2025-11" / "04_Beyannameler", firma / "Beyannameler" / "MUHSGK" / "2025-11"
    (kdv / "Örnek Kasım 2025 KDV1 Beyanname Taslak (VKN 1000000001).pdf").touch()      # taslak yanında onaylısı da var
    (kdv / "Örnek Kasım 2025 KDV1 Beyanname (VKN 1000000001).pdf").touch()
    (muh / "Örnek Kasım 2025 MUHSGK Beyanname Onaylı (VKN 1000000001).pdf").touch()
    assert cikti.verilen_beyannameler("Örnek", 2025, 11) == ["KDV1", "MUHSGK"]
    assert pano._beyan_pdfleri(firma, 11, 2025) == {"KDV1", "MUHSGK"}
    assert onhazirlik.onceki_durumu("Örnek", 11, 2025)["beyanname"] == ["KDV1", "MUHSGK"]
    assert pano.beyan_hucresi("KDV1", 11, 2025, {"KDV1"}, {})[0] == "Verildi"


def test_pano_ve_donem_notu_ayni_kurali_kullanir(firma):
    """Tek kural: panonun kümesi ile dönem notunun listesi her ad için aynı sonucu verir."""
    kdv = firma / "KDV" / "2025-11" / "04_Beyannameler"
    for ad in VERILMIS[:1] + VERILMEMIS:
        for p in kdv.glob("*.pdf"):
            p.unlink()
        (kdv / ad).touch()
        assert set(cikti.verilen_beyannameler("Örnek", 2025, 11)) == pano._beyan_pdfleri(firma, 11, 2025), ad


# ---------------------------------------------------------------- KDV2 ödeme hücresi
def test_kdv2_borc_bilinmiyorsa_odendi_yazilmaz():
    for takip in ({}, {"KDV2": {"tur": "KDV2", "beyan_durum": "verildi"}}, {"KDV2": {"odenecek": 0}}, {"KDV2": {"odenecek": "bozuk"}}):
        h = pano.beyan_hucresi("KDV2", 11, 2025, {"KDV2"}, takip, kdv2_odenen=12500.0)
        assert h == (pano.KDV2_ODEME_GORULDU, "mavi", False), (takip, h)
        assert h[0] != "Ödendi"


def test_kdv2_borc_biliniyorsa_tam_ve_kismi_korunur():
    t = {"KDV2": {"odenecek": 12500.0}}
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), t, kdv2_odenen=12500.0) == ("Ödendi", "koyu", False)
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), t, kdv2_odenen=12499.5) == ("Ödendi", "koyu", False)     # 1 TL'ye kadar kuruş farkı
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), t, kdv2_odenen=13000.0) == ("Ödendi", "koyu", False)     # damga dahil fazla ödeme
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), t, kdv2_odenen=4000.0) == ("Kısmi ödeme", "sari", True)


def test_kdv2_takip_odendi_demisse_odendi():
    """Borç tutarı kayıtlı değil ama Beyanname Takip verisi ödemeyi doğrulamış: 'Ödendi' kalır."""
    t = {"KDV2": {"beyan_durum": "verildi", "odeme_durum": "odendi"}}
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), t, kdv2_odenen=500.0) == ("Ödendi", "koyu", False)


def test_kdv2_odeme_yoksa_eski_davranis():
    assert pano.beyan_hucresi("KDV2", 11, 2025, {"KDV2"}, {}) == ("Verildi", "koyu", False)
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), {}) == ("—", "bos", False)
    assert pano.beyan_hucresi("KDV2", 11, 2025, set(), {"KDV2": {"beyan_durum": "yok"}}, kdv2_odenen=100.0)[0] == "Yok"
    bekleyen = pano.beyan_hucresi("KDV2", 11, 2025, set(), {"KDV2": {"beyan_durum": "bekliyor", "odenecek": 1000}}, bugun=date(2025, 12, 1))
    assert bekleyen[2] is True
    assert pano.beyan_hucresi("KDV1", 11, 2025, {"KDV1"}, {}, kdv2_odenen=100.0)[0] == "Verildi"                 # yalnız KDV2'yi etkiler


def test_muhsgk_firma_bilgisinden_bekliyor():
    b = date(2026, 12, 14)
    assert pano.beyan_hucresi("MUHSGK", 11, 2026, set(), {}, bugun=b, muhsgk_donem="Aylık") == ("28 Ara", "sari", True)
    assert pano.beyan_hucresi("MUHSGK", 11, 2026, set(), {}, bugun=b, muhsgk_donem="3 Aylık")[0] == "—"       # ara ay
    assert pano.beyan_hucresi("MUHSGK", 12, 2026, set(), {}, bugun=b, muhsgk_donem="3 Aylık")[2] is True      # çeyrek sonu
    assert pano.beyan_hucresi("MUHSGK", 11, 2026, set(), {}, bugun=b, muhsgk_donem="Sorumlu Değil")[0] == "—"
    assert pano.beyan_hucresi("MUHSGK", 9, 2026, set(), {}, bugun=b, muhsgk_donem="Aylık")[0] == "—"          # vadesi geçmiş
    assert pano.beyan_hucresi("MUHSGK", 11, 2026, {"MUHSGK"}, {}, bugun=b, muhsgk_donem="Aylık")[0] == "Verildi"
    assert pano.beyan_hucresi("KDV1", 11, 2026, set(), {}, bugun=b, muhsgk_donem="Aylık")[0] == "—"           # yalnız MUHSGK
