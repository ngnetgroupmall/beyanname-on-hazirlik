"""Firma / klasör eşlemesi güvenliği:
  - otomatik (komut) klasör eşlemesi çakışmada yapılmaz, yalnız o firma durur (klasor_cakismasi, _klasor_otomatik);
  - kayıtlı eşlemenin VKN'si mükellef listesindekiyle çelişiyorsa firma işaretlenir ve sorgu engellenir, eşleme SİLİNMEZ;
  - aynı klasörde iki firmanın sonuç dosyaları birleşmez (birikim.onceki_sonuclar kimlik süzgeci).
Gerçek firmalar.json'a ve firma klasörlerine dokunulmaz: FIRMALAR_JSON, MUKELLEF_ONBELLEK ve cikti.FIRMALAR tmp_path'e alınır."""
import json
from types import SimpleNamespace

import pytest

import birikim
import cikti
import onhazirlik as ui


def yaz(p, veri):
    p.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    kok = tmp_path / "Firmalar"
    kok.mkdir()
    monkeypatch.setattr(cikti, "FIRMALAR", kok)
    monkeypatch.setattr(ui, "FIRMALAR_JSON", tmp_path / "firmalar.json")
    monkeypatch.setattr(ui, "MUKELLEF_ONBELLEK", tmp_path / "mukellefler.json")
    ui._ONCEKI_ONBELLEK.clear()
    return kok


def uygulama(eslesme, mukellefler, klasorler, kok):
    for k in klasorler:
        (kok / k).mkdir(exist_ok=True)
    yaz(ui.FIRMALAR_JSON, {"firmalar": eslesme})
    yaz(ui.MUKELLEF_ONBELLEK, {"liste": mukellefler})
    gunluk = []
    obj = SimpleNamespace(_kok_var=lambda: True, _yaz=gunluk.append, secili_id=None, _suz=lambda: None, gunluk=gunluk, luca_firmalar=[])
    obj._listeyi_kur = lambda: ui.Uygulama._listeyi_kur(obj)
    obj._firma_kaydi = lambda mid: next((x for x in obj.tum if x["id"] == mid), None)
    obj._klasor_otomatik = lambda t: ui.Uygulama._klasor_otomatik(obj, t)
    obj._eslesme_kaydet = lambda t, ad, k: ui.Uygulama._eslesme_kaydet(obj, t, ad, k)
    obj._listeyi_kur()
    return obj


def kayitlar():
    return json.loads(ui.FIRMALAR_JSON.read_text(encoding="utf-8"))["firmalar"]


def m(mid, vkn, unvan):
    return {"id": mid, "vkn": vkn, "unvan": unvan}


# ---------------------------------------------------------------- otomatik klasör eşlemesi
def test_tek_guvenilir_eslesme_otomatik_kaydedilir(ortam):
    """Bilinçli davranış (97b8b45) korunur: klasörü tanımsız firma, unvanına uyan tek mevcut klasörle eşlenir."""
    u = uygulama([], [m(1, "1000000001", "KAİZEN REKLAM ÜRÜNLERİ LTD. ŞTİ."), m(2, "2000000002", "ROMA GIDA A.Ş.")], ["Kaizen", "Roma"], ortam)
    t = ui.Uygulama._klasor_otomatik(u, u._firma_kaydi(1))
    assert t and t["klasor"] == "Kaizen" and u.klasor_red_nedeni == ""
    assert [(x["emukellef_id"], x["klasor"], x["vkn"]) for x in kayitlar()] == [(1, "Kaizen", "1000000001")]


def test_klasor_baska_vknli_firmaya_tanimliysa_otomatik_atanmaz(ortam):
    es = [{"ad": "Marmara", "klasor": "Marmara", "emukellef_id": 1, "vkn": "1000000001", "unvan": "MARMARA N A.Ş."}]
    u = uygulama(es, [m(1, "1000000001", "MARMARA N A.Ş."), m(2, "2000000002", "GLOBAL MARMARA DIŞ TİC. LTD. ŞTİ.")], ["Marmara"], ortam)
    assert ui.Uygulama._klasor_otomatik(u, u._firma_kaydi(2)) is None
    assert "başka bir firmaya tanımlı" in u.klasor_red_nedeni and "1000000001" in u.klasor_red_nedeni
    assert any("UYARI" in s for s in u.gunluk)
    assert kayitlar() == es                                # eşleme dosyası değişmedi


