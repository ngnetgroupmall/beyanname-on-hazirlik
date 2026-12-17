"""guncelle.py — güncelleme, geri alma, güvenli durma ve onarım senaryoları (13.12.2026).
Geçici klasörde sahte kurulum (KLASOR/VERI/YENI/ONCEKI/GUNLUK monkeypatch); ağ çağrısı yok (_indir taklit edilir)."""
import hashlib
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guncelle as g

V1, V2, V3 = "2026.1.1.1", "2026.1.2.1", "2026.1.3.1"


def _ozet(b):
    return hashlib.sha256(b).hexdigest()


def _manifest(surum, dosyalar, paket_en_az=1):
    return {"surum": surum, "paket_en_az": paket_en_az, "dosyalar": {a: _ozet(b) for a, b in dosyalar.items()}}


def _surum_dosyalari(surum, ek=None):
    d = {"a.py": f"A = '{surum}'\n".encode(), "b.py": f"B = '{surum}'\n".encode(), "sabit.py": b"S = 1\n"}
    d.update(ek or {})
    return d


class Depo:
    """Sahte GitHub deposu: _indir yerine geçer."""
    def __init__(self):
        self.dosyalar, self.manifest, self.hata, self.cagri = {}, None, None, []

    def yayimla(self, surum, ek=None, **kw):
        self.dosyalar = _surum_dosyalari(surum, ek)
        self.manifest = json.dumps(_manifest(surum, self.dosyalar, **kw)).encode()

    def indir(self, ad, zaman_asimi):
        self.cagri.append(ad)
        if self.hata:
            raise self.hata
        if ad == "surum.json" and self.manifest is not None:
            return self.manifest
        if ad in self.dosyalar:
            return self.dosyalar[ad]
        raise urllib.error.HTTPError("https://ornek/" + ad, 404, "Not Found", None, io.BytesIO(b""))


@pytest.fixture
def kurulum(tmp_path, monkeypatch):
    """V1 kurulu sahte taşınabilir paket + V2 yayımlanmış sahte depo."""
    pr = tmp_path / "calisma" / "program"
    pr.mkdir(parents=True)
    for ad, yol in dict(KLASOR=pr, VERI=tmp_path / "veri", ATLANAN=tmp_path / "veri" / "atlanan_surum.txt",
                        PAKET=tmp_path / "calisma" / "paket.json", MANIFEST=pr / "surum.json",
                        GUNLUK=pr / "guncelleme_gunlugu.json", YENI=pr / "_yeni", ONCEKI=pr / "_onceki").items():
        monkeypatch.setattr(g, ad, yol)
    g.PAKET.write_text('{"paket": 1}', encoding="utf-8")
    yerel = _surum_dosyalari(V1)
    for ad, b in yerel.items():
        (pr / ad).write_bytes(b)
    g.MANIFEST.write_text(json.dumps(_manifest(V1, yerel)), encoding="utf-8")
    depo = Depo()
    depo.yayimla(V2)
    monkeypatch.setattr(g, "_indir", depo.indir)
    return depo


def _surumde(surum, adlar=("a.py", "b.py")):
    return all((g.KLASOR / ad).read_bytes() == _surum_dosyalari(surum)[ad] for ad in adlar)


def _gunluk():
    return json.loads(g.GUNLUK.read_text(encoding="utf-8"))


def _olaylar():
    yol = g.VERI / g.OLAY_ADI
    return yol.read_text(encoding="utf-8") if yol.is_file() else ""


def _geri_yukleme_kilitli(monkeypatch, sayac=None, adlar=None):
    """Yedekten geri kopyalamayı (hedef *.geri; adlar verilirse yalnız o dosyalar) başarısız kılar; yedekleme kopyaları çalışır."""
    asil = g.shutil.copy2

    def kopya(kaynak, hedef, *a, **kw):
        if str(hedef).endswith(".geri") and (adlar is None or Path(hedef).name[:-5] in adlar):
            if sayac is not None:
                sayac.append(str(hedef))
            raise PermissionError("Dosya kilitli")
        return asil(kaynak, hedef, *a, **kw)
    monkeypatch.setattr(g.shutil, "copy2", kopya)


