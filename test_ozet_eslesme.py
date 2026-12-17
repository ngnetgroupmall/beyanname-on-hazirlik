"""E-Mükellef ↔ Luca Akıllı Entegrasyon belge karşılaştırması (13.12.2026): eşleşme kuralı aynı (ETTN ya da VKN + no);
VKN baştaki sıfır normalizasyonu (TCKN'ye dokunmadan) ve kimlik uyuşmazlığı UYARI satırları."""
import ozet

NO = "ABC2025000000001"
TAMAM = {"durum": "kayit_yok", "satirlar": []}


def luca(*satirlar):
    """Luca AE satırı: Tarih, Belge no, VKN/TCKN, Ünvan, Belge türü, Kaynak, Onay, Fiş no, İptal/itiraz, ETTN"""
    return {"durum": "veri", "satirlar": [["05.11.2025", no, vkn, "Satıcı A.Ş.", "e-Fatura", "GİB", "Onaylı", "", "", ettn] for no, vkn, ettn in satirlar]}


def emk(no=NO, vkn="1000000001", ettn=""):
    return {"no": no, "satici_vkn": vkn, "ettn": ettn, "tarih": "05.11.2025", "satici": "Satıcı A.Ş."}


def karsilastir(l, kayitlar):
    return ozet._luca_belge_karsilastir("Alış belgeleri", l, [TAMAM, TAMAM], kayitlar, "satici")


def test_ayni_vkn_no_farkli_ettn_uyari():
    s = karsilastir(luca((NO, "1000000001", "UUID-A")), [emk(ettn="UUID-B")])
    assert "olmayan 0**" in s[0] and "olmayan 0." in s[0]               # eşleşme davranışı değişmedi
    uyari = [x for x in s if "UYARI" in x]
    assert len(uyari) == 1 and "ETTN FARKLI" in uyari[0] and "UUID-A" in uyari[0] and "UUID-B" in uyari[0] and NO in uyari[0]


def test_ayni_ettn_farkli_no_uyari():
    s = karsilastir(luca(("XYZ2025000000009", "1000000001", "uuid-a")), [emk(ettn="UUID-A")])
    assert "olmayan 0**" in s[0] and "olmayan 0." in s[0]
    uyari = [x for x in s if "UYARI" in x]
    assert len(uyari) == 1 and "aynı ETTN" in uyari[0] and "XYZ2025000000009" in uyari[0] and NO in uyari[0]


def test_ayni_ettn_farkli_vkn_uyari():
    s = karsilastir(luca((NO, "2000000002", "UUID-A")), [emk(ettn="UUID-A")])
    assert any("aynı ETTN" in x and "2000000002" in x for x in s)


def test_tutarli_eslesmede_uyari_yok():
    s = karsilastir(luca((NO, "1000000001", "UUID-A")), [emk(ettn="uuid-a")])
    assert len(s) == 1 and "UYARI" not in s[0]


def test_bir_tarafta_ettn_bossa_uyari_yok():
    assert len(karsilastir(luca((NO, "1000000001", "")), [emk(ettn="UUID-B")])) == 1
    assert len(karsilastir(luca((NO, "1000000001", "UUID-A")), [emk(ettn="")])) == 1
    assert len(karsilastir(luca((NO, "", "UUID-A")), [emk(ettn="UUID-A")])) == 1       # Luca'da VKN boş: karşılaştırılmaz


def test_vkn_bastaki_sifir_eslesir():
    s = karsilastir(luca((NO, "123456789", "")), [emk(vkn="0123456789")])       # Luca 9 haneli yazmış
    assert len(s) == 1 and "olmayan 0**" in s[0] and "olmayan 0." in s[0], s
    s = karsilastir(luca((NO, "0123456789", "")), [emk(vkn="123456789")])
    assert len(s) == 1 and "olmayan 0**" in s[0], s


def test_tckn_sifir_atilmaz():
    assert ozet._vkn_anahtar("01234567890") == "01234567890" and ozet._vkn_anahtar("0123456789") == "123456789"
    assert ozet._vkn_anahtar("123.456.789-0") == "1234567890" and ozet._vkn_anahtar(None) == ""
    s = karsilastir(luca((NO, "1234567890", "")), [emk(vkn="01234567890")])     # 11 haneli TCKN ≠ 10 haneli VKN
    assert "olmayan 1**" in s[0] and "olmayan 1." in s[0], s


def test_eslesmeyenler_yine_listelenir():
    s = karsilastir(luca(("LUC2025000000001", "3000000003", "UUID-L")), [emk(ettn="UUID-E")])
    assert "olmayan 1**" in s[0] and "olmayan 1." in s[0] and not any("UYARI" in x for x in s)
    assert any("Luca'da olmayanlar" in x for x in s) and any("E-Mükellef'te olmayanlar" in x for x in s)
