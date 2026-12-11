"""11.12.2026 iyileştirmeleri: kalıcı hata, kebirden mizan, KDV dışı varsayılan seçim + geçiş, --sorgu profilleri."""
import io
from decimal import Decimal

import emukellef
import komut
import luca_sorgu
import onhazirlik


def test_kalici_hata():
    assert emukellef.kalici_hata("Geçersiz veya eksik parametre")
    assert emukellef.kalici_hata("Bu işlem için yetkiniz yok")
    assert not emukellef.kalici_hata("Zaman aşımı (30 sn)")
    assert not emukellef.kalici_hata(None)


def test_mizan_kebirden_toplar_ve_xlsx_geri_okunur():
    # kebir kolonları: 0 kebir, 1 kebir adı, 2 tarih, 7 hesap kodu, 8 hesap adı, 10 borç, 11 alacak
    from datetime import date

    def s(keb, kod, ad, b, a, t=date(2026, 11, 5)):
        return [keb, "x", t, "", "", "", "", kod, ad, "", b, a]
    sat = [["başlık"] * 12, s("100", "100.01", "KASA TL", 1000, 0), s("100", "100.01", "KASA TL", 0, 400),
           s("600", "600.01", "YURTİÇİ SATIŞ", 0, 600), s("600", "600.01", "YURTİÇİ SATIŞ", 0, 99, date(2026, 12, 1))]
    kol, t = luca_sorgu.mizan_kebirden(sat, date(2026, 11, 1), date(2026, 11, 30))
    assert kol[0] == "Hesap kodu"
    kodlar = {r[0]: r for r in t}
    assert Decimal(str(kodlar["100.01"][2])) == 1000 and Decimal(str(kodlar["100.01"][3])) == 400
    assert Decimal(str(kodlar["600"][3])) == 600                 # aralık dışı (Aralık) satır alınmaz
    assert "100" in kodlar and "1" in kodlar
    b = luca_sorgu.mizan_xlsx(t, date(2026, 11, 1), date(2026, 11, 30), "deneme")
    from openpyxl import load_workbook
    assert load_workbook(io.BytesIO(b)).active.max_row >= len(t) + 3
    assert isinstance(b, (bytes, bytearray)) and len(b) > 100


def test_secim_varsayilan_kdv_disi_isaretsiz():
    v = onhazirlik.secim_baslangici(None)
    for a in onhazirlik.KDV_DISI:
        if a in v:
            assert v[a] is False
    assert any(v.values())


def test_eski_kayit_gocu_kdv_disini_cikarir():
    tum = [a for a, _ in onhazirlik.SORGULAR]
    ay = {onhazirlik.SECIM_ANAHTARI: {"secili": tum, "bilinen": tum}}
    k = onhazirlik.secim_kaydi_oku(ay)
    assert k["goc"] and not set(k["secili"]) & set(onhazirlik.KDV_DISI)
    ay[onhazirlik.SECIM_ANAHTARI]["surum"] = onhazirlik.SECIM_SURUMU
    k = onhazirlik.secim_kaydi_oku(ay)
    assert not k["goc"] and set(k["secili"]) == set(tum)       # yeni sürüm kaydı: kullanıcının seçimi aynen


def test_sorgu_profilleri():
    kdv = komut.sorgu_ac(["kdv"])
    assert kdv and not set(kdv) & set(komut.KDV_DISI)
    assert komut.sorgu_ac(["kdv", "alindi"])[-1] == "alindi"
    assert komut.sorgu_ac(["efatura", "efatura"]) == ["efatura"]
    m = komut.sorgu_ac(["muhsgk-seti"])
    assert "luca_bordro" in m and "luca_kebir" in m
    assert tuple(komut.KDV_DISI) == tuple(onhazirlik.KDV_DISI)


# ---- Luca AE öncesi GİB'den Getir (11.12.2026)
def _ae(no, ettn="", kaynak="TÜRMOB", fis="", iptal="", vkn="1234567890"):
    return ["05.11.2026", no, vkn, "X", "Fatura", kaynak, "Onaylandı", fis, iptal, ettn]


def test_ae_tekillestir_turmob_gib():
    t, m, iki = luca_sorgu.ae_tekillestir([_ae("A1", "e1", "GİB e-fatura", iptal="İtiraz"), _ae("A1", "e1", "TÜRMOB"), _ae("B2", "e2")])
    assert m == 1 and len(t) == 2 and not iki
    a = [r for r in t if r[1] == "A1"][0]
    assert a[5] == "TÜRMOB + GİB e-fatura" or a[5] == "GİB e-fatura + TÜRMOB"
    assert a[8] == "İtiraz" and len(a) == 10


def test_ae_tekillestir_fisli_ve_iki_fis():
    t, m, iki = luca_sorgu.ae_tekillestir([_ae("A1", "e1", "TÜRMOB"), _ae("A1", "e1", "GİB e-fatura", fis="55")])
    assert t[0][7] == "55" and not iki
    t, m, iki = luca_sorgu.ae_tekillestir([_ae("A1", "e1", fis="1"), _ae("A1", "e1", "GİB e-fatura", fis="2")])
    assert len(t) == 1 and iki


def test_ae_tekillestir_ettnsiz():
    t, m, _ = luca_sorgu.ae_tekillestir([_ae("A1", vkn="123456789"), _ae("A1", vkn="0123456789"), _ae("", vkn=""), _ae("", vkn="")])
    assert m == 1 and len(t) == 3


def _getir(tam=True, sorun=False, eksik=False):
    return {"not": "n", "sorun": sorun, "tam": tam, "eksik": eksik, "yeni": 1}


def test_ae_getir_isaretle():
    import tarayici
    isaretle = tarayici.Isci._ae_getir_isaretle
    s = isaretle({"durum": "kayit_yok", "mesaj": "yok", "kapsam": "k (Luca'ya getirilmiş belgeler)"},
                 {"efatura": _getir(), "earsiv": _getir(False, True), "tam": False})
    assert s["durum"] == "hata" and s["mesaj"].startswith("UYARI")
    s = isaretle({"durum": "veri", "mesaj": "3 belge", "kapsam": "k"}, {"efatura": _getir(), "earsiv": _getir(eksik=True), "tam": False})
    assert s["durum"] == "veri" and "UYARI" in s["mesaj"]
    s = isaretle({"durum": "veri", "mesaj": "3 belge", "kapsam": "k (Luca'ya getirilmiş belgeler)"},
                 {"efatura": _getir(), "earsiv": _getir(), "tam": True})
    assert "UYARI" not in s["mesaj"] and "GİB'den getirildikten" in s["kapsam"]
    s = isaretle({"durum": "veri", "mesaj": "m", "kapsam": "k"}, None)
    assert "kapalı" in s["mesaj"]
