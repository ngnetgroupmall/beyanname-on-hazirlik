"""İkinci Luca hesabı (15.12.2026): yan oturuma yönlendirme, olay etiketleri, salt okuma koruması ve arayüzdeki istek doğrulama /
eşleme önerisi (Chrome'suz)."""
import queue
from types import SimpleNamespace

import pytest

import onhazirlik as ui
import tarayici


@pytest.fixture
def isci():
    q = queue.Queue()
    ana = tarayici.Isci(q, baslat=False)            # iş parçacığı başlatmadan
    ana.p = object()                                # sahte Playwright (Chrome açılmaz)
    return ana, q


def bosalt(q):
    return [q.get() for _ in range(q.qsize())]


def test_yonlendirme(isci):
    ana, _ = isci
    assert ana._luca_hedef({"luca_hesap": "ana"}) is ana and ana._luca_hedef({}) is ana
    yan = ana._luca_hedef({"luca_hesap": "ikinci"})
    assert isinstance(yan, tarayici.LucaYanOturum) and yan is ana.yan
    assert ana._luca_hedef({"luca_hesap": "ikinci"}) is yan
    assert yan.profil.name == "chrome-profil-luca-ikinci" and yan.profil != ana.profil
    assert yan.salt_okuma and not ana.salt_okuma and yan.luca_hesap == "ikinci"
    assert yan.iptal_istendi is ana.iptal_istendi
    assert not hasattr(yan, "thread")


def test_olaylar(isci):
    ana, q = isci
    yan = ana._yan_al()
    bosalt(q)
    yan._olay("luca_firmalar", [("1", "SEDA YARAT")])
    yan._olay("luca_giris_sonuc", {"durum": "tamam", "mesaj": ""})
    yan._olay("log", "x")
    o = bosalt(q)
    assert o[0] == ("luca_firmalar_ikinci", [("1", "SEDA YARAT")])
    assert o[1] == ("luca_giris_sonuc", {"durum": "tamam", "mesaj": "", "hesap": "ikinci"})
    assert o[2] == ("log", "x")
    yan.luca, yan.ctx = True, object()
    yan._olay("durum", {})
    d = q.get()
    assert d[0] == "durum" and d[1]["luca2"] is True and d[1]["luca"] is None


def test_salt_okuma(isci):
    ana, q = isci
    yan = ana._yan_al()
    g = yan._luca_getir(None, "1", "2", "efatura", 11, 2026, "x")
    assert g["sorun"] is False and "yapılmadı" in g["not"]
    assert yan._luca_sorgu("luca_utts", {"luca_sirket_id": "1"}, 11, 2026, [])["durum"] == "calistirilmadi"
    with pytest.raises(tarayici.GirisYapilamadi):
        yan._luca_oto_oturum()
    bosalt(q)
    ana._g_luca_islem({"id": "k1", "hesap": "ikinci", "yazma": True, "islem": "js"})
    ana._g_luca_islem({"id": "k2", "hesap": "ikinci", "robot": "sgk", "islem": "betik"})
    ana._g_luca_islem({"id": "k3", "hesap": "ikinci", "islem": "durum"})
    o = [x for x in bosalt(q) if x[0] == "luca_islem_sonuc"]
    assert "Luca penceresi" in o[0][1]["ozet"]["hata"]          # yazma işi de yan oturuma gider (18.12.2026; oturum yok)
    assert "robot" in o[1][1]["ozet"]["hata"]                   # robot kapalı
    assert "Luca penceresi" in o[2][1]["ozet"]["hata"]          # okuma işi yan oturuma gitti (oturum yok)
    ana._g_luca_islem({"id": "k4", "hesap": "ikinci", "islem": "js"})
    assert "Luca penceresi" in q.get()[1]["ozet"]["hata"]       # js de yan oturuma gider


def test_kimlik_karismaz(isci, tmp_path, monkeypatch):
    ana, q = isci
    yan = ana._yan_al()
    monkeypatch.setattr(tarayici, "LUCA_KIMLIK", tmp_path / "kimlik.json")
    monkeypatch.setattr(tarayici.luca, "luca_sayfasi", lambda ctx: object())
    no = {"v": "111"}
    monkeypatch.setattr(tarayici.luca, "_musteri_id", lambda pg: no["v"])
    assert ana._luca_kimlik_denetle() is True                   # ana hesabın numarası öğrenilir
    assert yan._luca_kimlik_denetle() is False                  # ikinci oturum aynı numarayla açık: yanlış hesap
    no["v"] = "222"
    assert yan._luca_kimlik_denetle() is True
    assert ana._luca_kimlik_denetle() is False                  # ana oturum ikinci hesapla açılmış


def test_luca2_tarayici_kapaninca_bagli_degil(isci):
    ana, q = isci
    yan = ana._yan_al()
    yan.luca, yan.ctx = True, None
    bosalt(q)
    ana._durum_bildir()
    assert q.get()[1]["luca2"] is False


def _uyg(tum):
    obj = SimpleNamespace(tum=tum, luca_firmalar=[("7", "SEDA YARAT")], luca_firmalar2=[("9", "SEDA YARAT"), ("5", "DEHA OZALI")])
    return obj


def test_istek_dogrulama():
    tum = [{"id": 1, "ad": "Seda", "unvan": "SEDA YARATICI", "vkn": "", "luca": "9", "luca_hesap": "ikinci", "klasor": "Seda"},
           {"id": 2, "ad": "Kaizen", "unvan": "KAIZEN", "vkn": "", "luca": "3", "luca_hesap": "ana", "klasor": "Kaizen"}]
    obj = _uyg(tum)
    d = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "ekran", "firma": 1, "ay": 11, "yil": 2026}, "k1")
    assert d[0]["hesap"] == "ikinci" and d[0]["sirket_id"] == "9" and "2. hesap" in d[1]
    d = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "js", "firma": 2, "ay": 11, "yil": 2026, "hesap": "ikinci"}, "k2")
    assert d[0]["hesap"] == "ana"                   # firma işinde hesap firmadan gelir, istekteki yok sayılır
    r = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "js", "firma": 1, "ay": 11, "yil": 2026}, "k0")
    assert not isinstance(r, str) and r[0]["hesap"] == "ikinci"     # ikinci hesapta js/betik açık (18.12.2026)
    r = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "betik", "firma": 1, "ay": 11, "yil": 2026, "robot": "sgk"}, "k5")
    assert isinstance(r, str)                                   # robot reddedilir
    ayar_eski = ui.ayar.ayarlari_oku
    ui.ayar.ayarlari_oku = lambda: {"luca_yazma": True}
    try:
        r = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "js", "firma": 1, "ay": 11, "yil": 2026, "yazma": True}, "k3")
        assert not isinstance(r, str) and r[0]["yazma"] is True and r[0]["hesap"] == "ikinci"
        r = ui.Uygulama._luca_istek_dogrula(obj, {"islem": "js", "firma": 2, "ay": 11, "yil": 2026, "yazma": True}, "k4")
        assert not isinstance(r, str) and r[0]["yazma"] is True
    finally:
        ui.ayar.ayarlari_oku = ayar_eski
