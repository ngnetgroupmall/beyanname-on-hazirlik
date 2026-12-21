# -*- coding: utf-8 -*-
"""21.12.2026 gözden geçirmesinin düzeltmeleri: Luca zaman aşımı penceresi, hata sınıflandırma, tek Excel okuma, Mihsap kalıcı hata."""
import io

import pytest
from openpyxl import Workbook

import cikti
import emukellef
import luca
import luca_islem
import mihsap_masaustu
import xlsx_oku


# ---------------------------------------------------------------- E-Mükellef hata sınıflandırma
def test_kayit_yok_mesaji_yetki_ve_sozlesmeyi_kayit_yok_saymaz():
    assert emukellef._kayit_yok_mesaji("Kayıt bulunamadı")
    assert emukellef._kayit_yok_mesaji("İlgili dönemde fatura bulunmamaktadır")
    assert not emukellef._kayit_yok_mesaji("Mükellef ile aranızda aracılık sözleşmesi bulunmamaktadır")
    assert not emukellef._kayit_yok_mesaji("Bu işlem için yetkiniz yok")
    assert not emukellef._kayit_yok_mesaji("")


@pytest.mark.parametrize("mesaj", [
    "'Date' must be greater than the value of 'StartDate'",
    "Maximum reporting limit per day exceeded",
    "Mükellefin telefon numarasını onaylaması gerekiyor",
    "Geçersiz veya eksik parametre",
])
def test_kalici_hata_tekrar_denenmez(mesaj):
    assert emukellef.kalici_hata(mesaj)


def test_gecici_hata_kalici_degil():
    assert not emukellef.kalici_hata("GİB sistemine ulaşılamadı, daha sonra tekrar deneyin")


@pytest.mark.parametrize("deger,beklenen", [
    ("5321234567", ""), ("09912345678", ""), ("07500000", ""), ("0532 123 45 67", ""),      # abone / telefon numarası: durum değil
    ("İptal talebi", "İptal talebi"), ("İtiraz Edildi", "İtiraz Edildi"), ("", ""), (None, ""), ("IPTAL-2", "IPTAL-2"),
])
def test_iptal_itiraz_durumu_abone_numarasini_ayiklar(deger, beklenen):
    assert emukellef._iptal_itiraz_durumu(deger) == beklenen


# ---------------------------------------------------------------- Luca zaman aşımı penceresi
class _Cerceve:
    def __init__(self, ad, durum="", yenile=True):
        self.name, self.durum, self.cagri, self._yenile = ad, durum, [], yenile

    def evaluate(self, kod, *a):
        self.cagri.append(kod)
        if kod == luca._ENGEL_JS:
            return self.durum
        if "loadXMLDoc(0)" in kod or "RenewSessionServlet" in kod:
            if a and a[0] and self.durum == "yenile":
                self.durum = ""                     # Luca'nın 'Yenile'si pencereyi kapatır
            return self._yenile
        if "hideOverlay" in kod or "overlaybase" in kod:
            if self.durum == "katman":
                self.durum = ""
            return None
        return None


class _Sayfa:
    def __init__(self, *cerceveler):
        self.frames = list(cerceveler)

    def frame(self, name=None):
        return next((f for f in self.frames if f.name == name), None)


def test_engel_bak_en_agir_durumu_doner():
    assert luca.engel_bak(_Sayfa(_Cerceve("frm3"), _Cerceve("frm4"))) == ""
    assert luca.engel_bak(_Sayfa(_Cerceve("frm3", "katman"), _Cerceve("frm4", "yenile"))) == "yenile"
    assert luca.engel_bak(_Sayfa(_Cerceve("frm3", "parola"), _Cerceve("frm4", "katman"))) == "parola"


def test_engel_kaldir_uyariyi_yeniler(monkeypatch):
    monkeypatch.setattr(luca.time, "sleep", lambda s: None)
    f3 = _Cerceve("frm3", "yenile")
    notlar = []
    assert luca.engel_kaldir(_Sayfa(f3, _Cerceve("frm4")), notlar.append) == "yenile"
    assert any("loadXMLDoc(0)" in k for k in f3.cagri) and notlar
    assert f3.durum == ""


def test_engel_kaldir_kilitte_hata_verir_ve_hicbir_sey_tiklamaz(monkeypatch):
    monkeypatch.setattr(luca.time, "sleep", lambda s: None)
    f3 = _Cerceve("frm3", "parola")
    with pytest.raises(luca.LucaKilitli):
        luca.engel_kaldir(_Sayfa(f3, _Cerceve("frm4")))
    assert f3.cagri == [luca._ENGEL_JS]            # yalnız durum okundu: yenileme/perde kaldırma/tıklama yok


def test_engel_kaldir_kalan_perdeyi_kaldirir(monkeypatch):
    monkeypatch.setattr(luca.time, "sleep", lambda s: None)
    f3 = _Cerceve("frm3", "katman")
    assert luca.engel_kaldir(_Sayfa(f3, _Cerceve("frm4"))) == "katman"
    assert f3.durum == ""


