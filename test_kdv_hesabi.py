"""KDV / kâr raporu (kdv_kar) ve ortak sayı kuralı:
  - mahsup fişi tanımı: tek taraflı mahsuplar (191A/190B, 391B/360A, 391B/190A) tanınır; ters kayıt / düzeltme / iade tanınmaz;
  - 'TEVKİFATSIZ' adlı hesaplar tevkifat sayılmaz (scripts/kdv1_kebir_kontrol._sinif_191 ile aynı sınıflandırma);
  - ödenmiş varsayılan KDV2 tutarı raporda (HTML + Excel) ayrı 'VARSAYIM' satırında;
  - tutar metinleri kdv_kar.sayi_coz ile tek kuraldan okunur (luca_sorgu._sayi dahil)."""
import io
import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest

import kdv_kar
import luca_sorgu

EKIM, KASIM = date(2025, 10, 15), date(2025, 11, 30)


def satir(kod, fis, b, a, t=KASIM, ad="", acik=""):
    return [kod.split(".")[0], "", t, "", fis, "", "", kod if "." in kod else kod + ".01", ad, acik, b, a]


def durum(satirlar):
    veri = [[]] + satirlar
    bas, son = date(2025, 1, 1), date(2025, 11, 30)
    t_ay = luca_sorgu.mizan_kebirden(veri, date(2025, 11, 1), son)[1]
    t_yil = luca_sorgu.mizan_kebirden(veri, bas, son)[1]
    return kdv_kar.kdv_durumu(t_ay, t_yil, kdv_kar.kebir_oku(veri, bas, son), 11, 2025, bas)


def mahsup_disi_uyari(k):
    return any("mahsup fişi dışında" in u for u in k["uyarilar"])


DEVIR = [satir("190", 1, 500, 0, EKIM), satir("100", 1, 0, 500, EKIM)]          # ay başı devreden KDV 500


# ---------------------------------------------------------------- mahsup tanımı: olumlu
def test_tek_tarafli_mahsup_191a_190b():
    """Satışsız ay (gerçek kebirlerde yaygın yön): 70 TL indirim 191 -> 190'a aktarılır; devreden 570 olmalı (önce 500 çıkıyordu)."""
    k = durum(DEVIR + [satir("191", 2, 70, 0), satir("320", 2, 0, 70), satir("191", 3, 0, 70), satir("190", 3, 70, 0)])
    assert (k["hesaplanan"], k["indirilecek"], k["devreden"], k["sonuc"]) == (0, 70, 500, -570)
    assert k["ay_sonu_190"] == 570 and -k["sonuc"] == k["ay_sonu_190"]
    assert k["mahsup_var"] is True and not mahsup_disi_uyari(k)


def test_tek_tarafli_mahsup_391b_360a():
    k = durum([satir("391", 1, 0, 100), satir("120", 1, 100, 0), satir("391", 2, 100, 0), satir("360", 2, 0, 100, ad="Ödenecek KDV")])
    assert (k["hesaplanan"], k["indirilecek"], k["sonuc"]) == (100, 0, 100) and k["odenecek"]
    assert k["mahsup_var"] is True and not mahsup_disi_uyari(k)


def test_tek_tarafli_mahsup_391b_190a():
    """Alışsız ay: hesaplanan KDV devredenden düşülür (391 borç / 190 alacak)."""
    k = durum(DEVIR + [satir("391", 2, 0, 100), satir("120", 2, 100, 0), satir("391", 3, 100, 0), satir("190", 3, 0, 100)])
    assert (k["hesaplanan"], k["devreden"], k["sonuc"]) == (100, 500, -400) and k["ay_sonu_190"] == 400
    assert k["mahsup_var"] is True and not mahsup_disi_uyari(k)


def test_tam_mahsup_degismedi():
    k = durum([satir("391", 1, 0, 100), satir("191", 2, 70, 0), satir("191", 3, 0, 70), satir("391", 3, 100, 0), satir("360", 3, 0, 30)])
    assert (k["hesaplanan"], k["indirilecek"], k["sonuc"]) == (100, 70, 30) and k["mahsup_var"] is True and not mahsup_disi_uyari(k)


