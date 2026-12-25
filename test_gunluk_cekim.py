"""25.12.2026: günlük artımlı fatura çekme (gunluk_cekim.py, emukellef aralik=, tarayici._g_gunluk_cek). Çevrimdışı: ağ ve Luca
çağrıları taklit edilir; durum dosyası geçici klasördedir."""
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

import emukellef
import gunluk_cekim as gc
import luca
import tarayici

G = date(2026, 12, 25)


@pytest.fixture(autouse=True)
def durum_dosyasi(tmp_path, monkeypatch):
    monkeypatch.setattr(gc, "DOSYA", tmp_path / "gunluk_cekim.json")


# ------------------------------------------------------------------ aralık hesabı
def test_ilk_calistirma_onceki_ayin_birinden_baslar():
    assert gc.aralik(None, G, "efatura") == (date(2026, 11, 1), date(2026, 12, 24), None)
    assert gc.aralik(None, G, "earsiv") == (date(2026, 11, 1), date(2026, 12, 22), None)
    assert gc.aralik(None, date(2027, 1, 5), "efatura")[0] == date(2026, 12, 1)


def test_sonraki_calistirma_ortusmeyle_baslar():
    assert gc.aralik(date(2026, 12, 23), G, "efatura") == (date(2026, 12, 9), date(2026, 12, 24), None)    # 15 gün geriden
    assert gc.aralik(date(2026, 12, 21), G, "earsiv") == (date(2026, 12, 15), date(2026, 12, 22), None)    # 7 gün geriden
    # aynı gün ikinci kez: yine örtüşme penceresi (boş aralık olmaz)
    assert gc.aralik(date(2026, 12, 24), G, "efatura") == (date(2026, 12, 10), date(2026, 12, 24), None)


def test_uzun_arada_sinir_ve_atlanan_bildirilir():
    bas, bit, atlanan = gc.aralik(date(2026, 8, 1), G, "efatura")          # ~145 gün ara
    assert (bit - bas).days == gc.EN_COK_GUN - 1 and bit == date(2026, 12, 24)
    assert atlanan == (date(2026, 8, 2), bas - timedelta(days=1))          # sorgulanmayan günler açıkça döner
    # 45 günlük arada sınır işlemez: hiçbir gün atlanmaz (örtüşmeyle başlar)
    bas, bit, atlanan = gc.aralik(date(2026, 11, 10), G, "earsiv")
    assert bas == date(2026, 11, 4) and atlanan is None


def test_parcalar_ve_emk_cagrilari():
    assert gc.parcalar(date(2026, 12, 28), date(2027, 1, 3)) == [(2026, 12, date(2026, 12, 28), date(2026, 12, 31)),
                                                                 (2027, 1, date(2027, 1, 1), date(2027, 1, 3))]
    # e-arşiv: her GİB günü hem kendi ayının hem önceki ayın sorgusunda (ay geçişinde geç düşen belge doğru aya gider)
    assert gc.emk_cagrilari(date(2026, 12, 28), date(2027, 1, 3), "earsiv") == [
        (2026, 11, date(2026, 12, 28), date(2026, 12, 31)),
        (2026, 12, date(2026, 12, 28), date(2027, 1, 3)),
        (2027, 1, date(2027, 1, 1), date(2027, 1, 3))]
    # ilk çalıştırmada başlangıç ayından önceki ay eklenmez
    assert [c[:2] for c in gc.emk_cagrilari(date(2026, 11, 1), date(2026, 12, 22), "earsiv", onceki_ay=False)] == [(2026, 11), (2026, 12)]
    assert gc.emk_cagrilari(date(2026, 12, 28), date(2027, 1, 3), "efatura") == gc.parcalar(date(2026, 12, 28), date(2027, 1, 3))


def test_son_tam_gun():
    b, e = date(2026, 12, 28), date(2027, 1, 3)
    tam = [(b, date(2026, 12, 31), date(2026, 12, 31)), (b, e, e), (date(2027, 1, 1), e, e)]
    assert gc.son_tam_gun(b, e, tam) == e
    yarim = [tam[0], (b, e, date(2027, 1, 1)), tam[2]]                    # bir çağrı 01.01'de kaldı
    assert gc.son_tam_gun(b, e, yarim) == date(2027, 1, 1)
    assert gc.son_tam_gun(b, e, [tam[0], (b, e, None), tam[2]]) is None   # bir çağrı hiç sorgulayamadı: ilerleme yok
    assert gc.son_tam_gun(b, e, [tam[0], tam[1], (date(2027, 1, 1), e, None)]) == date(2026, 12, 31)


