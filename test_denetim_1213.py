"""Codex denetimi (13.12.2026) bulgu 6-11 için regresyon sınamaları; her bulguda olumsuz (engellenmeli) + olumlu (çalışmalı) durum.
  6  VKN uyuşmazlığında "Firma bilgilerini güncelle" kuyruğa alınmaz; kimlik dosyası başka numaralı kaydın üzerine yazılmaz
  7  birikim: aynı E-Mükellef no + AÇIKÇA çelişen VKN'li sonuç dosyası alınmaz; aynı VKN'li (tasfiye) kayıt alınır
  8  kebir temizliği / 'aynı içerik' kararı tüm sayfalara (ad, sıra, hücre) bakar
  9  e-fatura aktarım doğrulaması satır bazında ve bire bir (ETTN aynı satırda; yoksa satıcı VKN + belge no)
  10 geri alma: yedeği olmayan dosya eski sürümün özetleriyle doğrulanır; geri alınamadıysa ana program başlatılmaz
  11 toplu: aktarım başarılı ama istenen indirmeler atlandıysa komut eksiksiz bitmiş sayılmaz
Gerçek firma klasörüne, firmalar.json'a ve ağa dokunulmaz (tmp_path + taklit)."""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import types
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

import birikim
import cikti
import emukellef
import firma_bilgi
import guncelle as g
import komut
import onhazirlik as ui
import tarayici
from test_emukellef_aktarim import ETTN1, NO1, NO2, ef, efatura
from test_firma_esleme import adlar, dosya, kayitlar, m, ortam, sonuc, uygulama          # noqa: F401 (ortam: fixture)
from test_guncelle_geri_al import V1, V2, _guncelle_ve_ac, _gunluk, _surum_dosyalari, _surumde, kurulum   # noqa: F401 (kurulum: fixture)

ETTN2 = "99999999-8888-7777-6666-555555555555"
ESKI_ES = {"ad": "Eski", "klasor": "Örnek", "emukellef_id": 5, "vkn": "1000000001", "unvan": "ESKİ A.Ş.", "luca_sirket_id": 23}


# ================================================================ bulgu 6: firma bilgileri + VKN uyuşmazlığı
def _pano_uygulamasi(ortam, monkeypatch, liste_vkn):
    u = uygulama([dict(ESKI_ES)], [m(5, liste_vkn, "YENİ FİRMA A.Ş.")], ["Örnek"], ortam)
    gonderilen, kutular = [], []
    u.secili_id = 5
    u._secili = lambda: ui.Uygulama._secili(u)
    u._kok_gerekli = lambda: True
    u.calisiyor = u.kosu = u.beyan_kosu = u.toplu = None
    u.emk, u.gorunur, u.kok = True, False, None
    u.isci = SimpleNamespace(gonder=lambda gorev, **kw: gonderilen.append((gorev, kw)), sira=1)
    u._dugme_guncelle = lambda: None
    monkeypatch.setattr(ui.messagebox, "showerror", lambda *a, **k: kutular.append(a))
    return u, gonderilen, kutular


def test_b6_vkn_uyusmazliginda_firma_bilgisi_kuyruga_alinmaz(ortam, monkeypatch):
    u, gonderilen, kutular = _pano_uygulamasi(ortam, monkeypatch, "2000000002")
    ui.Uygulama._firma_bilgi_guncelle(u)
    assert gonderilen == [] and not u.beyan_kosu                    # yazma işi kuyruğa alınmadı, kilit de konmadı
    assert kutular and any("VKN uyuşmazlığı" in s for s in u.gunluk)
    assert kayitlar() == [ESKI_ES]                                  # çelişkili eşleme korunur (silinmez, düzeltilmez)
    assert not (ortam / "Örnek" / firma_bilgi.KONU).exists()        # eski firmanın klasörüne hiçbir şey yazılmadı


def test_b6_vkn_ayniysa_firma_bilgisi_kuyruga_alinir(ortam, monkeypatch):
    u, gonderilen, kutular = _pano_uygulamasi(ortam, monkeypatch, "1000000001")
    ui.Uygulama._firma_bilgi_guncelle(u)
    assert [x[0] for x in gonderilen] == ["firma_bilgi"] and u.beyan_kosu is True and not kutular
    assert gonderilen[0][1]["firma"]["klasor"] == "Örnek" and gonderilen[0][1]["firma"]["vkn"] == "1000000001"