def test_tek_tarafli_mahsupta_kurus_farki_satiri():
    k = durum(DEVIR + [satir("191", 2, D("70.40"), 0), satir("191", 3, 0, D("70.40")), satir("190", 3, 70, 0), satir("689", 3, D("0.40"), 0)])
    assert k["indirilecek"] == D("70.40") and k["mahsup_var"] is True and not mahsup_disi_uyari(k)


# ---------------------------------------------------------------- mahsup tanımı: olumsuz (mahsup sayılmaz, tutardan düşülür)
def test_alis_ters_kaydi_mahsup_degil():
    k = durum([satir("191", 1, 70, 0), satir("153", 1, 350, 0), satir("320", 1, 0, 420),
               satir("191", 2, 0, 20), satir("153", 2, 0, 100), satir("320", 2, 120, 0)])
    assert k["indirilecek"] == 50 and k["mahsup_var"] is False and mahsup_disi_uyari(k)


def test_satis_iptali_mahsup_degil():
    k = durum([satir("391", 1, 0, 100), satir("120", 1, 600, 0), satir("600", 1, 0, 500),
               satir("391", 2, 20, 0), satir("610", 2, 100, 0), satir("120", 2, 0, 120)])
    assert k["hesaplanan"] == 80 and k["mahsup_var"] is False and mahsup_disi_uyari(k)


def test_191_alt_hesap_aktarmasi_mahsup_degil():
    """Yalnız 191 alt hesapları arasındaki düzeltme: indirilecek KDV iki kez sayılmaz."""
    k = durum([satir("191.01", 1, 70, 0), satir("320", 1, 0, 70), satir("191.01", 2, 0, 70), satir("191.02", 2, 70, 0)])
    assert k["indirilecek"] == 70 and k["mahsup_var"] is False


def test_tevkifat_ters_kaydi_mahsup_degil():
    """191 alacak / 360 borç (tevkifat tahakkukunun geri alınması) devredene aktarma değildir."""
    k = durum([satir("191", 1, 70, 0), satir("320", 1, 0, 70), satir("191", 2, 0, 20), satir("360", 2, 20, 0, ad="Tevkifat")])
    assert k["indirilecek"] == 50 and k["mahsup_var"] is False and mahsup_disi_uyari(k)


def test_buyuk_tutarli_baska_hesap_kurus_sayilmaz():
    k = durum(DEVIR + [satir("191", 2, 75, 0), satir("191", 3, 0, 75), satir("190", 3, 70, 0), satir("689", 3, 5, 0)])
    assert k["indirilecek"] == 0 and k["mahsup_var"] is False and mahsup_disi_uyari(k)


def test_mahsup_fisi_saf():
    S = kdv_kar.Satir
    def s(ana, b, a):
        return S(KASIM, ana, ana + ".01", "", D(b) - D(a), D(b), D(a), 1, "", "")
    assert kdv_kar.mahsup_fisi([s("191", 0, 70), s("190", 70, 0)])
    assert kdv_kar.mahsup_fisi([s("391", 100, 0), s("360", 0, 100)])
    assert kdv_kar.mahsup_fisi([s("391", 100, 0), s("191", 0, 70), s("120", 0, 30)])      # tam mahsup: eski kural (karma fiş) korunur
    assert not kdv_kar.mahsup_fisi([s("191", 0, 70), s("320", 70, 0)])
    assert not kdv_kar.mahsup_fisi([s("391", 100, 0), s("120", 0, 100)])
    assert not kdv_kar.mahsup_fisi([s("391", 100, 0), s("190", 100, 0)])                  # 391 borç / 190 borç: mahsup yönü değil
    assert not kdv_kar.mahsup_fisi([s("191", 70, 0), s("360", 0, 70)])                    # tevkifat tahakkuku (kapatma satırı yok)
    assert not kdv_kar.mahsup_fisi([s("190", 70, 0), s("360", 0, 70)])