def test_zamani_geldi():
    a = {"gunluk_cekim": True, "gunluk_cekim_saat": "08:30"}
    assert not gc.zamani_geldi(a, datetime(2026, 12, 25, 8, 29))
    assert gc.zamani_geldi(a, datetime(2026, 12, 25, 8, 30))
    assert gc.zamani_geldi(a, datetime(2026, 12, 25, 17, 0))              # program geç açıldı: aynı gün yine çalışır
    assert not gc.zamani_geldi({**a, "gunluk_cekim": False}, datetime(2026, 12, 25, 9, 0))
    assert not gc.zamani_geldi({**a, "gunluk_cekim_son": "2026-12-25"}, datetime(2026, 12, 25, 9, 0))     # bugün tamamlandı
    assert gc.zamani_geldi({**a, "gunluk_cekim_son": "2026-12-24"}, datetime(2026, 12, 25, 9, 0))
    # yarıda kalan deneme: 60 dk dolmadan yinelenmez, dolunca yinelenir
    assert not gc.zamani_geldi({**a, "gunluk_cekim_deneme": "2026-12-25T08:31:00"}, datetime(2026, 12, 25, 9, 0))
    assert gc.zamani_geldi({**a, "gunluk_cekim_deneme": "2026-12-25T08:31:00"}, datetime(2026, 12, 25, 9, 32))
    assert gc.saat_coz("bozuk") == (8, 30) and gc.saat_coz("23:55") == (23, 55) and gc.saat_coz("24:00") == (8, 30)


def test_durum_dosyasi_ilerler_geri_gitmez_luca_atlama():
    k = gc.firma_anahtari("https://ornek.emukellef.org/", 7)
    assert k == "ornek.emukellef.org|7" and gc.firma_durumu(k) == {}
    gc.ilerlet(k, "earsiv", date(2026, 12, 20))
    gc.ilerlet(k, "earsiv", date(2026, 12, 18))                           # geriye gitmez
    gc.ilerlet(k, gc.luca_kaynagi("gib_ebelge_satis"), date(2026, 12, 22))
    kayit = gc.firma_durumu(k)
    assert gc.son_tarih(kayit, "earsiv") == date(2026, 12, 20) and gc.son_tarih(kayit, "luca:gib_ebelge_satis") == date(2026, 12, 22)
    assert gc.son_tarih(kayit, "efatura_gelen") is None
    gc.ilerlet(k, luca_atla="gib_ebelge_satis", bugun=G)
    kayit = gc.firma_durumu(k)
    assert gc.luca_atlanir(kayit, "gib_ebelge_satis", G) == G + timedelta(days=gc.ATLA_GUN)
    assert gc.luca_atlanir(kayit, "gib_ebelge_satis", G + timedelta(days=gc.ATLA_GUN)) is None            # süre doldu
    assert gc.luca_atlanir(kayit, "gib_efatura_alis", G) is None
    gc.ilerlet(k, luca_ac="gib_ebelge_satis")
    assert "luca_atla" not in gc.firma_durumu(k)
    gc.DOSYA.write_text("bozuk", encoding="utf-8")                        # bozuk dosya boş sayılır
    assert gc.oku() == {"firmalar": {}}


