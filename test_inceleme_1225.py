"""25.12.2026: dış incelemede (Geliştirici Paketi, sürüm 2026.12.22.2) bulunan hataların testleri. Çevrimdışı: E-Mükellef ve Luca
çağrıları taklit edilir; veriler uydurmadır (tutarlar kayıtlı sorgu sonuçlarındaki ÖRÜNTÜYÜ taklit eder)."""
from datetime import date

import pytest

import emukellef
import komut
import luca
import luca_sorgu
import tarayici


# ------------------------------------------------------------------ 109: GİB'in toplam satırı ödeme sayılmaz
def _s109(monkeypatch, liste):
    monkeypatch.setattr(emukellef, "_json_tekrarli", lambda *a, **k: {"success": True, "data": {"list": liste}})
    return emukellef.sorumlu_109(None, 1, 10, 2026)


def _odeme(tarih, tutar, vd="X VERGİ DAİRESİ MÜD.", ths="Diğer"):
    return {"odemeTarihi": tarih, "odenen": tutar, "vdKodu": vd, "thsSekli": ths}


def _toplam(tutar):
    return _odeme("", tutar, "", "")


def test_s109_toplam_satiri_ayrilir():
    with pytest.MonkeyPatch.context() as mp:
        r = _s109(mp, [_odeme("23.11.2026", "44.400,00"), _toplam("44.400,00")])
        assert r["durum"] == "veri" and r["toplam"] == 44400.0 and len(r["satirlar"]) == 1
        assert r["mesaj"].startswith("1 ödeme") and "toplam satırı (44.400,00)" in r["mesaj"] and "UYARI" not in r["mesaj"]
        r = _s109(mp, [_odeme("06.10.2026", "292,76"), _odeme("31.10.2026", "2.469,75"), _toplam("2.762,51")])
        assert r["toplam"] == 2762.51 and [s[1] for s in r["satirlar"]] == [292.76, 2469.75]


def test_s109_iki_gercek_odeme_korunur():
    with pytest.MonkeyPatch.context() as mp:
        r = _s109(mp, [_odeme("01.06.2026", 125), _odeme("02.06.2026", 125)])
        assert r["toplam"] == 250.0 and len(r["satirlar"]) == 2 and "toplam satırı" not in r["mesaj"]
        r = _s109(mp, [_odeme("01.06.2026", 125), _odeme("02.06.2026", 125), _toplam(250)])       # aynı tutarlı iki ödeme + toplam
        assert r["toplam"] == 250.0 and len(r["satirlar"]) == 2


def test_s109_dogrulanamayan_tarihsiz_satir_kalir_ve_uyarilir():
    with pytest.MonkeyPatch.context() as mp:
        r = _s109(mp, [_odeme("01.06.2026", 125), _toplam(300)])                   # toplam tutmuyor: dokunulmaz
        assert len(r["satirlar"]) == 2 and r["toplam"] == 425.0 and "tarihsiz satır" in r["mesaj"]
        r = _s109(mp, [_odeme("01.06.2026", 125), _odeme("", 125)])                # tarihsiz ama vergi dairesi dolu: toplam satırı değil
        assert len(r["satirlar"]) == 2 and "tarihsiz satır" in r["mesaj"]
        r = _s109(mp, [_toplam(125)])                                              # tek satır: ayrılacak ödeme yok
        assert len(r["satirlar"]) == 1 and "tarihsiz satır" in r["mesaj"]


@pytest.mark.parametrize("bos", [None, "", "null", "?"])
def test_s109_bos_ya_da_okunamayan_tutar_toplam_satiri_sanilmaz(bos):
    with pytest.MonkeyPatch.context() as mp:
        r = _s109(mp, [_odeme("01.06.2026", 0), _toplam(bos)])                     # boş tutar 0 sayılıp "0 = 0" diye ayrılmamalı
        assert len(r["satirlar"]) == 2 and r["satirlar"][1][1] is None and "KISMİ" in r["mesaj"]
        r = _s109(mp, [_odeme("01.06.2026", 125), _odeme("02.06.2026", bos), _toplam(125)])
        assert len(r["satirlar"]) == 3 and "KISMİ" in r["mesaj"] and "tarihsiz satır" in r["mesaj"]