# ---------------------------------------------------------------- TEVKİFATSIZ
ADLAR = ["%20 İndirilecek KDV - Yurtiçi Tevkifatsız Alımlar İçin Ödenen", "TEVKİFATSIZ KDV", "TEVKIFATSIZ ALIMLAR", "TEVKİFATLI KDV",
         "Tevkifatlı Alımlar İndirilecek KDV", "SORUMLU SIFATIYLA ÖDENEN KDV", "2 NO.LU KDV", "KDV-2 İNDİRİMİ", "İTHALDE ÖDENEN KDV",
         "İthalat Tevkifatsız", "İADE EDİLEN MALLARIN KDV", "İNDİRİLECEK KDV %20", "KDV 20", "", None]


def test_sinif_191_tablosu():
    s = kdv_kar.sinif_191
    assert [s(a) for a in ADLAR] == ["108", "108", "108", "109", "109", "109", "109", "109", "110", "110", "103", "108", "108", "108", "108"]


def test_sinif_191_kebir_kontroluyle_ayni():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    kk = pytest.importorskip("kdv1_kebir_kontrol")        # ofis betiği dağıtımda yok: yoksa atlanır
    for a in ADLAR:
        assert kdv_kar.sinif_191(a) == kk._sinif_191(a), a


def test_tevkifatsiz_hesap_kdv2_karsiligi_sayilmaz():
    """KDV2 tevkifatı 360'ta var, 191'de yalnız TEVKİFATSIZ hesaba yazılmış: karşılık 0, 'yazıldığı anlaşılamadı' uyarısı çalışır."""
    sat = [satir("191.108.20", 1, 200, 0, ad="%20 İndirilecek KDV - Yurtiçi Tevkifatsız Alımlar İçin Ödenen"), satir("320", 1, 0, 200),
           satir("360.02", 1, 0, 50, ad="Sorumlu Sıfatıyla Ödenecek KDV (Tevkifat)"), satir("770", 1, 50, 0)]
    k = durum(sat)
    assert k["kdv2"]["toplam"] == 50 and k["kdv2"]["karsilik_191"] == 0 and k["kdv2"]["belirsiz"] == 50
    assert any("anlaşılamadı" in u for u in k["uyarilar"])
    sat[0] = satir("191.109.20", 1, 200, 0, ad="%20 İndirilecek KDV - Tevkifatlı Alımlar")
    k = durum(sat)
    assert k["kdv2"]["karsilik_191"] == 200 and k["kdv2"]["belirsiz"] == 0 and not any("anlaşılamadı" in u for u in k["uyarilar"])


def test_360_tevkifat_adi():
    t = kdv_kar._tevkifat_adi
    assert t("Sorumlu Sıfatıyla Ödenecek KDV") and t("TEVKİFAT KDV") and t("Ödenecek KDV Tevkifatı")     # tasarım kararı 20.11.2026 korunur
    assert not t("TEVKİFATSIZ SATIŞ KDV") and not t("ÖDENECEK KDV") and not t(None)


# ---------------------------------------------------------------- ödenmiş varsayılan KDV2 ayrı satırda
def rapor(satirlar):
    veri = [[]] + satirlar
    bas, son = date(2025, 1, 1), date(2025, 11, 30)
    return kdv_kar.rapor_kur("Örnek", 11, 2025, bas, luca_sorgu.mizan_kebirden(veri, date(2025, 11, 1), son)[1],
                             luca_sorgu.mizan_kebirden(veri, bas, son)[1], veri)