# ------------------------------------------------------------------ emukellef: aralik
def test_e_fatura_aralik_gib_sorgusunu_daraltir(monkeypatch):
    formlar = []
    monkeypatch.setattr(emukellef, "_json_tekrarli", lambda ctx, sayfa, yol, form: formlar.append(form) or {"success": True, "data": []})
    monkeypatch.setattr(emukellef, "_efatura_liste", lambda *a: [])
    bilgi = {}
    s = emukellef.e_fatura(None, 1, 12, 2026, gunluk=lambda m: None, bilgi=bilgi, bugun=G, aralik=(date(2026, 12, 9), date(2026, 12, 24)))
    assert formlar[0]["tarih_baslangic"] == "09.12.2026" and formlar[0]["tarih_bitis"] == "24.12.2026"
    assert bilgi["gib_bitis"] == date(2026, 12, 24) and "ay bitince" not in s["mesaj"]
    # aralık ay sınırıyla ve dünle kırpılır
    formlar.clear()
    emukellef.e_fatura(None, 1, 12, 2026, gunluk=lambda m: None, bilgi=bilgi, bugun=G, aralik=(date(2026, 11, 20), date(2027, 1, 5)))
    assert formlar[0]["tarih_baslangic"] == "01.12.2026" and formlar[0]["tarih_bitis"] == "24.12.2026"
    # aralik verilmezse eski davranış: ayın 1'i – dün
    formlar.clear()
    emukellef.e_fatura(None, 1, 12, 2026, gunluk=lambda m: None, bugun=G)
    assert formlar[0]["tarih_baslangic"] == "01.12.2026"


def test_e_fatura_sorgu_basarisizsa_gib_bitis_yok(monkeypatch):
    monkeypatch.setattr(emukellef, "_json_tekrarli", lambda *a: {"success": False, "message": "GİB yanıt vermedi"})
    monkeypatch.setattr(emukellef, "_efatura_liste", lambda *a: [])
    bilgi = {}
    emukellef.e_fatura(None, 1, 12, 2026, gunluk=lambda m: None, bilgi=bilgi, bugun=G, aralik=(date(2026, 12, 9), date(2026, 12, 24)))
    assert "gib_bitis" not in bilgi


def _earsiv(monkeypatch, gun_yaniti, aralik, liste=()):
    """gun_yaniti(gün metni 'gg.aa.yyyy') -> documents yanıtı ya da Exception. Döner: (sonuç, bilgi, sorulan günler)."""
    sorulan = []

    def post(ctx, sayfa, yol, form, *a, **k):
        if yol.endswith("checkauth"):
            return {"success": True}
        if yol.endswith("documents"):
            sorulan.append(form["tarih"])
            y = gun_yaniti(form["tarih"], sorulan.count(form["tarih"]))
            if isinstance(y, Exception):
                raise y
            return y
        return {"success": True}                    # document_id (aktarım)
    monkeypatch.setattr(emukellef, "_post", post)
    monkeypatch.setattr(emukellef, "_json", lambda r, yol: r)
    monkeypatch.setattr(emukellef, "_earsiv_liste", lambda *a: list(liste))
    bilgi = {}
    s = emukellef.e_arsiv(None, 1, 12, 2026, gunluk=lambda m: None, bilgi=bilgi, bugun=G, aralik=aralik)
    return s, bilgi, sorulan


BOS = {"success": True, "data": {"result": []}}


def test_e_arsiv_aralik_yalniz_o_gunleri_sorar(monkeypatch):
    s, bilgi, sorulan = _earsiv(monkeypatch, lambda g, n: BOS, (date(2026, 12, 15), date(2026, 12, 22)))
    assert sorulan == [f"{g:02d}.12.2026" for g in range(15, 23)]
    assert bilgi["gib_bitis"] == date(2026, 12, 22) and "son 3 gün" not in s["mesaj"]
    # üst sınır: bugün − 3 gün
    _, bilgi, sorulan = _earsiv(monkeypatch, lambda g, n: BOS, (date(2026, 12, 20), date(2026, 12, 30)))
    assert sorulan[-1] == "22.12.2026" and bilgi["gib_bitis"] == date(2026, 12, 22)