def _guncelle_ve_ac():
    """V1 -> depodaki sürüm: güncelleme uygulanır, yeniden başlayan süreç 'açılış denendi' işaretini koyar."""
    s = g.baslangic()
    assert s["yeniden"] and s["durum"] == "guncellendi", s
    s2 = g.baslangic()
    assert not s2["yeniden"] and _gunluk()["acilis_denendi"] is True
    return s


# ---------------------------------------------------------------- başarılı yol (değişmemeli)
def test_basarili_guncelleme(kurulum):
    s = g.baslangic()
    assert s == {"yeniden": True, "mesaj": f"Program güncellendi: {V1} → {V2}", "uyari": "", "durum": "guncellendi"}
    assert _surumde(V2) and g.yerel_surum() == V2
    assert _gunluk()["durum"] == "denemede" and sorted(_gunluk()["degisen"]) == ["a.py", "b.py"]
    assert "sabit.py" not in kurulum.cagri                  # özeti aynı dosya indirilmez
    s2 = g.baslangic()                                      # yeniden başlayan süreç: geri ALINMAZ
    assert not s2["yeniden"] and _surumde(V2) and _gunluk()["acilis_denendi"] is True
    g.onayla()
    assert not g.GUNLUK.exists()
    s3 = g.baslangic()                                      # güncel: yapılacak iş yok, sessiz
    assert s3 == {"yeniden": False, "mesaj": "", "uyari": "", "durum": ""}
    assert not g.ATLANAN.exists()


def test_acilamayan_surum_geri_alinir_ve_atlanir(kurulum):
    _guncelle_ve_ac()
    assert g.geri_al() == V2                                # baslat.pyw: yeni sürüm açılamadı
    assert _surumde(V1) and g.yerel_surum() == V1
    assert not g.GUNLUK.exists() and g.ATLANAN.read_text(encoding="utf-8") == V2
    s = g.baslangic()                                       # aynı sürüm yeniden denenmez
    assert not s["yeniden"] and _surumde(V1) and not g.GUNLUK.exists()


def test_onaylanmayan_acilis_sonraki_acilista_geri_alinir(kurulum):
    _guncelle_ve_ac()                                       # onayla() çağrılmadı (program açılamadı / süreç öldü)
    s = g.baslangic()
    assert s["yeniden"] and s["durum"] == "geri_alindi" and V2 in s["mesaj"] and not s["uyari"]
    assert _surumde(V1) and not g.GUNLUK.exists() and g.ATLANAN.read_text(encoding="utf-8") == V2


def test_eski_surumun_yazdigi_gunluk_okunur(kurulum):
    """Eski guncelle.py'nin günlüğü (yeni alanlar yok, yarım kalmış uygulama) yeni sürümce geri alınır."""
    (g.KLASOR / "a.py").write_bytes(_surum_dosyalari(V2)["a.py"])
    g.ONCEKI.mkdir()
    (g.ONCEKI / "a.py").write_bytes(_surum_dosyalari(V1)["a.py"])
    (g.ONCEKI / "surum.json").write_bytes(g.MANIFEST.read_bytes())
    (g.KLASOR / "yeni_modul.py").write_text("X = 1\n")
    g.GUNLUK.write_text(json.dumps({"durum": "uygulaniyor", "eski": V1, "yeni": V2, "degisen": ["a.py", "b.py"],
                                    "eklenen": ["yeni_modul.py"]}), encoding="utf-8")
    s = g.baslangic()
    assert s["yeniden"] and s["durum"] == "geri_alindi"
    assert _surumde(V1) and not (g.KLASOR / "yeni_modul.py").exists() and not g.GUNLUK.exists()


