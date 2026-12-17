"""Toplu işte atlanan firma eksik sayılır: bitiş bilgisindeki 'eksik' ve komut.py çıkış kodu başarılı dönmez."""
import time
from types import SimpleNamespace

import pytest

import komut
import onhazirlik as ui


def bitir(atlanan, sonuclar=None, plan=None, i=None, tur="sorgu"):
    bitis, toplu = {}, {}
    plan = plan if plan is not None else [{"ad": "Örnek"}]
    tp = dict(tur=tur, plan=plan, i=len(plan) if i is None else i, durdu=None, iptal=False, baslangic=time.time(),
              sonuclar=sonuclar if sonuclar is not None else [("Örnek", "tamam", {"eksik": 0})],
              atlanan=atlanan, ay=11, yil=2025, baslik="Sorgu", komut=True, onsoz="")
    obj = SimpleNamespace(toplu=tp, _sik_ciz=lambda: None, _dugme_guncelle=lambda: None, _pano_yenile=lambda: None,
                          _onceki_yenile=lambda **k: None, _yaz=lambda m: None,
                          _komut_kapat=lambda durum, **kw: (bitis.update(kw["bitis"]), toplu.update(kw["toplu"])))
    ui.Uygulama._toplu_bitir(obj)
    return bitis, toplu


def test_atlanan_yoksa_eksik_sifir():
    bitis, toplu = bitir([])
    assert bitis["eksik"] == 0 and toplu["atlanan"] == []
    assert komut.cikis_kodu({"durum": "bitti", "bitis": bitis, "toplu": toplu}) == 0


@pytest.mark.parametrize("atlanan", [[("İkinci", "klasör tanımlı değil")], [("İkinci", "klasör tanımlı değil"), ("Üçüncü", "VKN uyuşmazlığı")]])
def test_atlanan_eksik_sayilir(atlanan):
    bitis, toplu = bitir(atlanan)
    assert bitis["eksik"] == len(atlanan)
    assert len(toplu["atlanan"]) == len(atlanan) and toplu["firmalar"] == [{"ad": "Örnek", "durum": "tamam"}]     # tamamlanan ayrı listede
    assert komut.cikis_kodu({"durum": "bitti", "bitis": bitis, "toplu": toplu}) == 1


def test_atlanan_sorunlu_ve_kalan_birlikte_sayilir():
    plan = [{"ad": "A"}, {"ad": "B"}, {"ad": "C"}]
    bitis, _ = bitir([("D", "klasör tanımlı değil")], sonuclar=[("A", "tamam", {"eksik": 0}), ("B", "2 eksik", {"eksik": 2})], plan=plan, i=2)
    assert bitis["eksik"] == 3                             # B sorunlu + C yapılmadı + D atlandı


def test_beyan_turunde_de_atlanan_sayilir():
    bitis, _ = bitir([("İkinci", "klasör tanımlı değil")], sonuclar=[("Örnek", "indirildi", {"durum": "tamam"})], tur="beyan")
    assert bitis["eksik"] == 1


def test_cikis_kodu():
    k = komut.cikis_kodu
    assert k({"durum": "bitti", "bitis": {"eksik": 0, "durdu": None}}) == 0
    assert k({"durum": "bitti"}) == 0
    assert k({"durum": "bitti", "bitis": {"eksik": 1}}) == 1
    assert k({"durum": "bitti", "bitis": {"eksik": 0, "durdu": "durduruldu"}}) == 1
    assert k({"durum": "hata", "bitis": {"eksik": 0}}) == 1
    assert k({"durum": "reddedildi"}) == 1
    # eski sürüm programın yanıtı (eksik'e atlanan katılmamış) da başarılı sayılmaz
    assert k({"durum": "bitti", "bitis": {"eksik": 0}, "toplu": {"atlanan": ["İkinci (klasör tanımlı değil)"], "kalan": []}}) == 1
    assert k({"durum": "bitti", "bitis": {"eksik": 0}, "toplu": {"atlanan": [], "kalan": ["Üçüncü"]}}) == 1
    assert k({"durum": "bitti", "bitis": {"eksik": 0}, "toplu": {"atlanan": [], "kalan": []}}) == 0