def test_e_arsiv_ag_hatali_gun_erken_reddinden_sonra_da_yeniden_denenir(monkeypatch):
    """Eskiden: bir gün ağ hatasıyla sona bırakılır, sonraki bir gün GİB'in güncellik sınırına takılırsa döngü kesilir ve o gün
    sessizce atlanırdı. Şimdi yeniden denenir; yine olmazsa durum o günü GEÇMEZ."""
    erken = {"success": False, "message": "'Date' must be less than '2026/12/22'"}

    def yanit(g, n):
        if g == "18.12.2026":
            return TimeoutError("ağ") if n == 1 else BOS          # ilk denemede ağ hatası, ikincide başarılı
        return erken if g == "22.12.2026" else BOS
    s, bilgi, sorulan = _earsiv(monkeypatch, yanit, (date(2026, 12, 15), date(2026, 12, 22)))
    assert sorulan.count("18.12.2026") == 2                        # erken redden sonra yeniden denendi
    assert bilgi["gib_bitis"] == date(2026, 12, 21) and s["durum"] != "hata"

    def yanit2(g, n):
        if g == "18.12.2026":
            return TimeoutError("ağ")                              # iki denemede de ağ hatası
        return erken if g == "22.12.2026" else BOS
    s, bilgi, _ = _earsiv(monkeypatch, yanit2, (date(2026, 12, 15), date(2026, 12, 22)))
    assert bilgi["gib_bitis"] == date(2026, 12, 17) and s["durum"] == "hata"      # 18'i sorgulanamadı: 17'de kalır


def test_e_arsiv_gun_hatasinda_gib_bitis_o_gunden_once_kalir(monkeypatch):
    def yanit(g, n):
        return {"success": False, "message": "GİB servisi hata verdi"} if g == "17.12.2026" else BOS
    s, bilgi, _ = _earsiv(monkeypatch, yanit, (date(2026, 12, 15), date(2026, 12, 20)))
    assert bilgi["gib_bitis"] == date(2026, 12, 16) and s["durum"] == "hata"
    # "kayıt yok" yanıtı sorgulanmış sayılır
    s, bilgi, _ = _earsiv(monkeypatch, lambda g, n: {"success": False, "message": "Kayıt bulunamadı"}, (date(2026, 12, 15), date(2026, 12, 20)))
    assert bilgi["gib_bitis"] == date(2026, 12, 20)


# ------------------------------------------------------------------ işçi: _luca_getir aralik
def _isci(monkeypatch, getir_sonucu=None, oturum=True):
    i = tarayici.Isci.__new__(tarayici.Isci)
    gunluk = []
    for ad, d in {"salt_okuma": False, "ctx": object(), "_log": gunluk.append, "_iptal_mi": lambda: False, "luca": True,
                  "_luca_kontrol": lambda: oturum, "_luca_canli": lambda *a, **k: None, "_durum_bildir": lambda: None,
                  "_luca_guncelle": lambda sessiz=False: oturum, "_acik_mi": lambda: True, "oturum": True}.items():
        monkeypatch.setattr(i, ad, d, raising=False)
    cagri = []
    monkeypatch.setattr(luca, "firma_sec", lambda *a, **k: "2")
    monkeypatch.setattr(luca, "donem_bilgisi", lambda *a, **k: {"donem_bas": "01/01/2026", "donem_bit": "31/12/2026"})
    monkeypatch.setattr(luca, "ae_belge_ekrani", lambda pg, sid, did, tur: did)
    monkeypatch.setattr(luca, "luca_sayfasi", lambda ctx: SimpleNamespace(frame=lambda name: object()))
    monkeypatch.setattr(luca, "ae_getir", lambda pg, fr, tur, sid, did, bas, bit, *a, **k: cagri.append((tur, bas, bit)) or dict(
        getir_sonucu(tur) if callable(getir_sonucu) else (getir_sonucu or _TAMAM)))
    return i, cagri, gunluk


_TAMAM = {"tamam": True, "kaydedilen": 2, "kayitli": 1, "bulunan": 3, "hata": 0, "hatalar": [], "not": ""}
_KESILDI = {"tamam": False, "kaydedilen": 0, "kayitli": 0, "bulunan": 9, "hata": 9, "hatalar": [], "kesildi_sure": True,
            "not": "Luca 'GİB'den Getir' 5 dk'dır hiçbir belge kaydedemedi; işlem kesildi."}