def test_tr_sayi_binlik_ve_yuvarlama():
    t = emukellef._tr_sayi
    assert t("96.035,95") == 96035.95 and t("3.500") == 3500.0 and t("3.500,00 TRY") == 3500.0 and t("1.234.567") == 1234567.0
    assert t("0.125") == 0.13 and t("12.5") == 12.5                # baştaki 0: binlik değil ondalık (kdv_kar.sayi_coz ile aynı)
    assert t("1,005") == 1.01 and t(2.675) == 2.68 and t(1.005) == 1.01            # yarım kuruş yukarı (float round 1.0 / 2.67 verirdi)
    assert t("") == 0.0 and t(None) == 0.0 and t("null") == 0.0 and t(7) == 7.0
    assert t("abc") is None and t("-") is None and t("1.2.3") is None and t(float("nan")) is None


# ------------------------------------------------------------------ Luca GİB'den Getir: Aralık dönemi, Ocak aralığı yeni dönemde
def _getir(monkeypatch, donemler, asil="2", ay=12, yil=2025, donus=None, gecis_hatasi=None):
    """donemler: {donem_id: (bas, bit)}; firma_sec ayı içeren dönemi döner, yoksa LucaHatasi. donus: asıl döneme dönüşte dönen kimlik."""
    i = tarayici.Isci.__new__(tarayici.Isci)
    for ad, d in {"salt_okuma": False, "ctx": object(), "_log": lambda *a, **k: None, "_iptal_mi": lambda: False}.items():
        monkeypatch.setattr(i, ad, d, raising=False)
    istenen, secilen = [], []

    def tarih(s):
        return luca_sorgu._donem_tarihi({"t": s}, "t")

    def firma_sec(pg, sid, y, a, *args, **kw):
        secilen.append((y, a))
        if (y, a) == (yil, ay):
            return donus or asil
        if gecis_hatasi is not None:
            raise gecis_hatasi
        for did, (b, e) in donemler.items():
            if tarih(b) <= date(y, a, 1) <= tarih(e):
                return did
        raise luca.DonemYok(f"Luca'da {a:02d}/{y} ayını içeren mali dönem bulunamadı.")
    monkeypatch.setattr(luca, "firma_sec", firma_sec)
    monkeypatch.setattr(luca, "donem_bilgisi", lambda ctx, pg, sid, did: {"donem_bas": donemler[did][0], "donem_bit": donemler[did][1]})
    monkeypatch.setattr(luca, "ae_belge_ekrani", lambda pg, sid, did, tur: did)
    monkeypatch.setattr(luca, "ae_getir", lambda pg, fr, tur, sid, did, bas, bit, *a, **k:
                        istenen.append((did, fr, bas, bit)) or {"kaydedilen": 1, "kayitli": 0, "tamam": True, "not": ""})
    return i, istenen, secilen


def test_getir_aralik_doneminde_ocak_yeni_yil_doneminde_getirilir(monkeypatch):
    i, istenen, secilen = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025"), "3": ("01/01/2026", "31/12/2026")})
    r = i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert istenen == [("2", "2", date(2025, 12, 1), date(2025, 12, 31)), ("3", "3", date(2026, 1, 1), date(2026, 1, 15))]
    assert r["tam"] and not r["eksik"] and not r["sorun"] and r["yeni"] == 2
    assert secilen == [(2026, 1), (2025, 12)]                      # yeni döneme geçildi ve ASIL döneme dönüldü
    assert "01.01.2026–31.12.2026 mali döneminde" in r["not"]


def test_getir_yeni_yil_donemi_yoksa_eksik_kalir_sorun_olmaz(monkeypatch):
    i, istenen, secilen = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")})
    r = i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert [x[2:] for x in istenen] == [(date(2025, 12, 1), date(2025, 12, 31))]
    assert r["tam"] and r["eksik"] and not r["sorun"] and "mali dönem açılmamış" in r["not"] and "beklemekle düzelmez" in r["not"]
    assert secilen[-1] == (2025, 12)                               # geçiş denemesi başarısız olsa da asıl dönem doğrulanır


