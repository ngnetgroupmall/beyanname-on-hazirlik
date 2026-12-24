"""25.12.2026: Luca 'GİB'den Getir' beklemesi. 24.12.2026'da bir firmanın Kasım koşusunda giden e-arşiv getirmesi "0 yeni, 0 zaten
kayıtlı, 129 belge bulundu" durumunda iki kez 45'er dk bekledi: Luca GİB'den indiremediği her belge için hata mesajı basıp zinciri
sürdürdüğünden mesaj sayısına bakan durgunluk bekçisi çalışmadı; süreyle kesilen sonuç saklanmadığından öbür sorgu aynı getirmeyi
yeniden başlattı. Çevrimdışı: Luca çağrıları ve saat taklit edilir."""
from datetime import date

import luca
import luca_sorgu
import tarayici


class _Saat:
    """luca.time yerine: sleep saati ilerletir, gerçekte beklemez."""
    def __init__(self):
        self.t = 1_000_000.0

    def time(self):
        return self.t

    def sleep(self, sn):
        self.t += sn


def _kos(monkeypatch, durum, **kw):
    """durum(gecen_sn) -> ae_getir_durum sözlüğü. Döner: (sonuç, geçen sn, kesildi mi)."""
    saat, kesildi = _Saat(), []
    bas = saat.t
    monkeypatch.setattr(luca, "time", saat)
    monkeypatch.setattr(luca, "ae_getir_baslat", lambda *a, **k: "k")
    monkeypatch.setattr(luca, "ae_getir_kes", lambda pg, fr: kesildi.append(1))
    monkeypatch.setattr(luca, "ae_getir_durum", lambda fr, kimlik, *a: {
        "bitti": False, "adim": 0, "bulunan": None, "kaydedilen": 0, "kayitli": 0, "hata": 0, "bos_gun": 0, "hatalar": [],
        "kesildi": False, "son": "", "ayni_hata": 0, "son_hata": "", **durum(saat.t - bas)})
    gunluk = []
    r = luca.ae_getir(None, None, "gib_ebelge_satis", "1", "2", date(2026, 11, 1), date(2026, 11, 30), gunluk.append, **kw)
    return r, saat.t - bas, bool(kesildi), gunluk