def test_luca_getir_aralik_yalniz_o_gunleri_getirir_ve_bitis_doner(monkeypatch):
    i, cagri, _ = _isci(monkeypatch)
    r = i._luca_getir(None, "5", "2", "gib_efatura_alis", 12, 2026, "x", aralik=(date(2026, 12, 9), date(2026, 12, 24)))
    assert cagri == [("gib_efatura_alis", date(2026, 12, 9), date(2026, 12, 24))]         # sonraki ay aralığı eklenmedi
    assert r["tam"] and r["bitis"] == "2026-12-24" and r["yeni"] == 2 and not r["kesildi"]
    # farklı aralık ayrı önbellek kaydıdır (dünkü getirmenin sonucu bugünkü aralık için kullanılmaz)
    r = i._luca_getir(None, "5", "2", "gib_efatura_alis", 12, 2026, "x", aralik=(date(2026, 12, 10), date(2026, 12, 25)))
    assert len(cagri) == 2 and "onbellek" not in r


def test_luca_getir_mali_donem_kirparsa_bitis_kirpilmis_gundur(monkeypatch):
    i, cagri, _ = _isci(monkeypatch)
    monkeypatch.setattr(luca, "donem_bilgisi", lambda *a, **k: {"donem_bas": "01/01/2026", "donem_bit": "20/12/2026"})
    r = i._luca_getir(None, "5", "2", "gib_efatura_alis", 12, 2026, "x", aralik=(date(2026, 12, 9), date(2026, 12, 24)))
    assert cagri == [("gib_efatura_alis", date(2026, 12, 9), date(2026, 12, 20))] and r["bitis"] == "2026-12-20"


# ------------------------------------------------------------------ işçi: _g_gunluk_cek
FIRMA = {"ad": "Örnek", "klasor": "Ornek", "emukellef_id": 7, "vkn": "1234567890", "luca_sirket_id": "5", "luca_hesap": "ana"}


def _gorev(monkeypatch, i, sorgu=None, firma=None, bugun=G):
    """_sorgu_calistir taklidi: sorgu(anahtar, ay, yil, secim) -> sonuç sözlüğü. Döner: (bitti olayı, çağrılar)."""
    olaylar, cagri = [], []
    monkeypatch.setattr(tarayici.cikti, "firma_klasoru", lambda k: None)
    monkeypatch.setattr(emukellef, "oturum_var_mi", lambda ctx: True)
    monkeypatch.setattr(i, "_olay", lambda tur, veri=None: olaylar.append((tur, veri)), raising=False)

    def calistir(anahtar, f, ay, yil, secim, dosyalar, dokum_kayitlari=None):
        cagri.append((anahtar, yil, ay, secim["gib_aralik"], secim["ae_getir"], secim["earsiv_gib"], secim["pdf"]))
        if sorgu:
            return sorgu(anahtar, ay, yil, secim)
        return {"durum": "kayit_yok", "mesaj": "", "gunluk": {"gib_bitis": secim["gib_aralik"][1].isoformat(), "gib_yetki_yok": False,
                                                              "belge_hatasi": []}}
    monkeypatch.setattr(i, "_sorgu_calistir", calistir, raising=False)
    i._g_gunluk_cek(dict(firma or FIRMA), bugun=bugun)
    bitti = [v for t, v in olaylar if t == "gunluk_cek_bitti"]
    assert len(bitti) == 1
    return bitti[0], cagri


def _kayit():
    return gc.firma_durumu(gc.firma_anahtari(emukellef.ADRES, 7))


def test_gunluk_cek_ilk_calistirma_her_kaynagi_ilerletir(monkeypatch):
    i, luca_cagri, _ = _isci(monkeypatch)
    b, cagri = _gorev(monkeypatch, i)
    assert b["durum"] == "tamam" and not b["durdu"], b
    k = _kayit()
    assert k["efatura_gelen"] == k["efatura_giden"] == "2026-12-24" and k["earsiv"] == k["earsiv_giden"] == "2026-12-22"
    assert k["luca:gib_efatura_alis"] == "2026-12-24" and k["luca:gib_ebelge_satis"] == "2026-12-22"
    # Luca: 4 ekran x 2 ay parçası; E-Mükellef çağrılarında GİB açık, PDF ve Luca getirmesi kapalı (getirme ayrı adımda yapıldı)
    assert len(luca_cagri) == 8 and all(c[4:] == (False, True, False) for c in cagri)
    assert [c[:3] for c in cagri if c[0] == "earsiv"] == [("earsiv", 2026, 11), ("earsiv", 2026, 12)]
    # ertesi gün: yalnız örtüşme penceresi
    luca_cagri.clear()
    b, cagri = _gorev(monkeypatch, i, bugun=G + timedelta(days=1))
    assert [c[3] for c in cagri if c[0] == "efatura_gelen"] == [(date(2026, 12, 10), date(2026, 12, 25))]
    assert [c[:3] for c in cagri if c[0] == "earsiv"] == [("earsiv", 2026, 11), ("earsiv", 2026, 12)]      # önceki ay + kendi ayı
    assert ("gib_ebelge_alis", date(2026, 12, 16), date(2026, 12, 23)) in luca_cagri