def test_getir_donem_gecisinde_gecici_hata_donem_yok_sayilmaz(monkeypatch):
    i, istenen, _ = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")}, gecis_hatasi=luca.LucaHatasi("HTTP 503"))
    r = i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert len(istenen) == 1 and r["eksik"] and not r["sorun"]
    assert "geçilemedi (HTTP 503)" in r["not"] and "açılmamış" not in r["not"] and "beklemekle" not in r["not"]


def test_getir_asil_doneme_donulemezse_hata_cagirana_cikar(monkeypatch):
    i, istenen, _ = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025"), "3": ("01/01/2026", "31/12/2026")}, donus="9")
    with pytest.raises(luca.LucaHatasi, match="geri dönülemedi"):
        i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert len(istenen) == 2
    kayit = i.__dict__["_getir_onbellek"][("1", 2025, 12, "efatura")][1]           # yapılan getirme saklandı: yeniden başlatılmaz
    assert kayit["tam"] and not kayit["eksik"]


def test_getir_iptal_donus_hatasiyla_maskelenmez(monkeypatch):
    i, _, secilen = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")}, donus="9", gecis_hatasi=luca.Iptal("İptal edildi."))
    with pytest.raises(luca.Iptal):                                # asıl döneme dönüş de başarısız: yine İptal yayılır
        i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert secilen[-1] == (2025, 12)                               # dönüş yine de denendi


def test_getir_donem_gecisinde_iptal_ve_kilit_donem_yok_sayilmaz(monkeypatch):
    i, _, _ = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")}, gecis_hatasi=luca.Iptal("İptal edildi."))
    with pytest.raises(luca.Iptal):
        i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    # kilitli ekran: "dönem açılamadı" diye geçilmez; mevcut yoldaki gibi SORUN olur (çağıran oturumu denetleyip yeniden giriş ister)
    i, _, _ = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")}, gecis_hatasi=luca.LucaKilitli("ekran kilitli"))
    r = i._luca_getir(None, "1", "2", "efatura", 12, 2025, "x")
    assert r["sorun"] and not r["tam"] and "ekran kilitli" in r["not"] and "açılmamış" not in r["not"]


def test_getir_esmm_de_yeni_donemde(monkeypatch):
    i, istenen, _ = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025"), "3": ("01/01/2026", "31/12/2026")})
    r = i._luca_getir(None, "1", "2", "gib_esmm_alis", 12, 2025, "x", son_gun=luca_sorgu.ESMM_SON_GUN)
    assert istenen[-1] == ("3", "3", date(2026, 1, 1), date(2026, 1, 10)) and not r["eksik"]


def test_getir_yil_ici_ayda_donem_degismez(monkeypatch):
    i, istenen, secilen = _getir(monkeypatch, {"2": ("01/01/2025", "31/12/2025")}, ay=10)
    r = i._luca_getir(None, "1", "2", "efatura", 10, 2025, "x")
    assert len(istenen) == 2 and not secilen and r["tam"] and not r["eksik"]


# ------------------------------------------------------------------ AE: ETTN'siz kopya, kebirde elle kayıtlı fatura
def _ae(no, ettn="", kaynak="TÜRMOB", fis="", vkn="1234567890"):
    return ["05.11.2026", no, vkn, "X", "Fatura", kaynak, "Onaylandı", fis, "", ettn]


def test_ae_tekillestir_ettnsiz_kopya_gruba_katilir_ve_ettn_korunur():
    t, m, iki = luca_sorgu.ae_tekillestir([_ae("A1", "", "TÜRMOB", fis="55", vkn="123456789"), _ae("A1", "e1", "GİB e-fatura", vkn="0123456789"),
                                           _ae("B2", "e2")])
    assert m == 1 and len(t) == 2 and not iki
    a = [r for r in t if r[1] == "A1"][0]
    assert a[7] == "55" and a[9] == "e1" and len(a) == 10          # fişli (ETTN'siz) satır tutuldu, grubun ETTN'si kaybolmadı
    t, m, _ = luca_sorgu.ae_tekillestir([_ae("A1", "e1"), _ae("A1", "")])           # ETTN'siz satır sonra da gelse aynı
    assert m == 1 and t[0][9] == "e1"