def test_yalniz_hata_veren_kaydetme_asamasi_5_dakikada_kesilir(monkeypatch):
    def durum(t):                                   # her 20 sn'de bir belge: "kaydediliyor" bilgisi + aynı GİB hatası
        n = int(t // 20)
        return {"adim": 2 * n + 31, "bulunan": 129, "hata": n, "ayni_hata": n, "hatalar": ["x indirilemedi"][:n],
                "son_hata": "ETTN'li fatura indirilemedi. HATA: Gib servisinden veriler getirilirken hata oluştu!"}
    r, gecen, kesildi, gunluk = _kos(monkeypatch, durum)
    assert not r["tamam"] and r["kesildi_sure"] and kesildi
    assert 300 < gecen < 330                         # 45 dk değil
    assert "hiçbir belge kaydedemedi" in r["not"] and "aynı hatayı verdi" in r["not"] and "son hata: ETTN'li" in r["not"]
    assert any("129 belge bulundu, " in s and " hata…" in s for s in gunluk)      # ilerleme satırında hata sayısı


def test_belge_kaydediliyorsa_kesilmez(monkeypatch):
    def durum(t):
        n = int(t // 20)
        return {"adim": 2 * n, "bulunan": 60, "kaydedilen": min(n, 60), "bitti": n >= 60}
    r, gecen, kesildi, _ = _kos(monkeypatch, durum)
    assert r["tamam"] and r["kaydedilen"] == 60 and not kesildi and gecen >= 1200 and "kesildi_sure" not in r


def test_kayit_gelince_hata_serisi_sifirlanir(monkeypatch):
    def durum(t):                                   # 250 sn hata, bir kayıt, 250 sn hata, sonra kalanlar zaten kayıtlı
        n = int(t // 10)
        ikinci = t >= 260
        return {"adim": 2 * n, "bulunan": 80, "hata": n, "kayitli": (1 if ikinci else 0) + (20 if t >= 510 else 0),
                "ayni_hata": int((t - 260) // 10) if ikinci else n, "bitti": t >= 520, "hatalar": ["h"]}
    r, gecen, kesildi, _ = _kos(monkeypatch, durum)
    assert not kesildi and gecen >= 520 and "kesildi_sure" not in r
    assert not r["tamam"] and "hata verdi" in r["not"]              # hata olduğu için sonuç yine eksik sayılır (eski davranış)


def test_farkli_hatalarda_durgunluk_kurali_calismaz_toplam_sure_keser(monkeypatch):
    def durum(t):                                   # belgeye özgü farklı hatalar: art arda aynı hata sayısı eşiğin altında
        n = int(t // 20)
        return {"adim": 2 * n, "bulunan": 500, "hata": n, "ayni_hata": min(n, luca.AYNI_HATA_ESIGI - 1)}
    r, gecen, kesildi, _ = _kos(monkeypatch, durum, toplam_sn=900)
    assert kesildi and r["kesildi_sure"] and 900 < gecen < 930 and "15 dk içinde bitmedi" in r["not"]


def test_sorgu_asamasinda_yeni_kural_calismaz(monkeypatch):
    def durum(t):                                   # GİB gün gün sorgulanıyor (belge sayısı henüz yok); mesajlar akıyor
        n = int(t // 20)
        return {"adim": n, "bulunan": None if t < 700 else 0, "hata": n, "ayni_hata": n, "bos_gun": 0, "bitti": t >= 700}
    r, gecen, kesildi, _ = _kos(monkeypatch, durum)
    assert not kesildi and gecen >= 700 and "kesildi_sure" not in r


def test_mesaj_gelmeyince_eski_kural_keser(monkeypatch):
    r, gecen, kesildi, _ = _kos(monkeypatch, lambda t: {"adim": 7, "bulunan": 10})
    assert kesildi and r["kesildi_sure"] and 300 < gecen < 330 and "5 dk ilerleme olmadı" in r["not"]


# ------------------------------------------------------------------ _luca_getir: süreyle kesilen getirme saklanır
def _isci(monkeypatch, sonuc, oturum=True):
    i = tarayici.Isci.__new__(tarayici.Isci)
    for ad, d in {"salt_okuma": False, "ctx": object(), "_log": lambda *a, **k: None, "_iptal_mi": lambda: False,
                  "_luca_kontrol": lambda: oturum}.items():
        monkeypatch.setattr(i, ad, d, raising=False)
    cagri = []
    monkeypatch.setattr(luca, "firma_sec", lambda *a, **k: "2")
    monkeypatch.setattr(luca, "donem_bilgisi", lambda *a, **k: {"donem_bas": "01/01/2025", "donem_bit": "31/12/2025"})
    monkeypatch.setattr(luca, "ae_belge_ekrani", lambda pg, sid, did, tur: did)
    monkeypatch.setattr(luca, "ae_getir", lambda *a, **k: cagri.append(a[5:7]) or dict(sonuc))
    return i, cagri


_KESILDI = {"tamam": False, "kaydedilen": 0, "kayitli": 0, "bulunan": 129, "hata": 15, "hatalar": [], "kesildi_sure": True,
            "not": "Luca 'GİB'den Getir' 5 dk'dır hiçbir belge kaydedemedi; işlem kesildi."}


def test_sureyle_kesilen_getirme_saklanir_yeniden_baslatilmaz(monkeypatch):
    i, cagri = _isci(monkeypatch, _KESILDI)
    r1 = i._luca_getir(None, "1", "2", "gib_ebelge_satis", 11, 2025, "x")
    r2 = i._luca_getir(None, "1", "2", "gib_ebelge_satis", 11, 2025, "x")
    assert len(cagri) == 1 and cagri[0] == (date(2025, 11, 1), date(2025, 11, 30))     # ilk aralık kesilince ikincisi denenmez
    assert r1["sorun"] and not r1["tam"] and "onbellek" not in r1
    assert r2["onbellek"] and r2["sorun"] and "hiçbir belge kaydedemedi" in r2["not"]
    assert ("1", 2025, 11, "gib_efatura_satis") not in i.__dict__["_getir_onbellek"]     # öbür tür etkilenmez


def test_oturum_dustuyse_kesilen_getirme_saklanmaz(monkeypatch):
    i, cagri = _isci(monkeypatch, _KESILDI, oturum=False)
    i._luca_getir(None, "1", "2", "gib_ebelge_satis", 11, 2025, "x")
    i._luca_getir(None, "1", "2", "gib_ebelge_satis", 11, 2025, "x")
    assert len(cagri) == 2


def test_hemen_donen_gib_hatasi_saklanmaz(monkeypatch):
    hizli = {"tamam": False, "kaydedilen": 0, "kayitli": 0, "bulunan": None, "hata": 1, "hatalar": ["Service_Error: 9000"],
             "not": "Luca 'GİB'den Getir' hata verdi: Service_Error: 9000"}
    i, cagri = _isci(monkeypatch, hizli)
    i._luca_getir(None, "1", "2", "gib_ebelge_alis", 11, 2025, "x")
    r = i._luca_getir(None, "1", "2", "gib_ebelge_alis", 11, 2025, "x")
    assert len(cagri) == 2 and "onbellek" not in r                 # otomatik tekrar yeniden dener (eski davranış)


def test_getir_araliklari_degismedi():
    assert luca_sorgu.getir_araliklari(11, 2025, 15)[0] == [(date(2025, 11, 1), date(2025, 11, 30)), (date(2025, 12, 1), date(2025, 12, 15))]
