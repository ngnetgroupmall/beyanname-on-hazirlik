"""18.12.2026 denetiminde bulunan hataların testleri. Çevrimdışı: ağ, Luca ve pencere çağrıları taklit edilir; veriler uydurmadır."""
import json
import sys
from datetime import date
from types import SimpleNamespace

import pytest

import emukellef
import guncelle
import kdv_kar
import komut
import luca_sorgu
import onhazirlik
from test_giris_cikis import SahteYanit, adres, satir as gc_satir  # noqa: F401  (adres: otomatik çalışan düzenek)


# ------------------------------------------------------------------ e-fatura: GİB bitiş tarihi bugünden önce olmalı
def _efatura(monkeypatch, bugun, ay=12, yil=2026):
    formlar = []
    monkeypatch.setattr(emukellef, "_json_tekrarli", lambda c, s, y, form: formlar.append(form) or {"success": True, "data": {"notfound": True}})
    monkeypatch.setattr(emukellef, "_efatura_liste", lambda *a: [])
    return emukellef.e_fatura(None, 1, ay, yil, gunluk=lambda m: None, bugun=bugun), formlar


def test_efatura_icinde_bulunulan_ay_dune_kadar_sorgulanir(monkeypatch):
    s, f = _efatura(monkeypatch, date(2026, 12, 14))
    assert f[0]["tarih_baslangic"] == "01.12.2026" and f[0]["tarih_bitis"] == "13.12.2026"
    assert s["durum"] != "hata" and "ay bitince tekrar" in s["mesaj"]


def test_efatura_bitmis_ay_tam_sorgulanir(monkeypatch):
    s, f = _efatura(monkeypatch, date(2026, 12, 1), ay=11)
    assert f[0]["tarih_bitis"] == "30.11.2026" and "ay bitince" not in s["mesaj"]


def test_efatura_ayin_biri_gib_sorgusu_yapilmaz(monkeypatch):
    s, f = _efatura(monkeypatch, date(2026, 12, 1))
    assert not f and "henüz oluşmadı" in s["mesaj"] and s["durum"] == "hata"


# ------------------------------------------------------------------ SGK giriş/çıkış listesi
def _liste(monkeypatch, yanitlar, midler, parca=200):
    it = iter(yanitlar)
    monkeypatch.setattr(emukellef, "GIRIS_CIKIS_PARCA", parca)

    def post(*a):
        d = next(it)
        return SahteYanit({"recordsFiltered": len(d), "data": d})
    monkeypatch.setattr(emukellef, "_post", post)
    return emukellef.ise_giris_cikis_liste(None, midler, 11, 2026)


def test_giris_cikis_baska_ay_ve_mukerrer_hata(monkeypatch):
    iyi = gc_satir("1", 5, "İşe Giriş", "02.11.2026")
    k, h = _liste(monkeypatch, [[iyi, iyi, gc_satir("2", 5, "İşe Giriş", "02.12.2025")]], [5])
    assert [x["id"] for x in k] == ["1"] and len(h) == 2 and any("iki kez" in x for x in h) and any("ay dışında" in x for x in h)


def test_giris_cikis_ikinci_istek_ilkini_dondururse_durur(monkeypatch):
    ilk = [gc_satir("1", 5, "İşe Giriş", "02.11.2026")]
    with pytest.raises(RuntimeError):
        _liste(monkeypatch, [ilk, ilk], [5, 6], parca=1)


# ------------------------------------------------------------------ KDV2 hesap adı, e-SMM kimliği
def test_gelir_vergisi_tevkifati_kdv2_degil():
    t = kdv_kar._tevkifat_adi
    for ad in ("SERBEST MESLEK GELİR VERGİSİ TEVKİFATI", "Kira Tevkifatı", "Ücret Gelir Vergisi Tevkifatı", "STOPAJ TEVKİFATI"):
        assert not t(ad), ad
    for ad in ("ÖDENECEK TEVKİFAT", "ÖD. KDV2 TEVKİFAT", "SORUMLU SIFATINA AİT KDV", "Kira KDV Tevkifatı", "Tevkifat KDV"):
        assert t(ad), ad


def test_ayni_numarali_iki_esmm_karismaz():
    def b(ettn, vkn):
        return {"belge_numarasi": "GIB2026000000001", "belge_tarihi": "05/11/2026", "alici_vkn_tckn": vkn, "alici_unvan_ad_soyad": vkn, "ettn": ettn}

    def d(stopaj):
        return {"toplam": stopaj * 5, "stopaj": stopaj, "kdv": {"20_0": stopaj}, "vergi": {"0003": stopaj, "0015": stopaj}, "tevkifat": {},
                "satirlar": [{"kdvOran": 20}]}
    for x, y in ((b("AAA#1", "1"), b("bbb", "2")), (b("", "1"), b("", "2"))):
        _, t = luca_sorgu.esmm_tablosu([x, y], {luca_sorgu.esmm_anahtari(x): d(2000), luca_sorgu.esmm_anahtari(y): d(5000)}, 11, 2026)
        assert sorted(r[7] for r in t) == [2000, 5000]