def test_ayni_vkn_iki_kayit_ayni_klasoru_kullanabilir(ortam):
    """Tasfiye: aynı VKN'nin ikinci E-Mükellef kaydı aynı klasöre otomatik eşlenir (denetim kayıt no ile değil VKN ile)."""
    es = [{"ad": "Sitaş", "klasor": "Sitaş", "emukellef_id": 1, "vkn": "0340755137", "unvan": "SİTAŞ A.Ş."}]
    u = uygulama(es, [m(1, "0340755137", "SİTAŞ A.Ş."), m(2, "340755137", "TASFİYE HALİNDE SİTAŞ A.Ş.")], ["Sitaş"], ortam)
    t = ui.Uygulama._klasor_otomatik(u, u._firma_kaydi(2))
    assert t and t["klasor"] == "Sitaş"
    assert sorted(x["emukellef_id"] for x in kayitlar() if x["klasor"] == "Sitaş") == [1, 2]


def test_ayni_klasore_birden_cok_eslenmemis_aday_dusuyorsa_atanmaz(ortam):
    mk = [m(1, "1000000001", "CANOĞLU İNŞAAT LTD. ŞTİ."), m(2, "2000000002", "CANOĞLU GIDA A.Ş."), m(3, "3000000003", "ROMA GIDA A.Ş.")]
    u = uygulama([], mk, ["Canoğlu", "Roma"], ortam)
    for mid in (1, 2):
        assert ui.Uygulama._klasor_otomatik(u, u._firma_kaydi(mid)) is None
        assert "eşlenmemiş firma var" in u.klasor_red_nedeni
    assert kayitlar() == []
    assert ui.Uygulama._klasor_otomatik(u, u._firma_kaydi(3))["klasor"] == "Roma"      # ilgisiz firma etkilenmez


def test_toplu_planda_yalniz_cakisan_firma_durur(ortam):
    es = [{"ad": "Marmara", "klasor": "Marmara", "emukellef_id": 1, "vkn": "1000000001", "unvan": "MARMARA N A.Ş."}]
    mk = [m(1, "1000000001", "MARMARA N A.Ş."), m(2, "2000000002", "GLOBAL MARMARA DIŞ TİC. LTD. ŞTİ."), m(3, "3000000003", "ROMA GIDA A.Ş.")]
    u = uygulama(es, mk, ["Marmara", "Roma"], ortam)
    plan, atlanan = ui.Uygulama._toplu_plan_sorgu(u, [1, 2, 3], {"kdv2": True}, sor=False)
    assert [p["id"] for p in plan] == [1, 3]
    assert len(atlanan) == 1 and "otomatik klasör eşlemesi yapılmadı" in atlanan[0][1] and "Marmara" in atlanan[0][1]
    plan, atlanan = ui.Uygulama._toplu_plan_beyan(u, [(1, 11, 2025), (2, 11, 2025), (3, 11, 2025)], sor=False)
    assert [p["id"] for p in plan] == [1, 3] and len(atlanan) == 1


def test_klasor_cakismasi_saf():
    t = {"id": 2, "vkn": "2000000002", "unvan": "GLOBAL MARMARA LTD."}
    kayit = [{"emukellef_id": 1, "klasor": "MARMARA", "vkn": "", "ad": "Marmara"}]
    tum = [{"id": 1, "vkn": "1000000001", "unvan": "MARMARA N", "klasor": "Marmara"}, t]
    assert ui.klasor_cakismasi(t, "Marmara", kayit, tum, ["Marmara"])                  # büyük/küçük harf farkı + VKN listeden
    assert ui.klasor_cakismasi(t, "Marmara", [{"emukellef_id": 1, "klasor": "Marmara", "vkn": ""}], [t], ["Marmara"])   # VKN bilinmiyor: güvenli değil
    assert ui.klasor_cakismasi(t, "Roma", kayit, tum, ["Marmara", "Roma"]) == ""       # başka klasör
    assert ui.klasor_cakismasi(t, "Marmara", [{"emukellef_id": 2, "klasor": "Marmara", "vkn": "9"}], tum, ["Marmara"]) == ""   # kendi kaydı
    assert ui.vkn_sade("0340755137") == ui.vkn_sade(" 340755137 ") == "340755137"


