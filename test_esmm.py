"""e-SMM (GİB serbest meslek makbuzu) sorgusunun saf işlevleri (12.12.2026). Çalıştırma: python -X utf8 test_esmm.py"""
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import luca  # noqa: E402
import luca_sorgu as q  # noqa: E402

DETAY = {"belgeNumarasi": "ABC2026000000001", "belgeTarihi": "30/10/2026", "toplam": 7500, "stopaj": 1500, "kdv": {"20_0": 1500},
         "vergi": {"0003": 1500, "0015": 1500}, "tevkifat": {}, "musteri": {"vkn": "1234567890", "unvan": "DENEME FİRMA LTD"},
         "tedarikci": {"vkn": "11111111110", "unvan": "?????"},
         "satirlar": [{"aciklama": "muhasebe ücreti", "tutar": 7500, "kdvOran": 20, "kdvTutar": 1500, "tevkifatTutar": 0}]}


def satir(no, tarih, fis="", ettn=None, unvan="?????", iptal=""):
    return {"belge_numarasi": no, "belge_tarihi": tarih, "alici_vkn_tckn": "11111111110", "alici_unvan_ad_soyad": unvan,
            "onay_durumu": "Onaylandı", "fis_no": fis, "iptal_itiraz": iptal, "ettn": ettn or no.lower(), "entegrasyon_tur": "gib_esmm_alis"}


def test_araliklar():
    g = q.getir_araliklari
    assert g(11, 2026, 10, date(2026, 12, 12)) == ([(date(2026, 11, 1), date(2026, 11, 30)), (date(2026, 12, 1), date(2026, 12, 10))], [])
    assert g(11, 2026, 10, date(2026, 12, 5))[0][1] == (date(2026, 12, 1), date(2026, 12, 5))
    assert g(11, 2026, 10, date(2026, 11, 15))[0] == [(date(2026, 11, 1), date(2026, 11, 15))]
    assert g(12, 2026, 10, date(2027, 1, 20))[0] == [(date(2026, 12, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 1, 10))]
    assert g(1, 2027, 10, date(2026, 12, 12))[0] == []
    assert q.utts_araliklari(11, 2026, date(2026, 12, 20))[0][1] == (date(2026, 12, 1), date(2026, 12, 15))


def test_bos_gun_desenleri():
    bos = ["Sorgulama Tarihi: 01/11/2026 ... İlgili tarih aralığında 1234567890 adına E-Serbest Meslek Makbuzu bulunmamaktadır Bu hata GİB",
           "01/11/2026 - 01/11/2026 aralığında fatura bulunamadı",
           "İlgili tarih aralığında 123 adına kayıtlı E-Arşiv Fatura bulunmamaktadır",
           "İlgili tarih aralığında 1234567890 için E-Serbest Meslek Makbuzu bulunmamaktadır"]
    for m in bos:
        assert any(re.search(p, m, re.I) for p in luca.AE_BOS_GUN_DESENLERI), m
    for m in ("GİB servisine ulaşılamadı", "Kullanıcı adı veya şifre hatalı"):
        assert not any(re.search(p, m, re.I) for p in luca.AE_BOS_GUN_DESENLERI), m


def test_turler():
    assert set(luca.AE_BELGE_TURLERI.values()) == {"gib_efatura_alis", "gib_efatura_satis", "gib_ebelge_alis", "gib_ebelge_satis"}
    assert {"gib_esmm_alis", "gib_esmm_satis"} <= luca.AE_EKRAN_TURLERI
    assert luca.AE_TURLERI["esmm_alis"] == ("gib_esmm_alis", "1")
    assert "luca_esmm_alis" in q.ANAHTARLAR and "luca_esmm_satis" in q.ANAHTARLAR


def test_tutarlar_tek_kaynak():
    assert q.esmm_tutarlari(DETAY) == (7500.0, "%20", 1500.0, 1500.0, 0.0, 7500.0)
    assert q.esmm_tutarlari(None) is None