# ------------------------------------------------------------------ program arayüzü: ana oturumda yazma, eksik sayımı
@pytest.mark.parametrize("komut_, beklenen", [
    ({"tur": "luca", "durum": "calisiyor", "yazma": True}, True), ({"tur": "luca", "durum": "calisiyor", "yazma": False}, False),
    ({"tur": "luca", "durum": "bitti", "yazma": True}, False), (None, False)])
def test_ana_luca_yazmasi(komut_, beklenen):
    assert onhazirlik.Uygulama._ana_luca_yazmasi(SimpleNamespace(komut=komut_)) is beklenen


def test_toplu_kaydet_cikarilan_sorguyu_yazar():
    u = SimpleNamespace(toplu={"i": 0, "tur": "sorgu", "iptal": False, "sonuclar": [], "bitis": {"sayim": {"veri": 1}},
                               "plan": [{"ad": "Örnek", "not": "Luca firması tanımsız: Luca sorguları yok"}]})
    onhazirlik.Uygulama._toplu_kaydet(u)
    assert "EKSİK: Luca firması tanımsız" in u.toplu["sonuclar"][0][1]


def test_atlanan_mukellef_cikis_kodu():
    assert komut.cikis_kodu({"durum": "bitti", "bitis": {"eksik": 3}}) == 1 and komut.cikis_kodu({"durum": "bitti", "bitis": {"eksik": 0}}) == 0


# ------------------------------------------------------------------ güncelleyici: sıra ve sistem.py'siz açılış
def test_uygulama_sirasi_ve_geri_alma(tmp_path, monkeypatch):
    for ad in ("baslat.pyw", "guncelle.py", "luca.py"):
        (tmp_path / ad).write_text("ESKI = 1\n", encoding="utf-8")
    (tmp_path / "surum.json").write_text(json.dumps({"surum": "1", "dosyalar": {}}), encoding="utf-8")
    for a, b in (("KLASOR", tmp_path), ("YENI", tmp_path / "_yeni"), ("ONCEKI", tmp_path / "_onceki"), ("MANIFEST", tmp_path / "surum.json"),
                 ("GUNLUK", tmp_path / "gunluk.json"), ("VERI", tmp_path / "veri")):
        monkeypatch.setattr(guncelle, a, b)
    sira, asil = [], guncelle.os.replace

    def izle(a, b):
        if str(a).startswith(str(tmp_path / "_yeni")):
            sira.append(guncelle.Path(b).name)
        return asil(a, b)
    monkeypatch.setattr(guncelle.os, "replace", izle)
    yeni = {ad: b"YENI = 1\n" for ad in ("baslat.pyw", "guncelle.py", "luca.py", "sistem.py")}
    guncelle._uygula({"surum": "2", "dosyalar": {}}, yeni)
    assert sira == ["sistem.py", "luca.py", "baslat.pyw", "guncelle.py"]
    assert guncelle._geri_yukle(json.loads((tmp_path / "gunluk.json").read_text(encoding="utf-8"))) == []
    assert not (tmp_path / "sistem.py").exists() and (tmp_path / "baslat.pyw").read_text(encoding="utf-8") == "ESKI = 1\n"


