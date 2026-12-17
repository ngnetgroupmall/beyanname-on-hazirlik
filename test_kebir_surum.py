"""Luca dosya kaydı (cikti.luca_kaydet): yalnız EN YENİ indirme aynı içerikliyse yazılmaz; kebirde ayrıca bugünkü olmalı.
A -> B -> A'da son A yeni dosya olur (kontroller en yeni dosyayı okur); içeriği değişmeyen kebir ertesi gün yeniden yazılır
(kapanış kapısının 24 saat kuralı dosya adındaki indirme zamanına bakar). Gerçek firma klasörüne yazılmaz (tmp_path)."""
import io
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl
import pytest

import cikti

BAS, BIT = date(2025, 1, 1), date(2025, 12, 31)


def xlsx(v):
    w = openpyxl.Workbook()
    w.active.append(["Sürüm", v])
    b = io.BytesIO()
    w.save(b)
    return b.getvalue()


@pytest.fixture
def kok(tmp_path, monkeypatch):
    monkeypatch.setattr(cikti, "FIRMALAR", tmp_path)
    (tmp_path / "Örnek").mkdir()                         # firma klasörünü program açmaz
    return tmp_path


def kaydet(v, tur="kebir", bas=BAS, bit=BIT):
    return cikti.luca_kaydet("Örnek", "Örnek", 2025, 11, tur, xlsx(v), bas, bit, lambda m: None)


def dune_tasi(yol):
    """Dosyayı dün indirilmiş gibi yapar (ad + dosya zamanı)."""
    dun = datetime.now() - timedelta(days=1)
    yeni = yol.with_name(yol.name.replace(f"(indirme {datetime.now():%d.%m.%Y})", f"(indirme {dun:%d.%m.%Y})"))
    assert yeni != yol
    os.rename(yol, yeni)
    os.utime(yeni, (dun.timestamp(), dun.timestamp()))
    return yeni


def en_yeni(klasor):
    return max(klasor.glob("*.xlsx"), key=cikti._indirme_sirasi)


def test_kebir_a_b_a_son_a_yeni_dosya_ve_en_yeni(kok):
    a1, d1 = kaydet("A")
    time.sleep(1.1)
    b, d2 = kaydet("B")
    time.sleep(1.1)
    a2, d3 = kaydet("A")
    assert d1 == "yeni" and d2 == "yeni_ad" and d3 == "yeni_ad"
    assert len({a1, b, a2}) == 3
    # kullanıcı kararı 13.12.2026: aynı içerikli eski kebir (a1) silinir, farklı içerikli (b) kalır
    assert sorted(a1.parent.glob("*.xlsx")) == sorted([b, a2]) and not a1.exists()
    assert en_yeni(a1.parent) == a2                      # programın sıralaması
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    ko = pytest.importorskip("kdv_ortak")                # kapanış kontrollerinin seçtiği dosya (dağıtımda yok: yoksa atlanır)
    assert Path(ko.en_yeni_kebir(a1.parent.parent.parent)) == a2
    assert cikti._xlsx_hucre_ozeti(a2.read_bytes()) == cikti._xlsx_hucre_ozeti(xlsx("A"))


def test_kebir_ayni_gun_ayni_icerik_yeniden_yazilmaz(kok):
    a1, d1 = kaydet("A")
    a2, d2 = kaydet("A")
    assert (d1, d2) == ("yeni", "ayni") and a1 == a2
    assert len(list(a1.parent.glob("*.xlsx"))) == 1


def test_kebir_a_b_b_son_b_yeniden_yazilmaz(kok):
    kaydet("A")
    time.sleep(1.1)
    b1, _ = kaydet("B")
    b2, d = kaydet("B")
    assert d == "ayni" and b1 == b2 and len(list(b1.parent.glob("*.xlsx"))) == 2


def test_kebir_ertesi_gun_ayni_icerik_yeni_dosya(kok):
    """Tazelik: dünkü kebirle aynı içerik bugün yeniden indirilince bugünün adıyla yeni dosya oluşur."""
    eski = dune_tasi(kaydet("A")[0])
    yeni, d = kaydet("A")
    assert d == "yeni" and yeni != eski and not eski.exists()        # aynı içerikli dünkü kopya silinir (13.12.2026)
    assert f"(indirme {datetime.now():%d.%m.%Y})" in yeni.name
    assert en_yeni(yeni.parent) == yeni
    assert kaydet("A") == (yeni, "ayni")                 # aynı gün ikinci indirme yine yazılmaz


def test_kebir_baska_aralikli_daha_yeni_dosya_varsa_yeniden_yazilir(kok):
    """Kontroller klasördeki EN YENİ kebiri tarih aralığına bakmadan seçer: araya başka aralıklı kebir girdiyse A yeniden yazılır."""
    a1, _ = kaydet("A")
    time.sleep(1.1)
    kaydet("B", bas=date(2025, 11, 1), bit=date(2025, 11, 30))
    time.sleep(1.1)
    a2, d = kaydet("A")
    assert d == "yeni_ad" and a2 != a1 and en_yeni(a1.parent) == a2


