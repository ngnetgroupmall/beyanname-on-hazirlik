"""GİB → E-Mükellef aktarım doğrulaması (13.12.2026): JSON olmayan aktarım yanıtı başarı sayılmaz; aktarılan belgeler son listede
KİMLİKLERİYLE (belge no / ETTN; e-arşivde satıcı VKN + no) aranır, yalnız sayıyla değil. Çevrimdışı: ağ çağrıları taklit edilir."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

import emukellef

NO1, NO2 = "ABC2025000000001", "ABC2025000000002"
ETTN1 = "11111111-2222-3333-4444-555555555555"


def ef(no, ettn="x"):
    """_efatura_liste satırı (EFATURA_KOLON adlarıyla)."""
    d = {ad: "" for ad in emukellef.EFATURA_KOLON.values()}
    d.update({"id": ettn, "Belge no": no, "Düzenleme tarihi": "05.11.2025", "Satıcı VKN": "1000000001", "Satıcı": "Satıcı A.Ş.",
              "Vergi hariç": "100,00", "Vergiler": "20,00", "İskonto": "0,00", "Ödenecek": "120,00", "Tevkifat matrahı": "0,00"})
    return d


def efatura(monkeypatch, gib, liste, yanit=None):
    """gib: GİB sorgu yanıtındaki data; liste: aktarımdan sonraki E-Mükellef listesi; yanit: aktarım yanıtı (None = JSON değil)."""
    monkeypatch.setattr(emukellef, "_json_tekrarli", lambda *a: {"success": True, "data": gib})

    def post(*a):
        if yanit is None:
            return SimpleNamespace(json=lambda: json.loads("boş yanıt"))
        return SimpleNamespace(json=lambda: yanit)
    monkeypatch.setattr(emukellef, "_post", post)
    monkeypatch.setattr(emukellef, "_efatura_liste", lambda *a: liste)
    return emukellef.e_fatura(None, 1, 11, 2025, gunluk=lambda m: None)


# ------------------------------------------------------------------ e-fatura
def test_json_olmayan_yanit_ve_bos_liste_hata(monkeypatch):
    s = efatura(monkeypatch, [{"id": 1}], [])
    assert s["durum"] == "hata" and "0 yeni fatura" in s["mesaj"] and "okunamadı" in s["mesaj"], s["mesaj"]


def test_json_olmayan_yanit_belge_listede_bulunursa_veri(monkeypatch):
    s = efatura(monkeypatch, [{"id": 1, "belge_no": NO1}], [ef(NO1)])
    assert s["durum"] == "veri" and "okunamadı" in s["mesaj"], s["mesaj"]


def test_aktarilan_belge_listede_yoksa_hata_sayi_tutsa_da(monkeypatch):
    # yeni fatura NO2 bekleniyor; listede eski NO1 var: sayılar eşit (1 = 1) ama kimlik tutmuyor
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO2}], [ef(NO1)], yanit={"success": True})
    assert s["durum"] == "hata" and NO2 in s["mesaj"] and "son listede YOK" in s["mesaj"], s["mesaj"]
    assert len(s["satirlar"]) == 1                                  # eldeki liste yine verilir (kısmi)


def test_aktarilan_belge_listede_varsa_veri(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO2}, {"id": None, "fatura_no": NO1}], [ef(NO1), ef(NO2)], yanit={"success": True})
    assert s["durum"] == "veri" and "1 yeni fatura" in s["mesaj"] and "YOK" not in s["mesaj"], s["mesaj"]


def test_ettn_alaniyla_dogrulama(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "ettn": ETTN1.upper()}], [ef(NO1, ETTN1)], yanit={"success": True})
    assert s["durum"] == "veri", s["mesaj"]
    s = efatura(monkeypatch, [{"id": 7, "ettn": ETTN1}], [ef(NO1, "baska")], yanit={"success": True})
    assert s["durum"] == "hata", s["mesaj"]


def test_kimlik_alani_yoksa_sayi_karsilastirilir(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7}, {"id": 8}], [ef(NO1)], yanit={"success": True})
    assert s["durum"] == "hata" and "2 fatura aktarıldı" in s["mesaj"], s["mesaj"]
    s = efatura(monkeypatch, [{"id": 7}], [ef(NO1)], yanit={"success": True})
    assert s["durum"] == "veri" and "doğrulanamadı" in s["mesaj"], s["mesaj"]


def test_id_alanindaki_uuid_ettn_sayilmaz():
    assert emukellef._gib_kayit_kimligi({"id": ETTN1, "tutar": 5, "aktif": True}) == (set(), set())
    assert emukellef._gib_kayit_kimligi({"id": 3, "no": f"<b>{NO1.lower()}</b>", "UUID": ETTN1}) == ({NO1}, {ETTN1})


def test_aktarim_reddi_hata_kalir(monkeypatch):
    s = efatura(monkeypatch, [{"id": 7, "fatura_no": NO1}], [], yanit={"success": False})
    assert s["durum"] == "hata" and "aktarılamadı" in s["mesaj"], s["mesaj"]


def test_aktarim_yoksa_dogrulama_calismaz(monkeypatch):
    s = efatura(monkeypatch, [{"id": None, "fatura_no": NO1}], [ef(NO1)], yanit={"success": True})
    assert s["durum"] == "veri" and "0 yeni fatura" in s["mesaj"], s["mesaj"]
    s = efatura(monkeypatch, [], [])
    assert s["durum"] == "kayit_yok", s["mesaj"]


# ------------------------------------------------------------------ e-arşiv
def ea(no, vkn="1000000001", tarih="05.11.2025"):
    d = {ad: "" for ad in emukellef.EARSIV_KOLON.values()}
    d.update({"id": "9", "Belge no": no, "Satıcı VKN": vkn, "Düzenleme tarihi": tarih})
    return d


def earsiv(monkeypatch, gib_belgeleri, listeler):
    """gib_belgeleri: ilk gün GİB'in döndürdüğü belgeler; listeler: _earsiv_liste'nin sırayla döndürecekleri
    (çağrı sırası: ay, sonraki ay [GİB öncesi mevcutlar], ay [son liste], gerekirse sonraki ay)."""
    cagri = {"documents": 0, "liste": 0}

    def post(ctx, sayfa, yol, form=None):
        return yol

    def js(yol, ad):
        if ad == "checkauth":
            return {"success": True}
        if ad == "documents":
            cagri["documents"] += 1
            return {"success": True, "data": {"result": gib_belgeleri if cagri["documents"] == 1 else []}}
        return {"success": True}                                    # document_id: aktarım "başarılı"

    def liste(*a):
        cagri["liste"] += 1
        return listeler[min(cagri["liste"], len(listeler)) - 1]
    monkeypatch.setattr(emukellef, "_post", post)
    monkeypatch.setattr(emukellef, "_json", js)
    monkeypatch.setattr(emukellef, "_earsiv_liste", liste)
    s = emukellef.e_arsiv(None, 1, 11, 2025, bugun=date(2025, 11, 6), gunluk=lambda m: None)
    return s, cagri


GIB = [{"documentNumber": NO2, "sellerTaxNumber": "0123456789"}]


def test_earsiv_aktarilan_son_listede_yoksa_hata(monkeypatch):
    s, cagri = earsiv(monkeypatch, GIB, [[ea(NO1)], [], [ea(NO1)], []])
    assert s["durum"] == "hata" and NO2 in s["mesaj"] and "son listede YOK" in s["mesaj"], s["mesaj"]
    assert cagri["liste"] == 4                                      # bulunamayınca sonraki ayın listesine de bakıldı


def test_earsiv_aktarilan_son_listede_varsa_veri(monkeypatch):
    s, cagri = earsiv(monkeypatch, GIB, [[ea(NO1)], [], [ea(NO1), ea(NO2, "123456789")]])       # VKN baştaki sıfırsız yazılmış
    assert s["durum"] == "veri" and "1 yeni fatura" in s["mesaj"] and "YOK" not in s["mesaj"], s["mesaj"]
    assert cagri["liste"] == 3                                      # ek liste çağrısı yok


def test_earsiv_aktarilan_sonraki_ay_listesinde(monkeypatch):
    s, _ = earsiv(monkeypatch, GIB, [[ea(NO1)], [], [ea(NO1)], [ea(NO2, "0123456789", "01.12.2025")]])
    assert s["durum"] == "veri" and "YOK" not in s["mesaj"], s["mesaj"]


def test_earsiv_yeni_aktarim_yoksa_degismez(monkeypatch):
    s, cagri = earsiv(monkeypatch, [{"documentNumber": NO1, "sellerTaxNumber": "1000000001"}], [[ea(NO1)], [], [ea(NO1)]])
    assert s["durum"] == "veri" and "0 yeni fatura" in s["mesaj"] and cagri["liste"] == 3, s["mesaj"]


@pytest.mark.parametrize("vkn,no,beklenen", [("0123456789", " abc1 ", ("123456789", "ABC1")), ("01234567890", "X", ("01234567890", "X")),
                                              ("", None, ("", ""))])
def test_vkn_no_anahtari(vkn, no, beklenen):
    assert emukellef._vkn_no_anahtari(vkn, no) == beklenen