def test_paket_degilse_hicbir_sey_yapmaz(kurulum):
    g.PAKET.unlink()
    assert g.baslangic() == {"yeniden": False, "mesaj": "", "uyari": "", "durum": ""}
    assert kurulum.cagri == [] and _surumde(V1)


# ---------------------------------------------------------------- geri alma başarısız
def test_kopyalama_hatasinda_gunluk_korunur_surum_atlanmaz(kurulum, monkeypatch):
    _guncelle_ve_ac()
    _geri_yukleme_kilitli(monkeypatch)
    assert g.geri_al() is None                              # baslat.pyw yeniden BAŞLATMAZ
    k = _gunluk()
    assert k["geri_deneme"] == 1 and sorted(k["geri_hata"]) == ["a.py", "b.py", "surum.json"] and k["atla"] == V2
    assert k["yeni"] == V2 and k["degisen"] and _surumde(V2)
    assert not g.ATLANAN.exists()                           # sürüm 'atlanan' yazılmaz: sonraki denetim onarabilsin
    assert not list(g.KLASOR.glob("*.geri"))
    g.onayla()                                              # karışık sürümle açılan program kurtarma kaydını silmemeli
    assert g.GUNLUK.exists()
    assert "geri alınamadı" in _olaylar()


def test_kismi_geri_yukleme_yalniz_kalan_dosyayi_bildirir(kurulum, monkeypatch):
    _guncelle_ve_ac()
    asil = g.shutil.copy2

    def kopya(kaynak, hedef, *a, **kw):
        if Path(hedef).name == "b.py.geri":
            raise PermissionError("Dosya kilitli")
        return asil(kaynak, hedef, *a, **kw)
    monkeypatch.setattr(g.shutil, "copy2", kopya)
    assert g.geri_al() is None
    assert _gunluk()["geri_hata"] == ["b.py"]               # a.py ve surum.json eski hâline döndü, b.py yeni kaldı
    assert _surumde(V1, ["a.py"]) and _surumde(V2, ["b.py"]) and g.yerel_surum() == V1


def test_ikinci_denemede_geri_alma_basarirsa_normal_yol(kurulum, monkeypatch):
    _guncelle_ve_ac()
    with monkeypatch.context() as m:
        _geri_yukleme_kilitli(m)
        assert g.geri_al() is None
    s = g.baslangic()                                       # kilit kalktı: bir kez daha denenir
    assert s["yeniden"] and s["durum"] == "geri_alindi" and not s["uyari"]
    assert _surumde(V1) and g.yerel_surum() == V1 and not g.GUNLUK.exists()
    assert g.ATLANAN.read_text(encoding="utf-8") == V2


def test_iki_basarisiz_acilistan_sonra_guvenli_durur(kurulum, monkeypatch):
    _guncelle_ve_ac()
    denemeler = []
    _geri_yukleme_kilitli(monkeypatch, denemeler, adlar=["b.py"])       # a.py ve surum.json geri döner, b.py yeni kalır
    kurulum.hata = urllib.error.URLError("çevrimdışı")
    s1 = g.baslangic()                                      # 1. başarısız açılış
    assert not s1["yeniden"] and s1["durum"] == "geri_alinamadi" and _gunluk()["geri_deneme"] == 1
    assert "yeniden açın" in s1["uyari"] and "UYARI" in s1["mesaj"]
    s2 = g.baslangic()                                      # 2. başarısız açılış: sınır
    assert not s2["yeniden"] and s2["durum"] == "geri_alinamadi" and _gunluk()["geri_deneme"] == 2
    assert "paketini yeniden indirip" in s2["uyari"] and g.PAKET_ADRESI in s2["uyari"] and "b.py" in s2["uyari"]
    onceki = len(denemeler)
    for _ in range(4):                                      # sonraki açılışlar: döngü yok, geri alma artık denenmez
        s = g.baslangic()
        assert not s["yeniden"] and s["durum"] == "geri_alinamadi" and g.PAKET_ADRESI in s["uyari"]
        g.onayla()
        assert g.geri_al() is None
    assert len(denemeler) == onceki and _gunluk()["geri_deneme"] == 2
    assert g.GUNLUK.exists() and not g.ATLANAN.exists()
    assert _surumde(V1, ["a.py"]) and _surumde(V2, ["b.py"]) and g.yerel_surum() == V1