def test_firma_sec_kilitli_ekranda_kisa_yolu_kullanmaz(monkeypatch):
    monkeypatch.setattr(luca, "secili_firma", lambda pg: pytest.fail("kilitli ekranda firma kutusuna bakılmamalı"))
    with pytest.raises(luca.LucaKilitli):
        luca.firma_sec(_Sayfa(_Cerceve("frm3", "parola"), _Cerceve("frm4")), "123", 2026, 11, lambda m: None, lambda: False)


def test_kilit_luca_hatasidir():
    assert issubclass(luca.LucaKilitli, luca.LucaHatasi)


def test_oturum_yenile_parola_gondermez():
    """Yenileme isteği parola taşımaz ve parola penceresi varken hiçbir şey yapmaz (kod incelemesi: sabit gövde)."""
    f3 = _Cerceve("frm3")
    assert luca.oturum_yenile(_Sayfa(f3)) is True
    kod = f3.cagri[-1]
    assert "body: 'renew=true&'" in kod and "timeoutParola')) return false" in kod and "parola=" not in kod
    assert luca.oturum_yenile(_Sayfa(_Cerceve("frm4"))) is False


def test_yenileme_istegi_okuma_kipinde_izinli_deseni():
    """RenewSessionServlet okuma deseninde yok: koruma onu yalnız sabit gövdesiyle (renew=true&) geçirir (kaynakta sabit)."""
    kaynak = open(luca_islem.__file__, encoding="utf-8").read()
    assert 'endswith("/RenewSessionServlet") and govde.strip() == "renew=true&"' in kaynak
    assert not luca_islem.OKUMA_DESENI.search("/Luca/RenewSessionServlet?")


# ---------------------------------------------------------------- tek geçişli Excel okuma
def _xlsx(satirlar, ikinci=None):
    wb = Workbook()
    ws = wb.active
    for r in satirlar:
        ws.append(r)
    if ikinci:
        ws2 = wb.create_sheet("Ek")
        for r in ikinci:
            ws2.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_xlsx_oku_tek_gecis_ve_onbellek(monkeypatch):
    bayt = _xlsx([["HESAP KODU", "AD"], ["100", 12.5]], ikinci=[["x"]])
    xlsx_oku._OZETLER.clear()
    satirlar = luca.xlsx_satirlari(bayt)
    assert satirlar == [["HESAP KODU", "AD"], ["100", 12.5]]
    import openpyxl
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *a, **k: pytest.fail("aynı baytlar yeniden okunmamalı"))
    ozet = cikti._xlsx_hucre_ozeti(bayt)
    assert ozet == xlsx_oku._OZETLER[xlsx_oku._anahtar(bayt)]
    assert luca.kebir_xlsx_kontrol(bayt, satirlar)             # verilen satırlarla: yeniden okumaz (başlık kebir değil → uyarı)


def test_xlsx_ozeti_ikinci_sayfa_farkini_gorur():
    a = _xlsx([["a", 1]], ikinci=[["x"]])
    b = _xlsx([["a", 1]], ikinci=[["y"]])
    c = _xlsx([["a", 1]], ikinci=[["x"]])
    xlsx_oku._OZETLER.clear()
    assert cikti._xlsx_hucre_ozeti(a) != cikti._xlsx_hucre_ozeti(b)
    assert cikti._xlsx_hucre_ozeti(a) == cikti._xlsx_hucre_ozeti(c)


# ---------------------------------------------------------------- Mihsap: giriş bilgisi hatası yeniden denenmez
@pytest.mark.parametrize("mesaj,kalici", [
    ("TURMOB: bağlanılamadı (Mihsap: Hata! Türmob portal şifrenizin süresi dolmuş. Portalda şifreyi değiştirin)", True),
    ("TURMOB: bağlanılamadı (Mihsap: Hata! Giriş başarısız. Kullanıcı adı/şifre hatalı olabilir", True),
    ("Uyumsoft: bağlanılamadı (Mihsap: Hata! Bu sisteme erişmek için gerekli yetkiniz yok, Kullanıcı: X)", True),
    ("TURMOB Alış E-Fatura 01.11–15.11: TimeoutError", False),
    ("TURMOB: entegratör ekranı 120 sn'de açılmadı", False),
])
def test_mihsap_kalici_hata(mesaj, kalici):
    assert bool(mihsap_masaustu.KALICI.search(mesaj)) is kalici


def test_mihsap_portal_dustu():
    assert mihsap_masaustu.PORTAL_DUSTU.search("Mihsap: Hata Fatura listesi alınamadı. Portal oturumu düşmüş — entegratörden yeniden bağlanın.")
    assert mihsap_masaustu.PORTAL_DUSTU.search("Mihsap: Hata Portal oturumu başka mükellefe ait. Lütfen yeniden bağlanın.")