def test_ae_tekillestir_ettnsiz_iki_adayda_ayri_kalir():
    t, m, _ = luca_sorgu.ae_tekillestir([_ae("A1", "e1"), _ae("A1", "e2"), _ae("A1", "")])
    assert m == 0 and len(t) == 3                                  # hangi belgenin kopyası olduğu belli değil


def test_ae_kebirde_elle_kayitli_fatura():
    kebir = [["başlık"], ["600", "SATIŞ", "2026-11-30", 1097.0, 1044.0, "abc2026000000006", "", "600.01", "DENEME", "", 0, 7500]]
    ev = luca_sorgu.kebir_evraklari(kebir)
    tablo = [_ae(f"ABC202600000000{n}", f"e{n}", fis=str(n)) for n in range(1, 6)] + [_ae("ABC2026000000006", "e6")]
    kol, t = luca_sorgu.ae_kebir_kolonu(["k"] * 10, tablo, ev)
    assert kol[-1] == "Kebirde fiş" and len(kol) == 11 and all(len(r) == 11 for r in t)
    assert t[5][10] == "1044" and all(r[10] == "" for r in t[:5]) and t[5][:10] == tablo[5]
    m = luca_sorgu.ae_fis_ozeti(t, True)
    assert "5 muhasebeleşmiş (AE fiş no)" in m and "1 belge AE'de fiş no boş ama KEBİRDE" in m and "ABC2026000000006 (fiş 1044)" in m
    assert "; 0 muhasebeleşmemiş" in m and "belgeyle doğrulayın" in m
    kol, t = luca_sorgu.ae_kebir_kolonu(["k"] * 10, tablo, {})                      # kebir var, evrak no yok
    assert "; 1 muhasebeleşmemiş (AE fiş no boş, kebirde evrak no yok)" in luca_sorgu.ae_fis_ozeti(t, True)
    kol, t = luca_sorgu.ae_kebir_kolonu(["k"] * 10, tablo, None)                    # kebir bu koşuda yok
    m = luca_sorgu.ae_fis_ozeti(t, False)
    assert "5 muhasebeleşmiş, 1 muhasebeleşmemiş" in m and "kebir bu koşuda yok" in m and t[5][10] == ""


def test_ae_kebir_kolonu_fisli_belgeye_yazilmaz():
    kol, t = luca_sorgu.ae_kebir_kolonu(["k"] * 10, [_ae("A1", "e1", fis="7")], {"A1": {"99"}})
    assert t[0][10] == ""                                          # AE fişi zaten var: kebir adayı aranmaz


# ------------------------------------------------------------------ fatura dökümü birleşimi ve --ae-getir-yok
def test_luca_on_birlestir_ortak_anahtar():
    def kayit(vkn, no="A1"):
        return {"no": no, "satici_vkn": vkn, "ettn": "e", "durum": "XML var"}
    kayitlar, s = [kayit("123456789")], {}
    tarayici.Isci._luca_on_birlestir({"kayitlar": [kayit("0123456789"), kayit("0123456789", " a1 "), kayit("0123456789", "B2")],
                                      "xml_var": 3, "xml_yok": 0, "not": ""}, s, kayitlar)
    assert [k["no"] for k in kayitlar] == ["A1", "B2"] and "1 belge yalnız Luca'da var" in s["mesaj"]


def test_fatura_getir_acik_iki_secenege_bagli():
    f = tarayici.Isci._fatura_getir_acik
    assert f({}) and f({"earsiv_gib": True, "ae_getir": True})
    assert not f({"earsiv_gib": False, "ae_getir": True}) and not f({"earsiv_gib": True, "ae_getir": False})
    assert "fatura" in komut.AE_GETIR_YOK_YARDIM and "--gib-yok" in komut.AE_GETIR_YOK_YARDIM
