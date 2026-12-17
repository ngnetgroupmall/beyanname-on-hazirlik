"""Luca işçi havuzu kuru testleri (Chrome'suz, sahte işçiyle). Çalıştırma: python -X utf8 test_luca_havuz.py
test_ ile başladığı için kullanıcılara dağıtılmaz (surum_yaz.py)."""
import queue
import time

import luca_havuz as lh

SINIR = [3]
lh.isci_sayisi = lambda: SINIR[0]
lh.luca_kasasi.oku = lambda hesap="ana": ("1", "k", "p")
lh.totp_kasasi.oku = lambda ad: {"sure": 30}


class SahteThread:
    def join(self, timeout=None):
        pass


class SahteIsci:
    olusan = []

    def __init__(self, no, olaylar):
        self.no, self.olaylar, self.gorevler, self.iptaller = no, olaylar, [], 0
        self.thread = SahteThread()
        SahteIsci.olusan.append(no)

    def gonder(self, gorev, **kw):
        self.gorevler.append((gorev, kw))

    def iptal(self):
        self.iptaller += 1


def yeni_havuz(mesgul=lambda: set()):
    kayit, ana = [], []
    h = lh.LucaHavuzu(queue.Queue(), lambda kid, durum, **ek: kayit.append((kid, durum, ek)),
                      lambda kid, istek, neden: ana.append((kid, neden)), mesgul, isci_sinifi=SahteIsci)
    return h, kayit, ana


def is_(sirket, ay=11, yazma=False):
    return {"sirket_id": sirket, "ay": ay, "yil": 2026, "yazma": yazma, "islem": "ekran"}


def bitir(h, kid, durum="bitti", **ek):
    no = h.calisan[kid][0]
    h.olay({"isci": no, "tur": "sonuc", "kid": kid, "ozet": {"durum": durum}, **ek})
    return no


def test_paralel_ve_sinir():
    SINIR[0] = 3
    h, kayit, _ = yeni_havuz()
    for i, s in enumerate("ABCD"):
        assert h.ekle(f"k{i}", is_(s)) is None
    assert len(h.calisan) == 3 and len(h.isciler) == 3, h.calisan
    assert [k for k, _ in h.bekleyen] == ["k3"]
    bitir(h, "k0")
    assert "k3" in h.calisan and not h.bekleyen, "boşalan işçi bekleyeni almalı"
    assert ("k0", "bitti", {"luca": {"durum": "bitti", "isci": 1}}) in [(k, d, {"luca": e.get("luca")}) for k, d, e in kayit if d == "bitti"]


def test_firma_kilidi_ve_sira():
    SINIR[0] = 3
    h, kayit, _ = yeni_havuz()
    h.ekle("a1", is_("A"))
    h.ekle("a2", is_("A"))
    h.ekle("b1", is_("B"))
    assert set(h.calisan) == {"a1", "b1"}, "aynı firmanın ikinci işi beklemeli, başka firma ilerlemeli"
    no = bitir(h, "a1")
    assert h.calisan["a2"][0] == no, "aynı firma aynı işçiye gitmeli"
    devam = [e.get("devam") for k, d, e in kayit if k == "a2" and d == "calisiyor"]
    assert devam == [True], devam


def test_ana_isci_firma_kilidi():
    SINIR[0] = 2
    mesgul = {"A"}
    h, _, _ = yeni_havuz(lambda: mesgul)
    h.ekle("a1", is_("A"))
    assert not h.calisan, "ana işçinin çalıştığı firmaya iş verilmemeli"
    mesgul.clear()
    h.tik()
    assert "a1" in h.calisan


def test_giris_hatasi_devir_ve_devre_kesici():
    SINIR[0] = 3
    h, kayit, ana = yeni_havuz()
    h.ekle("k1", is_("A"))
    no = h.calisan["k1"][0]
    h.olay({"isci": no, "tur": "sonuc", "kid": "k1", "baslamadi": True, "giris_hatasi": True, "hata": "x"})
    assert ana and ana[0][0] == "k1", "başlamamış iş ana oturuma devredilmeli"
    assert h.isciler[no]["durum"] == "kapaniyor" and h.isciler[no]["isci"].gorevler[-1][0] == "kapat"
    h.ekle("k2", is_("B"))
    no2 = h.calisan["k2"][0]
    assert no2 != no, "cezalı yuva kullanılmamalı"
    h.olay({"isci": no2, "tur": "sonuc", "kid": "k2", "baslamadi": True, "giris_hatasi": True, "hata": "y"})
    assert not h.etkin()[0], "art arda 2 hata: havuz kapanmalı"
    h.ekle("k3", is_("C"))
    assert ana[-1][0] == "k3" and not h.calisan


def test_iptal_baslamadan_hata():
    SINIR[0] = 1
    h, kayit, ana = yeni_havuz()
    h.ekle("k1", is_("A"))
    h.olay({"isci": 1, "tur": "sonuc", "kid": "k1", "baslamadi": True, "hata": "iptal edildi"})
    assert not ana and kayit[-1][1] == "hata"


def test_cokme():
    SINIR[0] = 1
    h, kayit, _ = yeni_havuz()
    h.ekle("k1", is_("A", yazma=True))
    h.olay({"isci": 1, "tur": "kapandi"})
    son = kayit[-1]
    assert son[1] == "hata" and son[2]["luca"]["belirsiz"] is True and not h.isciler


def test_bosta_kapanma():
    SINIR[0] = 3
    h, _, _ = yeni_havuz()
    h.ekle("a", is_("A"))
    h.ekle("b", is_("B"))
    bitir(h, "a")
    bitir(h, "b")
    for r in h.isciler.values():
        r["son"] = time.time() - lh.BOSTA_KAPAN - 5
    h.tik()
    durumlar = sorted(r["durum"] for r in h.isciler.values())
    assert durumlar == ["bosta", "kapaniyor"], durumlar     # son işçi SON_KAPAN'a kadar açık
    SINIR[0] = 0
    h.tik()
    assert all(r["durum"] == "kapaniyor" for r in h.isciler.values())


def test_kuyruk_siniri():
    SINIR[0] = 1
    h, _, _ = yeni_havuz()
    for i in range(lh.KUYRUK_SINIRI + 1):
        assert h.ekle(f"k{i}", is_("A")) is None
    assert h.ekle("fazla", is_("A")) == "Luca kuyruğu dolu"


def test_totp_ayni_adim_kullanilmaz():
    lh._TOTP_KULLANILAN.clear()
    kayit = {"sure": 30, "hane": 6, "ozet": "SHA1", "anahtar": "JBSWY3DPEHPK3PXP"}
    simdi = time.time()
    if 30 - simdi % 30 < 4:                         # adım sınırında beklemeyi kısaltmak için
        time.sleep(30 - simdi % 30 + 0.2)
    k1 = lh._totp_kod("t", kayit, lambda: False)
    t0 = time.time()
    k2 = lh._totp_kod("t", kayit, lambda: False)
    assert time.time() - t0 >= 3 and k1 != k2, "ikinci giriş sonraki adımı beklemeli"


if __name__ == "__main__":
    import sys
    hizli = "--hizli" in sys.argv
    for ad, f in list(globals().items()):
        if ad.startswith("test_") and callable(f) and not (hizli and ad == "test_totp_ayni_adim_kullanilmaz"):
            f()
            print("tamam", ad)