def _bilgi(vkn):
    return {"unvan": "ÖRNEK A.Ş.", "kimlik": {"VKN / TCKN": vkn, "Vergi dairesi": "X"}, "vergi_turleri": [], "e_defter": {}, "nace": [],
            "yoneticiler": [], "ortaklar": [], "gib_sorgusu": [], "gib_basarili": True, "emukellef_id": 5,
            "guncelleme": datetime.now().isoformat(timespec="seconds")}


def test_b6_kimlik_dosyasi_baska_numarali_kaydin_uzerine_yazilmaz(ortam):
    (ortam / "Örnek").mkdir()
    yol, _ = firma_bilgi.kaydet("Örnek", _bilgi("1000000001"), "Örnek")
    onceki = {p.name: p.read_bytes() for p in yol.parent.iterdir()}
    with pytest.raises(RuntimeError, match="başka bir numaraya ait"):
        firma_bilgi.kaydet("Örnek", _bilgi("2000000002"), "Örnek")
    assert {p.name: p.read_bytes() for p in yol.parent.iterdir()} == onceki         # ne MD ne JSON değişti, yarım dosya yok
    assert firma_bilgi.kimlik_celiskisi("Örnek", _bilgi("2000000002"))


def test_b6_kimlik_dosyasi_ayni_numarada_guncellenir(ortam):
    (ortam / "Örnek").mkdir()
    assert firma_bilgi.kimlik_celiskisi("Örnek", _bilgi("0340755137")) == ""         # kayıt yok: çelişki yok
    firma_bilgi.kaydet("Örnek", _bilgi("0340755137"), "Örnek")
    yeni = _bilgi("340755137")                                                      # baştaki sıfır farkı çelişki değildir
    yeni["kimlik"]["Vergi dairesi"] = "Y"
    _, degisen = firma_bilgi.kaydet("Örnek", yeni, "Örnek")
    assert degisen == ["Vergi dairesi: X → Y"] and firma_bilgi.oku("Örnek")["kimlik"]["Vergi dairesi"] == "Y"
    bos = _bilgi("")                                                                # numarası okunamayan: karşılaştırılamaz, engel değil
    assert firma_bilgi.kimlik_celiskisi("Örnek", bos) == ""


def _isci(monkeypatch, kart_vkn, cagri):
    def topla(ctx, mid, beklenen_vkn="", iptal=None):
        cagri.append(mid)
        return _bilgi(kart_vkn)
    monkeypatch.setattr(tarayici.firma_bilgi, "topla", topla)
    return SimpleNamespace(_log=lambda s: None, _olay=lambda *a: None, _iptal_mi=lambda: False, ctx=None, oturum=True,
                           _durum_bildir=lambda: None)


def test_b6_isci_uyusmazlik_isaretli_firmada_sorgulamaz_yazmaz(ortam, monkeypatch):
    (ortam / "Örnek").mkdir()
    cagri = []
    f = {"ad": "Eski", "klasor": "Örnek", "emukellef_id": 5, "vkn": "2000000002", "vkn_uyusmazligi": "kayıtlı eşleme VKN 1000000001, …"}
    b = tarayici.Isci._firma_bilgi_yap(_isci(monkeypatch, "2000000002", cagri), f, otomatik=True)
    assert b["durum"] == "hata" and "VKN uyuşmazlığı" in b["mesaj"] and cagri == []
    assert not (ortam / "Örnek" / firma_bilgi.KONU).exists()


def test_b6_isci_eski_firmanin_kimlik_dosyasini_ezmez_ayni_firmada_yazar(ortam, monkeypatch):
    """Ortak kayıt yolu: arayüz denetimi atlansa bile (otomatik aylık yenileme) klasördeki başka numaralı kayıt ezilmez."""
    (ortam / "Örnek").mkdir()
    firma_bilgi.kaydet("Örnek", _bilgi("1000000001"), "Eski")
    eski = (ortam / "Örnek" / firma_bilgi.KONU / firma_bilgi.JSON_ADI).read_bytes()
    cagri = []
    f = {"ad": "Eski", "klasor": "Örnek", "emukellef_id": 5, "vkn": "2000000002"}          # işçi yalnız listedeki (yeni) VKN'yi bilir
    b = tarayici.Isci._firma_bilgi_yap(_isci(monkeypatch, "2000000002", cagri), f, otomatik=True)
    assert b["durum"] == "hata" and "başka bir numaraya ait" in b["mesaj"]
    assert (ortam / "Örnek" / firma_bilgi.KONU / firma_bilgi.JSON_ADI).read_bytes() == eski
    f = {"ad": "Eski", "klasor": "Örnek", "emukellef_id": 5, "vkn": "1000000001"}
    b = tarayici.Isci._firma_bilgi_yap(_isci(monkeypatch, "1000000001", cagri), f, otomatik=True)
    assert b["durum"] == "tamam" and b["yol"]