def test_hicbir_dosya_geri_konamazsa_kurulum_yeni_surumde_tutarli_kalir(kurulum, monkeypatch):
    """Tüm geri yüklemeler başarısız: kurulum bütünüyle V2'de (karışık değil). İki denemeden sonra kayıt kapanır, döngü olmaz."""
    _guncelle_ve_ac()
    _geri_yukleme_kilitli(monkeypatch)
    kurulum.hata = urllib.error.URLError("çevrimdışı")
    assert g.baslangic()["durum"] == "geri_alinamadi" and _gunluk()["geri_deneme"] == 1
    s2 = g.baslangic()
    assert not s2["yeniden"] and s2["durum"] == "geri_alinamadi" and _gunluk()["geri_deneme"] == 2
    s3 = g.baslangic()                                      # dosyalar V2 sürüm dosyasıyla tutarlı: kayıt kapanır
    assert not s3["yeniden"] and not s3["uyari"] and s3["durum"] == "ag"
    assert not g.GUNLUK.exists() and _surumde(V2) and g.yerel_surum() == V2 and g._tutarli()


def test_codex_senaryosu_gunluk_eksik_alanli(kurulum, monkeypatch):
    """İnceleme dosyasındaki senaryo: kopyalama tümden başarısız, günlükte yalnız degisen/yeni var."""
    g.ONCEKI.mkdir()
    (g.ONCEKI / "a.py").write_text("eski")
    g.GUNLUK.write_text(json.dumps({"degisen": ["a.py"], "yeni": "2"}), encoding="utf-8")

    def kilitli(*a, **kw):
        raise PermissionError("Dosya kilitli")
    monkeypatch.setattr(g.shutil, "copy2", kilitli)
    assert g.geri_al() is None
    assert g.GUNLUK.exists() and _gunluk()["geri_deneme"] == 1 and _gunluk()["atla"] == "" and not g.ATLANAN.exists()


# ---------------------------------------------------------------- onarım
def _sinira_getir(monkeypatch, kurulum):
    """Açılamayan V2 + iki başarısız geri alma -> günlük sınırda (atla = V2), dosyalar karışık (a.py V1, b.py V2)."""
    _guncelle_ve_ac()
    with monkeypatch.context() as m:
        asil = g.shutil.copy2

        def kopya(kaynak, hedef, *a, **kw):
            if Path(hedef).name in ("b.py.geri", "surum.json.geri"):
                raise PermissionError("Dosya kilitli")
            return asil(kaynak, hedef, *a, **kw)
        m.setattr(g.shutil, "copy2", kopya)
        kurulum.hata = urllib.error.URLError("çevrimdışı")
        assert g.geri_al() is None
        assert not g.baslangic()["yeniden"]
        kurulum.hata = None
    k = _gunluk()
    assert k["geri_deneme"] == 2 and k["atla"] == V2 and sorted(k["geri_hata"]) == ["b.py", "surum.json"]
    assert _surumde(V1, ["a.py"]) and _surumde(V2, ["b.py"]) and g.yerel_surum() == V2      # karışık sürüm