def test_gunluk_cek_luca_kapaliyken_emukellef_ilerler_luca_ilerlemez(monkeypatch):
    i, luca_cagri, _ = _isci(monkeypatch, oturum=False)
    b, cagri = _gorev(monkeypatch, i)
    k = _kayit()
    assert not luca_cagri and k["efatura_gelen"] == "2026-12-24" and not any(a.startswith("luca:") for a in k)
    assert b["durum"] == "tamam" and any(x["durum"] == "atlandı" for x in b["satirlar"])
    # Luca açılınca kendi kaldığı yerden (ilk çalıştırma aralığından) sürer: boşluk kalmaz
    i2, luca_cagri2, _ = _isci(monkeypatch)
    _gorev(monkeypatch, i2, bugun=G + timedelta(days=1))
    assert ("gib_efatura_alis", date(2026, 11, 1), date(2026, 11, 30)) in luca_cagri2


def test_gunluk_cek_hic_kaydedemeyen_luca_ekrani_atlanir(monkeypatch):
    i, luca_cagri, _ = _isci(monkeypatch, getir_sonucu=lambda tur: _KESILDI if tur == "gib_ebelge_satis" else _TAMAM)
    b, _ = _gorev(monkeypatch, i)
    k = _kayit()
    assert b["durum"] == "hata" and "luca:gib_ebelge_satis" not in k and k["luca_atla"] == {"gib_ebelge_satis": "2027-01-01"}
    assert k["luca:gib_ebelge_alis"] == "2026-12-22" and k["earsiv_giden"] == "2026-12-22"     # öbür kaynaklar etkilenmez
    luca_cagri.clear()
    b, _ = _gorev(monkeypatch, i, bugun=G + timedelta(days=1))                                  # ertesi gün o ekran denenmez
    assert not any(c[0] == "gib_ebelge_satis" for c in luca_cagri) and b["durum"] == "tamam"


def test_gunluk_cek_basarisiz_sorgu_durumu_ilerletmez(monkeypatch):
    i, _, _ = _isci(monkeypatch)

    def sorgu(anahtar, ay, yil, secim):
        if anahtar == "earsiv" and ay == 12:        # Aralık çağrısı 18'inde kaldı
            return {"durum": "hata", "mesaj": "GİB hatası", "gunluk": {"gib_bitis": "2026-12-18", "gib_yetki_yok": False, "belge_hatasi": []}}
        if anahtar == "efatura_giden":              # GİB sorgusu hiç yapılamadı
            return {"durum": "hata", "mesaj": "yanıt yok", "gunluk": {"gib_bitis": None, "gib_yetki_yok": False, "belge_hatasi": []}}
        return {"durum": "veri", "mesaj": "", "gunluk": {"gib_bitis": secim["gib_aralik"][1].isoformat(), "gib_yetki_yok": False,
                                                         "belge_hatasi": []}}
    b, _ = _gorev(monkeypatch, i, sorgu)
    k = _kayit()
    assert b["durum"] == "hata" and k["earsiv"] == "2026-12-18" and "efatura_giden" not in k and k["efatura_gelen"] == "2026-12-24"
    assert {x["kaynak"] for x in b["satirlar"] if x["durum"] == "hata"} == {"Gelen E-Arşiv Faturalar", "Giden E-Faturalar"}