# ================================================================ bulgu 7: birikim kimlik çelişkisi
def test_b7_ayni_no_celisen_vkn_reddedilir(ortam):
    dosya(ortam, "A", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], emukellef_id=1, vkn="1000000001")
    dosya(ortam, "B", [sonuc("Toplu POS Sorgulama", "02.12.2025 10:00:00")], emukellef_id=1, vkn="2000000002")   # no aynı, VKN başka
    gunluk, gecerli = [], []
    s = birikim.onceki_sonuclar("Örnek", 2025, 11, gunluk.append, gecerli=gecerli, kimlik={"emukellef_id": [1], "vkn": "1000000001"})
    assert adlar(s) == ["Vergi Borcu"] and len(gecerli) == 1
    assert any("başka bir firmaya ait" in x and "VKN 2000000002" in x and "B E-Mukellef" in x for x in gunluk)
    # VKN aynı, E-Mükellef no AÇIKÇA başka ve çağıran VKN bildirmiyor: no çelişkisi yine engel
    assert adlar(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": [7]})) == []
    assert not birikim._kimlik_uyar(("id", 1), {"emukellef_id": 1, "vkn": "1000000001"}, "2000000002")


def test_b7_ayni_vknli_tasfiye_kaydi_ve_karsilastirilamayan_kabul(ortam):
    dosya(ortam, "A", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], emukellef_id=1, vkn="0340755137")
    dosya(ortam, "T", [sonuc("Toplu POS Sorgulama", "02.12.2025 10:00:00")], emukellef_id=2, vkn="340755137")    # tasfiye: aynı VKN, başka no
    dosya(ortam, "N", [sonuc("TÖDEB Bilgileri", "03.12.2025 10:00:00")], emukellef_id=1)                         # VKN'siz dosya
    dosya(ortam, "E", [sonuc("İthalde Ödenen KDV", "01.11.2025 10:00:00")])                                      # kimliksiz eski dosya
    tek = birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": 1, "vkn": "0340755137"})             # tek no veren çağıran
    assert len(tek) == 4                                            # aynı VKN'li ikinci kayıt da kalır (tarayici.py tek no geçirse de)
    assert len(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": [1, 2], "vkn": "340755137"})) == 4
    assert len(birikim.onceki_sonuclar("Örnek", 2025, 11)) == 4     # kimlik verilmedi: aynı VKN'li iki kayıt yine birlikte


def test_b7_kimlik_verilmeyince_celisen_vknli_dosyalar_karismaz(ortam):
    dosya(ortam, "A", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], emukellef_id=1, vkn="1000000001")
    dosya(ortam, "B", [sonuc("Toplu POS Sorgulama", "02.12.2025 10:00:00")], emukellef_id=1, vkn="2000000002")
    assert adlar(birikim.onceki_sonuclar("Örnek", 2025, 11)) == ["Toplu POS Sorgulama"]      # en yeni dosyanın firması


# ================================================================ bulgu 8: kebir temizliği tüm sayfalara bakar
BAS, BIT = date(2025, 1, 1), date(2025, 12, 31)


def xlsx2(ikinci, adlar_=("Kebir", "Devam"), ilk="A"):
    w = openpyxl.Workbook()
    w.active.title = adlar_[0]
    w.active.append(["Sürüm", ilk])
    if ikinci is not None:
        w.create_sheet(adlar_[1]).append(["Sürüm", ikinci])
    b = io.BytesIO()
    w.save(b)
    return b.getvalue()


@pytest.fixture
def kok(tmp_path, monkeypatch):
    monkeypatch.setattr(cikti, "FIRMALAR", tmp_path)
    (tmp_path / "Örnek").mkdir()
    return tmp_path