# ---------------------------------------------------------------- VKN uyuşmazlığı
def test_vkn_degisince_esleme_isaretlenir_engellenir_ama_silinmez(ortam):
    es = [{"ad": "Eski", "klasor": "Örnek", "emukellef_id": 5, "vkn": "1000000001", "unvan": "ESKİ A.Ş.", "luca_sirket_id": 23}]
    u = uygulama(es, [m(5, "2000000002", "YENİ FİRMA A.Ş."), m(6, "3000000003", "ROMA GIDA A.Ş.")], ["Örnek", "Roma"], ortam)
    t = u._firma_kaydi(5)
    assert t["klasor"] == "Örnek" and t["luca"] == "23"    # eşleme sessizce düşürülmez (otomatik yeniden eşleme aynı klasöre dönerdi)
    assert "1000000001" in t["vkn_uyusmazligi"] and "2000000002" in t["vkn_uyusmazligi"]
    assert "VKN UYUŞMAZLIĞI" in t["goster"] and ui.vkn_engeli(t)
    assert kayitlar() == es                                # eşleme silinmedi
    assert not u._firma_kaydi(6).get("vkn_uyusmazligi") and ui.vkn_engeli(u._firma_kaydi(6)) == ""
    # sorgu engeli: toplu planda yalnız bu firma atlanır, diğeri sürer
    plan, atlanan = ui.Uygulama._toplu_plan_sorgu(u, [5, 6], {"kdv2": True}, sor=False)
    assert [p["id"] for p in plan] == [6] and atlanan[0][0] == "Eski" and "VKN uyuşmazlığı" in atlanan[0][1]
    plan, atlanan = ui.Uygulama._toplu_plan_beyan(u, [(5, 11, 2025), (6, 11, 2025)], sor=False)
    assert [p["id"] for p in plan] == [6] and "VKN uyuşmazlığı" in atlanan[0][1]
    # Claude'un Luca işi de eski Luca şirketiyle başlatılmaz
    red = ui.Uygulama._luca_istek_dogrula(u, {"islem": "js", "firma": 5, "ay": 11, "yil": 2025}, "k1")
    assert isinstance(red, str) and "VKN uyuşmazlığı" in red
    assert [x for x in kayitlar() if x["emukellef_id"] == 5] == es     # çelişkili eşleme olduğu gibi duruyor


def test_vkn_ayni_ya_da_bos_ise_engel_yok(ortam):
    es = [{"ad": "A", "klasor": "A", "emukellef_id": 1, "vkn": "0340755137", "unvan": "A", "luca_sirket_id": 7},
          {"ad": "B", "klasor": "B", "emukellef_id": 2, "vkn": "", "unvan": "B"},
          {"ad": "C", "klasor": "C", "emukellef_id": 3, "vkn": "3000000003", "unvan": "C"},
          {"ad": "D", "klasor": "D", "emukellef_id": 4, "vkn": "4000000004", "unvan": "D"}]
    mk = [m(1, "340755137", "A LTD."), m(2, "2000000002", "B LTD."), m(3, "", "C LTD.")]          # 4: mükellef listesinde yok
    u = uygulama(es, mk, ["A", "B", "C", "D"], ortam)
    assert [bool(x.get("vkn_uyusmazligi")) for x in u.tum] == [False] * 4
    assert all(x["klasor"] for x in u.tum) and "UYUŞMAZLIĞI" not in "".join(x["goster"] for x in u.tum)
    ok = ui.Uygulama._luca_istek_dogrula(u, {"islem": "js", "firma": 1, "ay": 11, "yil": 2025}, "k1")
    assert isinstance(ok, tuple) and ok[0]["sirket_id"] == "7"


def test_vkn_uyusmazliginda_otomatik_klasor_de_yapilmaz(ortam):
    """Başka bilgisayardan gelen eşleme (klasör burada yok -> öneri) + VKN çelişkisi: unvandan yeniden eşleme de yapılmaz."""
    es = [{"ad": "Eski", "klasor": "Yok Klasör", "emukellef_id": 5, "vkn": "1000000001", "unvan": "ESKİ A.Ş."}]
    u = uygulama(es, [m(5, "2000000002", "ROMA GIDA A.Ş.")], ["Roma"], ortam)
    t = u._firma_kaydi(5)
    assert t["klasor"] is None and t["vkn_uyusmazligi"]
    assert ui.Uygulama._klasor_otomatik(u, t) is None and "VKN uyuşmazlığı" in u.klasor_red_nedeni
    assert kayitlar() == es


# ---------------------------------------------------------------- aynı klasörde iki firmanın sonuçları
def sonuc(sorgu, zaman, durum="kayit_yok"):
    return {"sorgu": sorgu, "kapsam": "Kasım", "durum": durum, "mesaj": "", "kolonlar": [], "satirlar": [], "toplam": None, "sorgu_zamani": zaman}


def dosya(kok, ad, sonuclar, **kimlik):
    d = kok / "Örnek" / "KDV" / "2025-11" / "01_Kaynaklar" / "E-Mukellef"
    d.mkdir(parents=True, exist_ok=True)
    yaz(d / f"{ad} E-Mukellef Sorgulari.json", dict(yil=2025, ay=11, olusturma=sonuclar[0]["sorgu_zamani"], sonuclar=sonuclar, **kimlik))