def test_gunluk_cek_oturum_duserse_durur(monkeypatch):
    i, _, _ = _isci(monkeypatch)

    def sorgu(anahtar, ay, yil, secim):
        raise emukellef.OturumYok("oturum düştü")
    b, cagri = _gorev(monkeypatch, i, sorgu)
    assert b["durdu"] == "E-Mükellef oturumu kapalı" and b["durum"] == "hata" and len(cagri) == 1 and i.oturum is False
    assert not any(not a.startswith("luca") and a != "son" for a in _kayit())                   # E-Mükellef durumu ilerlemedi


def test_gunluk_cek_ikinci_hesap_firmasinda_luca_getirmesi_yok(monkeypatch):
    i, luca_cagri, _ = _isci(monkeypatch)
    b, cagri = _gorev(monkeypatch, i, firma={**FIRMA, "luca_hesap": "ikinci"})
    assert not luca_cagri and cagri and b["durum"] == "tamam"


def test_kuyrukta_iptal_edilen_gorev_baslamaz():
    kaynak = open(tarayici.__file__, encoding="utf-8").read()
    assert '"firma_bilgi", "gunluk_cek"):' in kaynak          # Durdur'dan sonra kuyruktaki günlük çekim başlamaz


# ------------------------------------------------------------------ inceleme bulguları (25.12.2026)
def test_aralik_ust_sinir_gece_yarisi_sonrasi():
    # gece 00:00–03:00: GİB'in e-arşiv son günü yerel tarihe göre bir gün geride; aralık oraya kadar hesaplanır
    assert gc.aralik(None, G, "earsiv", ust=date(2026, 12, 21))[1] == date(2026, 12, 21)
    assert gc.aralik(None, G, "earsiv", ust=date(2026, 12, 23))[1] == date(2026, 12, 22)


def test_e_arsiv_dogrulama_listesi_alinamazsa_gib_bitis_silinir(monkeypatch):
    dolu = {"success": True, "data": {"result": [{"documentNumber": "A1", "sellerTaxNumber": "1000000001"}]}}
    cagri = []

    def liste(*a):
        cagri.append(1)
        if len(cagri) > 2:                          # GİB sorgusundan SONRAKİ liste isteği (doğrulama) zaman aşımına uğrar
            raise TimeoutError("liste")
        return []
    monkeypatch.setattr(emukellef, "_post", lambda ctx, sayfa, yol, form, *a, **k: (
        {"success": True} if not yol.endswith("documents") else dolu))
    monkeypatch.setattr(emukellef, "_json", lambda r, yol: r)
    monkeypatch.setattr(emukellef, "_earsiv_liste", liste)
    bilgi = {}
    s = emukellef.e_arsiv(None, 1, 12, 2026, gunluk=lambda m: None, bilgi=bilgi, bugun=G, aralik=(date(2026, 12, 20), date(2026, 12, 22)))
    assert s["durum"] == "hata" and "gib_bitis" not in bilgi


def test_durum_dosyasi_okunamazsa_uzerine_yazilmaz(monkeypatch):
    k1, k2 = "a|1", "a|2"
    gc.ilerlet(k1, "earsiv", date(2026, 12, 20))
    asil = gc.DOSYA.read_text(encoding="utf-8")
    monkeypatch.setattr(gc.time, "sleep", lambda s: None)
    monkeypatch.setattr(type(gc.DOSYA), "read_text", lambda self, **k: (_ for _ in ()).throw(PermissionError("kilitli")))
    with pytest.raises(OSError):
        gc.ilerlet(k2, "earsiv", date(2026, 12, 21))
    monkeypatch.undo()
    assert json.loads(asil)["firmalar"].keys() == {"a|1"}


def test_gunluk_cek_luca_donemi_olmayan_ay_sonraki_aylari_engellemez(monkeypatch):
    i, luca_cagri, _ = _isci(monkeypatch)

    def firma_sec(pg, sid, yil, ay, *a, **k):
        if ay == 11:
            raise luca.DonemYok("Kasım dönemi yok")
        return "2"
    monkeypatch.setattr(luca, "firma_sec", firma_sec)
    b, _ = _gorev(monkeypatch, i)
    k = _kayit()
    assert k["luca:gib_efatura_alis"] == "2026-12-24" and {c[1].month for c in luca_cagri} == {12}
    assert b["durum"] == "tamam" and any("11/2026" in x["mesaj"] for x in b["satirlar"])