def kebir(bayt):
    return cikti.luca_kaydet("Örnek", "Örnek", 2025, 11, "kebir", bayt, BAS, BIT, lambda s: None)


def dune_tasi(yol):
    dun = datetime.now() - timedelta(days=1)
    yeni = yol.with_name(yol.name.replace(f"(indirme {datetime.now():%d.%m.%Y})", f"(indirme {dun:%d.%m.%Y})"))
    os.rename(yol, yeni)
    os.utime(yeni, (dun.timestamp(), dun.timestamp()))
    return yeni


def test_b8_ilk_sayfa_ayni_ikinci_sayfa_farkli_eski_kebir_silinmez(kok):
    eski = dune_tasi(kebir(xlsx2("X"))[0])
    icerik = eski.read_bytes()
    yeni, d = kebir(xlsx2("Y"))                                     # ilk sayfa birebir aynı, ikinci sayfa farklı
    assert d == "yeni" and yeni != eski
    assert eski.exists() and eski.read_bytes() == icerik            # tam eşdeğer değil: SİLİNMEZ
    assert cikti.kebir_tekrarlarini_sil(yeni, [eski], cikti._xlsx_hucre_ozeti(yeni.read_bytes())) == [] and eski.exists()


def test_b8_ayni_gun_ikinci_sayfasi_farkli_kebir_ayni_sayilmaz(kok):
    a, d1 = kebir(xlsx2("X"))
    b, d2 = kebir(xlsx2("Y"))
    assert (d1, d2) == ("yeni", "yeni_ad") and a != b and a.exists() and b.exists()       # yeni içerik kaybolmaz, eski de kalır


def test_b8_tum_sayfalari_ayni_eski_kebir_silinir(kok):
    eski = dune_tasi(kebir(xlsx2("X"))[0])
    yeni, d = kebir(xlsx2("X"))
    assert d == "yeni" and not eski.exists() and yeni.exists()      # kullanıcı kararı: aynı aralık + birebir aynı içerik silinir
    assert kebir(xlsx2("X")) == (yeni, "ayni")


def test_b8_ozet_sayfa_adi_sirasi_ve_sayisina_duyarli():
    oz = cikti._xlsx_hucre_ozeti
    assert oz(xlsx2("X")) == oz(xlsx2("X"))                         # aynı içerik, farklı bayt: aynı özet
    assert oz(xlsx2("X")) != oz(xlsx2("Y"))                         # ikinci sayfanın hücresi
    assert oz(xlsx2("X")) != oz(xlsx2("X", ("Kebir", "Başka")))     # sayfa adı
    assert oz(xlsx2("X")) != oz(xlsx2(None))                        # sayfa sayısı
    assert oz(xlsx2("A", ("S1", "S2"), ilk="B")) != oz(xlsx2("B", ("S2", "S1"), ilk="A"))     # aynı sayfalar, sıra başka
    with pytest.raises(Exception):
        oz(b"bozuk")                                                # okunamayan dosya özet vermez (çağıran silmez)


def test_b8_eski_dosya_okunamazsa_silinmez(kok):
    eski = dune_tasi(kebir(xlsx2("X"))[0])
    eski.write_bytes(b"bozuk")
    yeni, _ = kebir(xlsx2("X"))
    assert eski.exists() and eski.read_bytes() == b"bozuk" and yeni.exists()


# ================================================================ bulgu 9: e-fatura aktarım doğrulaması
def efs(no, ettn="x", satici="1000000001", alici="5000000005"):
    d = ef(no, ettn)
    d.update({"Satıcı VKN": satici, "Alıcı VKN": alici})
    return d


TAMAM = {"success": True}


def test_b9_belge_no_ayni_ettn_farkli_eski_fatura_dogrulamaz(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "ettn": ETTN2}], [efs(NO1, ETTN1)], yanit=TAMAM)
    assert s["durum"] == "hata" and "son listede YOK" in s["mesaj"] and NO1 in s["mesaj"], s["mesaj"]


def test_b9_belge_no_ve_ettn_ayni_satirda_dogrular(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "ettn": ETTN2.upper()}], [efs(NO1, ETTN1), efs(NO1, ETTN2, "2000000002")],
                yanit=TAMAM)
    assert s["durum"] == "veri" and "YOK" not in s["mesaj"], s["mesaj"]
    # satırın kimliği ETTN biçiminde değilse (karşılaştırılamaz) belge no + satıcıya düşülür: çelişki sayılmaz
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "ettn": ETTN2}], [efs(NO1, "12345")], yanit=TAMAM)
    assert s["durum"] == "veri", s["mesaj"]