@pytest.mark.skipif(sys.platform != "win32", reason="taşınabilir paket yalnız Windows'ta")
def test_guncelle_sistem_olmadan_acilir(tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.setitem(sys.modules, "sistem", None)            # import sistem -> ImportError
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    sp = importlib.util.spec_from_file_location("guncelle_yarim", guncelle.__file__)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    assert m.VERI == tmp_path / "KdvOnHazirlik"
    f = m.kilit_al()
    assert f is not None and m.kilit_al() is None
    f.close()


# ------------------------------------------------------------------ komut.py luca betik --dosya
def test_betik_goreli_yol(tmp_path, monkeypatch):
    betikler = tmp_path / "scripts" / "luca_betik"
    betikler.mkdir(parents=True)
    (betikler / "ornek.py").write_text("", encoding="utf-8")
    (tmp_path / "program").mkdir()
    monkeypatch.setattr(komut, "__file__", str(tmp_path / "program" / "komut.py"))
    monkeypatch.chdir(tmp_path / "program")
    for yol, var in (("scripts/luca_betik/ornek.py", True), ("ornek.py", True), ("luca_betik/ornek.py", True), ("scripts/luca_betik/yok.py", False),
                     ("baska/ornek.py", False), ("eski/luca_betik/ornek.py", False)):
        assert (komut._betik_yolu(yol) == (betikler / "ornek.py").resolve()) is var, yol
    monkeypatch.chdir(tmp_path)
    assert komut._betik_yolu("scripts/luca_betik/ornek.py") == (betikler / "ornek.py").resolve()


def test_esmm_unvan_izni_ayni_numarada_verilmez(monkeypatch):
    import inspect
    kaynak = inspect.getsource(luca_sorgu)
    assert "dogru -= supheli" in kaynak


# ------------------------------------------------------------------ işçi: Luca GİB'den Getir aralığı, belirsiz yazma, okunamayan SGK listesi
def _isci(monkeypatch, **ek):
    import tarayici
    i = tarayici.Isci.__new__(tarayici.Isci)
    olaylar = []
    for ad, d in {"salt_okuma": False, "ctx": object(), "luca_hesap": "ana", "_log": lambda *a, **k: None, "_iptal_mi": lambda: False,
                  "_olay": lambda t, v=None: olaylar.append((t, v)), "_acik_mi": lambda: True, "_durum_bildir": lambda: None,
                  "_luca_kontrol": lambda: True, **ek}.items():
        monkeypatch.setattr(i, ad, d, raising=False)
    return tarayici, i, olaylar


def _getir(monkeypatch, d_bas, d_bit, ay=10, yil=2025):
    t, i, _ = _isci(monkeypatch)
    istenen = []
    monkeypatch.setattr(t.luca, "donem_bilgisi", lambda *a: {"donem_bas": d_bas, "donem_bit": d_bit})
    monkeypatch.setattr(t.luca, "ae_belge_ekrani", lambda *a: None)
    monkeypatch.setattr(t.luca, "ae_getir", lambda pg, fr, tur, sid, did, bas, bit, *a, **k:
                        istenen.append((bas, bit)) or {"kaydedilen": 1, "kayitli": 0, "tamam": True, "not": ""})
    return i._luca_getir(None, "1", "2", "efatura", ay, yil, "x"), istenen


def test_getir_ay_ortasinda_baslayan_donem(monkeypatch):
    r, istenen = _getir(monkeypatch, "15/10/2025", "31/12/2025")
    assert istenen[0] == (date(2025, 10, 15), date(2025, 10, 31)) and len(istenen) == 2 and r["tam"] and not r["sorun"] and not r["eksik"]


def test_getir_beyan_ayi_donem_disinda_sorundur(monkeypatch):
    r, istenen = _getir(monkeypatch, "01/11/2025", "31/12/2025")
    assert len(istenen) == 1 and r["sorun"] and not r["tam"]


def test_getir_aralikta_sonraki_yil_atlanir_ama_sorun_degil(monkeypatch):
    # 25.12.2026: Ocak aralığı artık yeni yılın mali döneminde getirilir (test_inceleme_1225); o dönem Luca'da YOKSA atlanır
    import luca

    def firma_sec(pg, sid, yil, ay, *a, **k):
        if (yil, ay) == (2025, 12):
            return "2"                              # asıl döneme dönüş
        raise luca.DonemYok("Luca'da 01/2026 ayını içeren mali dönem bulunamadı.")
    monkeypatch.setattr(luca, "firma_sec", firma_sec)
    r, istenen = _getir(monkeypatch, "01/01/2025", "31/12/2025", ay=12)
    assert istenen == [(date(2025, 12, 1), date(2025, 12, 31))] and not r["sorun"] and r["eksik"]


@pytest.mark.parametrize("yazma", [True, False])
def test_ana_oturumda_yazma_hatasi_belirsizdir(monkeypatch, yazma):
    t, i, olaylar = _isci(monkeypatch)
    monkeypatch.setattr(t.luca, "luca_sayfasi", lambda ctx: object())

    def dolu(*a):
        raise OSError("disk dolu")
    monkeypatch.setattr(t.luca_islem, "calistir", dolu)
    i._g_luca_islem({"id": "k", "islem": "betik", "yazma": yazma})
    assert olaylar[-1][1]["ozet"]["belirsiz"] is yazma
    monkeypatch.setattr(t.luca, "luca_sayfasi", lambda ctx: None)          # Luca hiç açık değil: yazma başlamadı
    i._g_luca_islem({"id": "k", "islem": "betik", "yazma": yazma})
    assert olaylar[-1][1]["ozet"]["belirsiz"] is False


def test_okunamayan_sgk_listesi_bildirge_yok_demez(monkeypatch):
    t, i, olaylar = _isci(monkeypatch)
    monkeypatch.setattr(emukellef, "oturum_var_mi", lambda ctx: True)
    monkeypatch.setattr(emukellef, "ise_giris_cikis_liste", lambda *a, **k: ([], ["satır tanınmadı"]))
    i._g_giris_cikis_toplu([{"id": 2, "ad": "Deneme", "klasor": None, "vkn": "", "unvan": "Deneme"}], 11, 2026)
    b = olaylar[-1][1]
    assert b["durum"] == "hata" and "tanınmadı" in b["mesaj"] and "bildirge yok" not in b["mesaj"]