@pytest.mark.parametrize("tur", ["mizan", "hesap_plani", "utts", "esmm_alis", "bordro"])
def test_diger_turler_baska_gun_ayni_icerik_yazilmaz(kok, tur):
    """Kebir dışındaki türlerde eski davranış korunur: içerik aynıysa (başka gün de olsa) yeni dosya yazılmaz."""
    eski = dune_tasi(kaydet("A", tur)[0])
    yol, d = kaydet("A", tur)
    assert (yol, d) == (eski, "ayni") and len(list(eski.parent.glob("*.xlsx"))) == 1


def test_mizan_a_b_a_son_a_en_yeni(kok):
    a1, _ = kaydet("A", "mizan")
    time.sleep(1.1)
    kaydet("B", "mizan")
    time.sleep(1.1)
    a2, d = kaydet("A", "mizan")
    assert d == "yeni_ad" and a2 != a1
    assert max((p for p in a1.parent.glob("*Luca Mizan*.xlsx")), key=cikti._indirme_sirasi) == a2


def test_turler_birbirini_etkilemez(kok):
    """Aynı klasördeki (Luca) farklı tür dosyaları birbirinin 'en yeni'si sayılmaz."""
    m, _ = kaydet("A", "mizan")
    time.sleep(1.1)
    kaydet("A", "hesap_plani")
    assert kaydet("A", "mizan") == (m, "ayni")


def test_bozuk_en_yeni_dosya_ayni_sayilmaz(kok):
    a1, _ = kaydet("A")
    a1.write_bytes(b"bozuk")
    a2, d = kaydet("A")
    assert d == "yeni_ad" and a2 != a1 and a1.read_bytes() == b"bozuk"     # eski dosyanın üzerine yazılmaz


def test_belge_kaydet_varsayilan_davranis_korunur(tmp_path):
    """Beyanname PDF'i vb. tek dosya kayıtları: ad + saatli sürümler arasında aynı içerik varsa yazılmaz (değişmedi)."""
    g = lambda m: None
    a, d1 = cikti.belge_kaydet(tmp_path, "Belge", ".pdf", b"A", gunluk=g)
    b, d2 = cikti.belge_kaydet(tmp_path, "Belge", ".pdf", b"B", gunluk=g)
    a2, d3 = cikti.belge_kaydet(tmp_path, "Belge", ".pdf", b"A", gunluk=g)
    assert (d1, d2, d3) == ("yeni", "yeni_ad", "ayni") and a2 == a and b != a
    zorla, d4 = cikti.belge_kaydet(tmp_path, "Belge", ".pdf", b"A", gunluk=g, karsilastir=())
    assert d4 == "yeni_ad" and zorla not in (a, b)


def test_indirme_sirasi_adlardan(tmp_path):
    adlar = ["X (indirme 05.12.2026).xlsx", "X (indirme 05.12.2026) (17-46-47).xlsx", "X (indirme 05.12.2026) (17-46-47-2).xlsx",
             "X (indirme 10.12.2026) (01-32-50).xlsx", "X (indirme 10.12.2025) (23-59-59).xlsx"]
    eski = (datetime.now() - timedelta(days=400)).timestamp()
    for a in adlar:
        (tmp_path / a).touch()
        os.utime(tmp_path / a, (eski, eski))
    sirali = [p.name for p in sorted(tmp_path.glob("*.xlsx"), key=cikti._indirme_sirasi)]
    assert sirali == [adlar[4], adlar[0], adlar[1], adlar[2], adlar[3]]


def test_kebir_tekrari_silinir_farkli_icerik_ve_baska_aralik_kalir(kok):
    """Kullanıcı kararı 13.12.2026: yalnız aynı aralıklı ve hücre içeriği birebir aynı eski kebirler silinir."""
    a_dun = dune_tasi(kaydet("A")[0])
    baska = kaydet("A", bas=date(2025, 11, 1), bit=date(2025, 11, 30))[0]      # aynı içerik, başka aralık: dokunulmaz
    time.sleep(1.1)
    b, _ = kaydet("B")
    time.sleep(1.1)
    a2, d = kaydet("A")
    assert d == "yeni_ad" and not a_dun.exists() and b.exists() and baska.exists() and a2.exists()


def test_kebir_tekrari_yeni_dosya_okunamazsa_silmez(kok, monkeypatch, tmp_path):
    eski = dune_tasi(kaydet("A")[0])
    assert cikti.kebir_tekrarlarini_sil(tmp_path / "yok.xlsx", [eski], cikti._xlsx_hucre_ozeti(xlsx("A"))) == []
    assert eski.exists()