def test_b9_no_ve_ettn_ayri_satirlarda_bulunmasi_yetmez(monkeypatch):
    """Eski kural 'no VEYA ETTN listede bir yerde' idi: no bir satırda, ETTN başka satırda olunca iki aktarım da doğrulanıyordu."""
    gib = [{"id": 7, "fatura_no": NO1, "ettn": ETTN2}, {"id": 8, "fatura_no": NO2, "ettn": ETTN1}]
    s = efatura(monkeypatch, gib, [efs(NO1, ETTN1)], yanit=TAMAM)   # tek satır: NO1'in ETTN'si ETTN1 (ikinci kaydın ETTN'si, başka no)
    assert s["durum"] == "hata" and "1 fatura son listede YOK" in s["mesaj"], s["mesaj"]


def test_b9_ayni_nolu_iki_satici_tek_satir_iki_aktarimi_karsilamaz(monkeypatch):
    gib = [{"id": 7, "fatura_no": NO1, "satici_vkn": "1000000001"}, {"id": 8, "fatura_no": NO1, "satici_vkn": "2000000002"}]
    s = efatura(monkeypatch, gib, [efs(NO1)], yanit=TAMAM)
    assert s["durum"] == "hata" and "1 fatura son listede YOK" in s["mesaj"], s["mesaj"]
    s = efatura(monkeypatch, gib, [efs(NO1, satici="2000000002"), efs(NO1)], yanit=TAMAM)       # iki satıcı da listede
    assert s["durum"] == "veri" and "YOK" not in s["mesaj"], s["mesaj"]
    # satıcı VKN'si bilinmese de bire bir: aynı numaralı iki aktarım için iki satır gerekir
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1}, {"id": 8, "fatura_no": NO1}], [efs(NO1)], yanit=TAMAM)
    assert s["durum"] == "hata" and "1 fatura son listede YOK" in s["mesaj"], s["mesaj"]


def test_b9_ettn_yoksa_satici_vkn_ve_belge_no_cifti(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "satici_vkn": "2000000002"}], [efs(NO1)], yanit=TAMAM)   # başka satıcının aynı no'su
    assert s["durum"] == "hata" and "son listede YOK" in s["mesaj"], s["mesaj"]
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "sellerTaxNumber": "0123456789"}], [efs(NO1, satici="123456789")], yanit=TAMAM)
    assert s["durum"] == "veri", s["mesaj"]                         # baştaki sıfır farkı çelişki değil
    # kayıt iki tarafın VKN'sini adlarından ayırt edilemeyecek biçimde taşıyor: satırın alıcısı düşülür, kalan satıcıdır
    kayit = {"id": 7, "fatura_no": NO1, "vkn1": "5000000005", "vkn2": "2000000002"}
    assert efatura(monkeypatch, [kayit], [efs(NO1)], yanit=TAMAM)["durum"] == "hata"
    assert efatura(monkeypatch, [kayit], [efs(NO1, satici="2000000002")], yanit=TAMAM)["durum"] == "veri"
    # yalnız alıcının (firmanın kendi) VKN'sini taşıyan kayıt karşılaştırılamaz: belge no ile doğrulanır (yanlış alarm yok)
    assert efatura(monkeypatch, [{"id": 7, "fatura_no": NO1, "alici_vkn": "5000000005"}], [efs(NO1)], yanit=TAMAM)["durum"] == "veri"
    assert emukellef._satir_vkn_uyumu(efs(NO1), set(), {"5000000005"}) is None
    assert emukellef._gib_kayit_vknleri({"satici_vkn": "0123456789", "vkn": 123456789, "telefon": "05321234567", "tutar_vergi": "12"}) \
        == ({"123456789"}, {"123456789"})