def test_acilamayan_surumle_onarilmaz_sonraki_surumle_onarilir(kurulum, monkeypatch):
    _sinira_getir(monkeypatch, kurulum)
    s = g.baslangic()                                       # depoda hâlâ V2 (bu bilgisayarda açılamadı): onarım yok, güvenli dur
    assert not s["yeniden"] and s["durum"] == "geri_alinamadi" and g.PAKET_ADRESI in s["uyari"]
    assert _surumde(V1, ["a.py"]) and _surumde(V2, ["b.py"]) and _gunluk()["geri_deneme"] == 2
    kurulum.yayimla(V3)                                     # sonraki sürüm: dosya özetleriyle onarım
    s = g.baslangic()
    assert s["yeniden"] and s["durum"] == "onarildi" and not s["uyari"] and V3 in s["mesaj"]
    assert _surumde(V3) and g.yerel_surum() == V3 and g._tutarli()
    k = _gunluk()
    assert k["durum"] == "denemede" and k["onarilan"] is True and "geri_deneme" not in k
    assert not g.baslangic()["yeniden"]                     # yeniden başlayan süreç
    g.onayla()                                              # V3 açıldı
    assert not g.GUNLUK.exists() and not g.ATLANAN.exists()
    assert g.baslangic() == {"yeniden": False, "mesaj": "", "uyari": "", "durum": ""}


def test_onarim_surumu_de_acilamazsa_dongu_olmaz(kurulum, monkeypatch):
    _sinira_getir(monkeypatch, kurulum)
    kurulum.yayimla(V3)
    assert g.baslangic()["durum"] == "onarildi"
    assert not g.baslangic()["yeniden"]
    assert g.geri_al() is None                              # V3 de açılamadı: yedek karışık sürümdü, "geri alındı" denmez
    k = _gunluk()
    assert k["geri_deneme"] == 2 and k["atla"] == V3 and "onarilan" not in k and not g.ATLANAN.exists()
    for _ in range(3):                                      # depoda hâlâ V3: yeniden indirilmez, yeniden başlatılmaz
        kurulum.cagri.clear()
        s = g.baslangic()
        assert not s["yeniden"] and s["durum"] == "geri_alinamadi" and g.PAKET_ADRESI in s["uyari"]
        assert kurulum.cagri == ["surum.json"]


def test_yarim_kalan_uygulama_ayni_surumle_onarilir(kurulum, monkeypatch):
    """Dosyalar yerine konurken hata + geri alma da başarısız (sürüm açılmayı hiç denemedi) -> aynı sürümle onarılır."""
    with monkeypatch.context() as m:
        _geri_yukleme_kilitli(m)
        asil = g.os.replace

        def degistir(kaynak, hedef):
            if Path(hedef).name == "b.py" and Path(kaynak).parent == g.YENI:
                raise PermissionError("Dosya kilitli")
            return asil(kaynak, hedef)
        m.setattr(g.os, "replace", degistir)
        s1 = g.baslangic()                                  # 1. açılış: a.py V2 oldu, b.py konamadı, geri de alınamadı
        assert not s1["yeniden"] and s1["durum"] == "geri_alinamadi" and s1["uyari"] and "UYARI" in s1["mesaj"]
        k = _gunluk()
        assert k["durum"] == "uygulaniyor" and k["geri_deneme"] == 1 and k["atla"] == "" and k["geri_hata"] == ["a.py"]
        assert _surumde(V2, ["a.py"]) and _surumde(V1, ["b.py"]) and g.yerel_surum() == V1 and not g.ATLANAN.exists()
        kurulum.hata = urllib.error.URLError("çevrimdışı")
        s2 = g.baslangic()                                  # 2. açılış: yine olmadı -> güvenli dur
        assert not s2["yeniden"] and _gunluk()["geri_deneme"] == 2 and g.PAKET_ADRESI in s2["uyari"]
        kurulum.hata = None
    s3 = g.baslangic()                                      # sonraki denetim: aynı sürüm (V2) dosya özetleriyle onarılır
    assert s3["yeniden"] and s3["durum"] == "onarildi" and not s3["uyari"]
    assert _surumde(V2) and g.yerel_surum() == V2 and g._tutarli()
    assert not g.baslangic()["yeniden"]
    g.onayla()
    assert not g.GUNLUK.exists()