def test_tablo_ve_ozet():
    liste = [satir("ABC1", "30/10/2026"), satir("ABC2", "05/11/2026", unvan="AHMET"), satir("ABC3", "15/11/2026", fis="12"),
             satir("ABC4", "03/12/2026"), satir("ABC5", "20/11/2026", iptal="İptal")]
    d = {"abc1": DETAY, "abc2": DETAY, "abc3": DETAY, "abc5": DETAY}       # anahtar: ETTN (satir() ettn'i = küçük harf belge no)
    kol, t = q.esmm_tablosu(liste, d, 11, 2026)
    assert kol[13] == "Dönem" and [r[13] for r in t] == ["önceki ay", "beyan ayı", "beyan ayı", "beyan ayı", "sonraki ay"]
    assert t[0][3] == ""                                       # '?????' ünvan boş gösterilir
    durum, m = q.esmm_ozet(t, "alis", 11, 2026)
    assert durum == "veri"
    assert "3 makbuz (1 iptal" in m and "brüt 15.000,00" in m and "1 muhasebeleşmiş, 2 muhasebeleşmemiş" in m
    assert m.startswith("UYARI: önceki ay") and "ACİL" in m and "sonraki ay tarihli 1" in m


def test_ozet_kismi_ve_bos():
    kol, t = q.esmm_tablosu([satir("ABC2", "05/11/2026")], {}, 11, 2026)
    durum, m = q.esmm_ozet(t, "alis", 11, 2026)
    assert durum == "hata" and "KISMİ" in m
    kol, t = q.esmm_tablosu([satir("ABC1", "30/10/2026", fis="5")], {}, 11, 2026)
    assert q.esmm_ozet(t, "alis", 11, 2026)[0] == "kayit_yok"


def test_kebirde_elle_kayitli():
    kebir = [["başlık"], ["329", "DİĞER", "2026-11-30", 1097.0, 1044.0, "ABC2026000000002", "", "329.02", "DENEME", "", 0, 7500]]
    ev = q.kebir_evraklari(kebir)
    assert ev == {"ABC2026000000002": {"1044"}}
    liste = [satir("ABC2026000000001", "30/10/2026"), satir("ABC2026000000002", "30/11/2026")]
    kol, t = q.esmm_tablosu(liste, {"abc2026000000002": DETAY}, 11, 2026, ev)
    assert t[1][15] == "1044" and t[0][15] == ""
    durum, m = q.esmm_ozet(t, "alis", 11, 2026, kebir_var=True)
    assert "1 muhasebeleşmiş, 0 muhasebeleşmemiş" in m and "kebirde elle kayıtlı" in m and "UYARI: önceki ay" in m
    assert "kebir bu koşuda yok" in q.esmm_ozet(t, "alis", 11, 2026)[1]


def test_tekillestir():
    l, n = q.esmm_tekillestir([satir("A", "01/11/2026", ettn="x"), satir("A", "01/11/2026", fis="9", ettn="X")])
    assert n == 1 and l[0]["fis_no"] == "9"


def test_xlsx():
    import io
    from openpyxl import load_workbook
    kol, t = q.esmm_tablosu([satir("ABC2", "05/11/2026")], {"abc2": DETAY}, 11, 2026)
    ws = load_workbook(io.BytesIO(q.esmm_xlsx(kol, t, "başlık"))).active
    assert ws.cell(2, 1).value == "Tarih" and ws.cell(3, 5).value == 7500


def test_profiller():
    import komut
    import onhazirlik  # noqa: F401  (arayüz sabitleri yüklenebilmeli)
    assert "luca_esmm_alis" in komut.sorgu_ac(["muhsgk-seti"])
    k = komut.sorgu_ac(["kdv"])
    assert "luca_esmm_alis" in k and "luca_esmm_satis" not in k          # satış varsayılanda yok (12.12.2026)
    v = onhazirlik.secim_baslangici(None)
    assert v["luca_esmm_alis"] is True and v["luca_esmm_satis"] is False
    tum = [a for a, _ in onhazirlik.SORGULAR]
    eski = onhazirlik.secim_kaydi_oku({onhazirlik.SECIM_ANAHTARI: {"secili": tum, "bilinen": tum, "surum": 2}})
    assert "luca_esmm_satis" not in eski["secili"] and "luca_bordro" in eski["secili"] and eski["goc"]


if __name__ == "__main__":
    for ad, f in list(globals().items()):
        if ad.startswith("test_") and callable(f):
            f()
            print("tamam", ad)