# ================================================================ bulgu 10: geri alma doğrulaması + başlatıcı
def test_b10_yedegi_olmayan_degisen_dosya_geri_alindi_sayilmaz(kurulum):
    _guncelle_ve_ac()
    (g.ONCEKI / "b.py").unlink()                                    # yedek kayboldu; b.py hâlâ YENİ sürümde
    assert g.geri_al() is None                                      # eskiden V2 dönüyor, karışık sürüm 'geri alındı' sayılıyordu
    k = _gunluk()
    assert k["geri_hata"] == ["b.py"] and k["geri_deneme"] == 1 and not g.ATLANAN.exists()
    assert _surumde(V1, ["a.py"]) and _surumde(V2, ["b.py"])
    s = g.baslangic()                                               # sonraki açılış: yine alınamaz -> güvenli dur, uyarı
    assert s["durum"] == "geri_alinamadi" and s["uyari"] and not s["yeniden"]


def test_b10_yedek_klasoru_silinmisse_hicbiri_dogrulanamaz(kurulum):
    _guncelle_ve_ac()
    g._temizle(g.ONCEKI)                                            # eski sürümün özetleri de yok, dosyalar ve sürüm dosyası yeni
    assert g.geri_al() is None and sorted(_gunluk()["geri_hata"]) == ["a.py", "b.py", "surum.json"]
    assert g.GUNLUK.exists() and not g.ATLANAN.exists()


def test_b10_yedegi_olmayan_dosya_eski_halindeyse_geri_alma_tamamlanir(kurulum):
    _guncelle_ve_ac()
    (g.ONCEKI / "b.py").unlink()
    (g.KLASOR / "b.py").write_bytes(_surum_dosyalari(V1)["b.py"])   # dosya gerçekten eski hâlinde: eski sürüm dosyasıyla doğrulanır
    assert g.geri_al() == V2
    assert _surumde(V1) and g.yerel_surum() == V1 and not g.GUNLUK.exists() and g._tutarli()


def _baslat(monkeypatch, sonuc_):
    """baslat.pyw'yi sahte guncelle / onhazirlik modülleriyle yükler -> (modül, olaylar). calistir() ÇAĞRILMAZ (yalnız __main__'de)."""
    olaylar = []
    sahte_g = types.ModuleType("guncelle")
    sahte_g.kilit_al = lambda: SimpleNamespace(closed=False, close=lambda: None)
    sahte_g.baslangic = lambda: dict(sonuc_)
    sahte_g.bekleyen_var = lambda: False
    sahte_o = types.ModuleType("onhazirlik")
    sahte_o.main = lambda **kw: olaylar.append(("main", kw))
    monkeypatch.setitem(sys.modules, "guncelle", sahte_g)
    monkeypatch.setitem(sys.modules, "onhazirlik", sahte_o)
    monkeypatch.delenv("BOH_GUNCELLEME_BILGISI", raising=False)
    yol = Path(__file__).resolve().parent / "baslat.pyw"
    yukleyici = importlib.machinery.SourceFileLoader("baslat_sinama", str(yol))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("baslat_sinama", yukleyici))
    yukleyici.exec_module(mod)
    assert olaylar == []                                            # içe aktarmak programı başlatmaz
    monkeypatch.setattr(mod, "_kutu", lambda metin, simge=0x10: olaylar.append(("kutu", metin)))
    monkeypatch.setattr(mod, "_yeniden_baslat", lambda *a: olaylar.append(("yeniden", a)) or True)
    return mod, olaylar


def test_b10_geri_alinamadiysa_ana_program_baslatilmaz(monkeypatch):
    mod, olaylar = _baslat(monkeypatch, {"yeniden": False, "durum": "geri_alinamadi", "mesaj": "UYARI: geri alınamadı",
                                         "uyari": "Program dosyaları karışık sürümde olabilir."})
    mod.calistir()
    assert olaylar == [("kutu", "Program dosyaları karışık sürümde olabilir.")]       # kurtarma uyarısı gösterildi, main() yok


@pytest.mark.parametrize("sonuc_", [{"yeniden": False, "durum": "", "mesaj": "", "uyari": ""},
                                    {"yeniden": False, "durum": "paket_gerekli", "mesaj": "", "uyari": "Yeni paketi indirin"},
                                    {"yeniden": False, "durum": "ag", "mesaj": "Güncelleme denetlenemedi", "uyari": ""}])
def test_b10_diger_durumlarda_ana_program_baslar(monkeypatch, sonuc_):
    mod, olaylar = _baslat(monkeypatch, sonuc_)
    mod.calistir()
    assert [o[0] for o in olaylar] == ["main"]
    assert olaylar[0][1]["acilis_uyarisi"] == sonuc_["uyari"] and olaylar[0][1]["acilis_bilgisi"] == sonuc_["mesaj"]