def test_kdv2_varsayimi_raporda_ayri_satir():
    r = rapor([satir("391", 1, 0, 300), satir("120", 1, 300, 0),
               satir("191.01", 2, 100, 0, ad="İndirilecek KDV"), satir("191.09", 2, 50, 0, ad="Tevkifatlı Alımlar KDV"),
               satir("360.02", 2, 0, 50, ad="Sorumlu Sıfatıyla Ödenecek KDV"), satir("320", 2, 0, 100)])
    b = r["bolumler"][0]
    etiketler = [s[0] for s in b["satirlar"]]
    i = etiketler.index(kdv_kar.VARSAYIM_ETIKETI)
    assert "VARSAYIM" in etiketler[i] and b["satirlar"][i][1] == "50,00" and r["kdv2_varsayim"] == "50,00"
    assert b["satirlar"][i - 1][1] == "150,00"             # indirilecek KDV (varsayım dahil) değişmedi
    assert b["satirlar"][i + 1] == ["  ↳ KDV2 ödenmemişse indirilecek KDV (varsayım hariç)", "100,00"]
    assert list(b["stil"]) == [len(b["satirlar"]) - 1] and b["satirlar"][-1] == ["ÖDENECEK KDV (KDV1)", "150,00"]     # sonuç satırı renkli kalır
    assert "VARSAYIM" in b["not"]
    assert "VARSAYIM: ödenmiş varsayılan KDV2" in kdv_kar.html(r)
    ws = openpyxl.load_workbook(io.BytesIO(kdv_kar.excel(r))).active
    hucreler = {str(c[0]): c[1] for c in ws.iter_rows(values_only=True) if c and c[0]}
    assert hucreler[kdv_kar.VARSAYIM_ETIKETI] == 50.0


def test_kdv2_yoksa_varsayim_satiri_yok():
    r = rapor([satir("391", 1, 0, 300), satir("120", 1, 300, 0), satir("191.01", 2, 100, 0, ad="İndirilecek KDV"), satir("320", 2, 0, 100)])
    b = r["bolumler"][0]
    assert len(b["satirlar"]) == 4 and list(b["stil"]) == [3] and r["kdv2_varsayim"] == "0,00"
    assert "VARSAYIM" not in kdv_kar.html(r)


# ---------------------------------------------------------------- sayı biçimi (tek kural)
SAYILAR = [("1.234,56", "1234.56"), ("1234,56", "1234.56"), ("1234.56", "1234.56"), ("12.5", "12.5"), ("0.75", "0.75"), ("1.234", "1234"),
           ("1.234.567", "1234567"), ("1.234.567,89", "1234567.89"), ("-1.234,50", "-1234.50"), ("-1234.5", "-1234.5"), (" 1 234,56 ", "1234.56"),
           ("0.123", "0.123"), ("1234.567", "1234.567"), ("12.34.56", None), ("abc", None), ("", None), (None, None), ("nan", None),
           (1234.56, "1234.56"), (7, "7"), (D("3.10"), "3.10")]


@pytest.mark.parametrize("girdi,beklenen", SAYILAR)
def test_sayi_coz(girdi, beklenen):
    v = kdv_kar.sayi_coz(girdi)
    assert v == (D(beklenen) if beklenen is not None else None)
    # iki okuyucu aynı sonucu verir (okunamayan 0)
    assert D(str(round(luca_sorgu._sayi(girdi), 2))) == kdv_kar.d(girdi) == (D(beklenen) if beklenen else D(0)).quantize(D("0.01"))


@pytest.mark.parametrize("tutar", ["1234.56", "1.234,56", 1234.56, "1234,56"])
def test_mizan_ve_kdv_raporu_ayni_tutari_okur(tutar):
    t = date(2025, 11, 1)
    veri = [[], ["191", "", t, "", 1, "", "", "191.01", "", "", tutar, 0]]
    mizan = next(r[2] for r in luca_sorgu.mizan_kebirden(veri, t, t)[1] if r[0] == "191")
    assert D(str(mizan)) == kdv_kar.kebir_oku(veri, t, t)[0].borc == D("1234.56")


def test_belirsiz_noktali_metin_binlik_sayilir():
    """'1.234' (nokta + tam 3 hane) Türkçe binlik sayılır: iki okuyucuda da 1.234,00 TL (önce biri 1,23 diğeri 1.234 okuyordu)."""
    t = date(2025, 11, 1)
    veri = [[], ["191", "", t, "", 1, "", "", "191.01", "", "", "1.234", 0]]
    mizan = next(r[2] for r in luca_sorgu.mizan_kebirden(veri, t, t)[1] if r[0] == "191")
    assert mizan == 1234.0 and kdv_kar.kebir_oku(veri, t, t)[0].borc == D("1234.00")