def test_paket_yeniden_kurulunca_kayit_kapanir(kurulum, monkeypatch):
    _sinira_getir(monkeypatch, kurulum)
    yeni = _surum_dosyalari(V2)                             # kullanıcı paketi (V2) eski klasörün üstüne kopyaladı
    for ad, b in yeni.items():
        (g.KLASOR / ad).write_bytes(b)
    g.MANIFEST.write_text(json.dumps(_manifest(V2, yeni)), encoding="utf-8")
    s = g.baslangic()
    assert s == {"yeniden": False, "mesaj": "", "uyari": "", "durum": ""}
    assert not g.GUNLUK.exists() and "kaydı kapatıldı" in _olaylar()


# ---------------------------------------------------------------- güncelleme hataları sessiz kalmaz
def _degismedi(s):
    assert set(s) == {"yeniden", "mesaj", "uyari", "durum"}
    assert not s["yeniden"] and not s["uyari"] and s["mesaj"]
    assert _surumde(V1) and g.yerel_surum() == V1 and not g.GUNLUK.exists() and not g.YENI.exists()
    assert s["mesaj"] in _olaylar() and f"[{s['durum']}]" in _olaylar()


def test_ag_hatasi_ayri_bildirilir(kurulum):
    kurulum.hata = urllib.error.URLError("getaddrinfo failed")
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "ag" and "ulaşılamadı" in s["mesaj"] and "UYARI" not in s["mesaj"]
    kurulum.hata = TimeoutError("timed out")
    assert g.baslangic()["durum"] == "ag"


def test_manifest_404(kurulum):
    kurulum.manifest = None
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "sunucu" and "404" in s["mesaj"] and "surum.json" in s["mesaj"] and "UYARI" in s["mesaj"]


@pytest.mark.parametrize("icerik", [b"<html>bakim</html>", b'{"surum": "2026.1.2.1"}', b'["liste"]',
                                    b'{"surum": "2026.1.2.1", "dosyalar": {"../x.py": "00"}}'])
def test_bozuk_manifest(kurulum, icerik):
    kurulum.manifest = icerik
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "bozuk_manifest" and "UYARI" in s["mesaj"]


def test_listede_olup_depoda_olmayan_dosya_404(kurulum):
    """İnceleme madde 26: sürüm listesine depoda olmayan dosya girmiş -> kimse güncelleme alamaz; artık görünür."""
    kurulum.yayimla(V2, ek={"beyan_durum_tarama.py": b""})
    del kurulum.dosyalar["beyan_durum_tarama.py"]
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "sunucu" and "beyan_durum_tarama.py" in s["mesaj"] and "404" in s["mesaj"] and V2 in s["mesaj"]


def test_ozet_uyusmazligi(kurulum):
    kurulum.dosyalar["b.py"] = b"B = 'baska'\n"
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "ozet" and "b.py" in s["mesaj"]


def test_sozdizimi_bozuk_dosya_yerine_konmaz(kurulum):
    kurulum.yayimla(V2, ek={"c.py": b"def bozuk(:\n"})
    s = g.baslangic()
    _degismedi(s)
    assert s["durum"] == "sozdizimi" and "c.py" in s["mesaj"] and not (g.KLASOR / "c.py").exists()


def test_yeni_paket_gerekli_uyarisi_degismedi(kurulum):
    kurulum.yayimla(V2, paket_en_az=2)
    s = g.baslangic()
    assert not s["yeniden"] and s["durum"] == "paket_gerekli" and g.PAKET_ADRESI in s["uyari"] and _surumde(V1)


def test_olay_dosyasi_sinirli(kurulum):
    for i in range(g.OLAY_SATIR + 30):
        g._olay(f"satır {i}\nikinci")
    satirlar = _olaylar().splitlines()
    assert len(satirlar) == g.OLAY_SATIR and satirlar[-1].endswith(f"satır {g.OLAY_SATIR + 29} ikinci")