# ================================================================ bulgu 11: aktarım tamam, indirme atlandı
AKTARIM = {"durum": "yuklendi", "mesaj": "1 evrak yüklendi", "evrak_ayrinti": [{"tur": "KDV1", "donem": "11/2025", "unvan": "YENİ FİRMA A.Ş.",
                                                                              "vkn": "2000000002"}],
           "yuklenen": ["YENİ FİRMA A.Ş. — KDV1 — 11/2025 — Beyanname Bilgisayara İndi ve Web Sitesine Yüklendi"]}


def _aktar(ortam, eslesme_vkn, emk=True, indir=True, b=AKTARIM):
    es = [dict(ESKI_ES, vkn=eslesme_vkn)]
    u = uygulama(es, [m(5, "2000000002", "YENİ FİRMA A.Ş.")], ["Örnek"], ortam)
    kapanis, toplu = [], []
    u.komut = {"id": "k1", "durum": "calisiyor"}
    u.emk, u.gorunur, u.kok = emk, False, None
    u._firma_sec = lambda mid: None
    u._aktar_hedefleri = lambda b_: ui.Uygulama._aktar_hedefleri(u, b_)
    u._toplu_plan_beyan = lambda hedefler, sor=True: ui.Uygulama._toplu_plan_beyan(u, hedefler, sor=sor)
    u._toplu_calistir = lambda tur, plan, atlanan, **kw: toplu.append((tur, plan, atlanan))
    u._komut_kapat = lambda durum, neden=None, **kw: kapanis.append(dict(kw, durum=durum))
    ui.Uygulama._aktar_sonucu(u, dict(b), {"komut": True, "indir": indir})
    return kapanis, toplu


def test_b11_tum_indirmeler_vkn_uyusmazligiyla_atlaninca_eksik(ortam):
    kapanis, toplu = _aktar(ortam, "1000000001")                    # eşleme VKN'si listedekiyle çelişiyor: indirme atlanır
    assert toplu == [] and len(kapanis) == 1
    k = kapanis[0]
    assert k["durum"] == "bitti" and k["bitis"]["eksik"] == 1 and "VKN uyuşmazlığı" in k["aktar_not"]
    assert komut.cikis_kodu(k) == 1                                 # eskiden eksik 0, çıkış 0


def test_b11_giris_yokken_ve_dogrulanamayan_evrakta_eksik(ortam):
    kapanis, _ = _aktar(ortam, "2000000002", emk=False)             # hedef var ama E-Mükellef girişi yok: indirilemedi
    assert kapanis[0]["bitis"]["eksik"] == 1 and komut.cikis_kodu(kapanis[0]) == 1
    b = dict(AKTARIM, yuklenen=[])                                  # yüklendiği doğrulanamayan evrak
    kapanis, _ = _aktar(ortam, "2000000002", b=b)
    assert kapanis[0]["bitis"]["eksik"] == 1 and "doğrulanamadı" in kapanis[0]["aktar_not"]


def test_b11_indirme_yapilabiliyorsa_ya_da_istenmediyse_eksik_yok(ortam):
    kapanis, toplu = _aktar(ortam, "2000000002")                    # uyuşmazlık yok: indirme zinciri başlar (sonucu _toplu_bitir sayar)
    assert kapanis == [] and len(toplu) == 1 and [p["id"] for p in toplu[0][1]] == [5] and toplu[0][2] == []
    kapanis, toplu = _aktar(ortam, "1000000001", indir=False)       # indirme istenmedi: aktarım tek başına eksiksiz
    assert toplu == [] and kapanis[0]["bitis"]["eksik"] == 0 and komut.cikis_kodu(kapanis[0]) == 0
    b = dict(AKTARIM, evrak_ayrinti=[{"tur": "Geçici Vergi", "donem": "09/2025", "unvan": "X", "vkn": "1"}])     # indirilecek tür değil
    kapanis, _ = _aktar(ortam, "2000000002", b=b)
    assert kapanis[0]["bitis"]["eksik"] == 0
    kapanis, _ = _aktar(ortam, "2000000002", b={"durum": "hata", "mesaj": "program açılamadı"})
    assert kapanis[0]["durum"] == "hata" and kapanis[0]["bitis"]["eksik"] == 1