@pytest.fixture
def karisik(ortam):
    dosya(ortam, "A1", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], emukellef_id=1)
    dosya(ortam, "A2", [sonuc("TÖDEB Bilgileri", "03.12.2025 10:00:00")], emukellef_id=1)
    dosya(ortam, "B1", [sonuc("Toplu POS Sorgulama", "02.12.2025 10:00:00")], emukellef_id=2)
    dosya(ortam, "Eski", [sonuc("İthalde Ödenen KDV", "01.11.2025 10:00:00")])           # kimliksiz eski dosya
    return ortam


def adlar(s):
    return sorted(x["sorgu"] for x in s)


def test_birikim_cagiranin_kimligiyle_suzulur(karisik):
    gunluk = []
    a = birikim.onceki_sonuclar("Örnek", 2025, 11, gunluk.append, kimlik={"emukellef_id": 1})
    assert adlar(a) == ["TÖDEB Bilgileri", "Vergi Borcu", "İthalde Ödenen KDV"]         # kimliksiz eski dosya korunur
    assert any("başka bir firmaya ait" in s and "B1" in s for s in gunluk)
    gecerli = []
    b = birikim.onceki_sonuclar("Örnek", 2025, 11, gecerli=gecerli, kimlik={"emukellef_id": 2, "vkn": "2000000002"})
    assert adlar(b) == ["Toplu POS Sorgulama", "İthalde Ödenen KDV"] and len(gecerli) == 2


def test_birikim_ayni_vknnin_iki_kaydi_birlikte_kalir(karisik):
    """Tasfiye: çağıran aynı VKN'nin tüm E-Mükellef no'larını verir (onhazirlik.firma_kimligi); sonuçlar ayrılmaz."""
    s = birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": [1, 2]})
    assert len(s) == 4
    tum = [{"id": 1, "vkn": "0340755137"}, {"id": 2, "vkn": "340755137"}, {"id": 3, "vkn": "3000000003"}]
    assert ui.firma_kimligi(tum[0], tum) == {"emukellef_id": [1, 2], "vkn": "0340755137"}
    assert ui.firma_kimligi(tum[2], tum)["emukellef_id"] == [3]
    assert ui.firma_kimligi({"id": 9, "vkn": ""}, [{"id": 8, "vkn": ""}])["emukellef_id"] == [9]     # boş VKN'ler eş sayılmaz


def test_birikim_kimlik_verilmezse_karisik_klasorde_en_yeni_firma(karisik):
    """Çağıran kimlik vermediyse (ör. tarayici.py) iki firmanın sonuçları yine birleşmez: en yeni kimlikli dosyanın firması."""
    gunluk = []
    s = birikim.onceki_sonuclar("Örnek", 2025, 11, gunluk.append)
    assert adlar(s) == ["TÖDEB Bilgileri", "Vergi Borcu", "İthalde Ödenen KDV"] and gunluk


def test_birikim_tek_firmali_klasor_degismez(ortam):
    """Geri uyum: tek kimlik (ya da hiç kimlik yok) varsa süzme yapılmaz; kimliksiz dosyalar her çağırana verilir."""
    dosya(ortam, "A1", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], emukellef_id=1)
    dosya(ortam, "Eski", [sonuc("İthalde Ödenen KDV", "01.11.2025 10:00:00")])
    assert len(birikim.onceki_sonuclar("Örnek", 2025, 11)) == 2
    assert len(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": 1})) == 2
    assert len(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"vkn": "1000000001"})) == 2       # id'siz çağıran: karşılaştırılamayan çelişmez
    assert adlar(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": 7})) == ["İthalde Ödenen KDV"]


def test_birikim_vkn_ile_suzme(ortam):
    dosya(ortam, "V1", [sonuc("Vergi Borcu", "01.12.2025 10:00:00")], vkn="0340755137")
    dosya(ortam, "V2", [sonuc("Toplu POS Sorgulama", "02.12.2025 10:00:00")], vkn="2000000002")
    assert adlar(birikim.onceki_sonuclar("Örnek", 2025, 11, kimlik={"emukellef_id": 1, "vkn": "340755137"})) == ["Vergi Borcu"]


def test_onceki_durumu_ve_pano_kimligi_gecirir(karisik):
    a = ui.onceki_durumu("Örnek", 11, 2025, kimlik={"emukellef_id": [1], "vkn": ""})
    b = ui.onceki_durumu("Örnek", 11, 2025, kimlik={"emukellef_id": [2], "vkn": ""})
    assert a["kayit"] == 3 and b["kayit"] == 2             # önbellek de firmaya göre ayrı
    assert a["son"].startswith("03.12.2025") and b["son"].startswith("02.12.2025")
    import pano
    s = pano.satir_oku(ui, {"id": 2, "unvan": "B LTD.", "vkn": "", "klasor": "Örnek"}, 11, 2025, str(karisik))
    assert s["son"].startswith("02.12.2025") and not s["okuma_hatasi"]
