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
