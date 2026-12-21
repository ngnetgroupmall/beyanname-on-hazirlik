"""Paralel koşu (22.12.2026): Luca sorguları şeritte (LucaSerit), E-Mükellef sorguları ana işçide aynı anda. Chrome'suz: şeridin gerçek iş
parçacığı ve gerçek koşu döngüsü çalışır; yalnız Playwright, Luca/E-Mükellef istekleri ve dosya yazımı sahtedir."""
import contextlib
import copy
import queue
import threading
import time
from pathlib import Path

import pytest

import tarayici
from tarayici import emukellef, luca, luca_sorgu

F = {"ad": "Deneme Ltd", "klasor": "Deneme", "emukellef_id": 5, "luca_sirket_id": "77", "vkn": "1234567890"}
EMK = {"kdv2": "kdv2_odeme", "s109": "sorumlu_109", "okc": "okc"}


def sonuc(ad, durum="veri", mesaj="tamam"):
    return emukellef._sonuc(ad, "kapsam", durum, mesaj, ["a"], [[1]] if durum == "veri" else [])


class Ortam:
    """Sahte sorgular: her çağrı (anahtar, iş parçacığı, başlangıç, bitiş) olarak kaydedilir."""

    def __init__(self, mp, tmp_path):
        self.cagri, self.sure, self.davranis, self.yazilan = [], {}, {}, []
        self.ayar = {}
        self.kilit = threading.Lock()
        mp.setattr(tarayici.ayar, "ayarlari_oku", lambda: dict(self.ayar))
        mp.setattr(tarayici, "luca_oto_mumkun", lambda: True)
        mp.setattr(tarayici, "LUCA_OTO", {"dur": None, "hata": 0})
        mp.setattr(tarayici, "_GIB_KILITLERI", {})
        mp.setattr(tarayici, "sync_playwright", lambda: contextlib.nullcontext(object()))
        for anahtar, fn in EMK.items():
            mp.setattr(emukellef, fn, lambda *a, _k=anahtar, **k: self.calis(_k, dict(tarayici.SORGULAR)[_k], self.ana._iptal_mi))
        # Luca katmanı: gerçek Isci._luca_sorgu çalışır, pencere ve rapor sahtedir
        mp.setattr(luca, "luca_sayfasi", lambda ctx: _Sayfa() if ctx is not None else None)
        mp.setattr(luca, "engel_bak", lambda pg: "")
        mp.setattr(luca, "oturum_yenile", lambda pg, pencere=False: True)
        mp.setattr(tarayici.Isci, "_luca_kontrol", lambda s: s.ctx is not None)
        mp.setattr(tarayici.Isci, "_luca_ae_on_getir", lambda s, pg, sid, a, ay, yil, ad: None)
        mp.setattr(tarayici.Isci, "_ae_getir_isaretle", staticmethod(lambda s, g, *a: s))
        mp.setattr(luca_sorgu, "calistir", self.luca_calistir)
        self.kaydedilen = []
        mp.setattr(tarayici.cikti, "luca_kaydet", lambda *a: (self.kaydedilen.append(a[4]), (Path(a[4] + ".xlsx"), "yeni"))[1])
        # koşu sonu: dosya yazımı yerine ne yazılacağı kaydedilir
        mp.setattr(tarayici.cikti, "emukellef_kaydet",
                   lambda ad, kl, yil, ay, s, *a: (self.yazilan.append(copy.deepcopy(s)), [tmp_path / "sonuc.json"])[1])
        mp.setattr(tarayici.cikti, "firma_klasoru", lambda kl: tmp_path)
        mp.setattr(tarayici.birikim, "onceki_sonuclar", lambda *a: [])
        mp.setattr(tarayici.birikim, "birlestir", lambda s, *a: s)
        mp.setattr(tarayici.birikim, "dokum_kayitlari", lambda *a: ([], set()))
        mp.setattr(tarayici.Isci, "_ozet_yaz", lambda s, *a: (tmp_path / "ozet.md", "yeni"))
        mp.setattr(tarayici.takip, "tetikle", lambda *a: None)
        mp.setattr(tarayici.LucaSerit, "_oturum_sagla", lambda s: self.giris(s))
        mp.setattr(tarayici.LucaSerit, "_tarayici_kapat", lambda s: setattr(s, "ctx", None))
        self.asil_bekle = time.sleep
        mp.setattr(tarayici.time, "sleep", lambda sn: self.asil_bekle(0.001 if sn == 1 else sn))      # tekrar turu beklemesi
        self.giris_hatasi, self.giris_sn = None, 0
        self.q = queue.Queue()
        self.ana = tarayici.Isci(self.q, baslat=False)
        self.ana.ctx = "ana-ctx"

    def giris(self, serit):
        self.asil_bekle(self.giris_sn)
        if self.giris_hatasi:
            raise self.giris_hatasi
        serit.ctx = "serit-ctx"

    def calis(self, anahtar, ad, iptal, ctx=None):
        bas = time.monotonic()
        d = self.davranis.get(anahtar)
        if d:
            r = d(sum(1 for c in self.cagri if c[0] == anahtar) + 1, ctx)
            if r is not None:
                with self.kilit:
                    self.cagri.append((anahtar, threading.current_thread().name, bas, time.monotonic(), ctx))
                if isinstance(r, Exception):
                    raise r
                return r
        while time.monotonic() - bas < self.sure.get(anahtar, 0.01):
            if iptal():
                break
            self.asil_bekle(0.005)
        with self.kilit:
            self.cagri.append((anahtar, threading.current_thread().name, bas, time.monotonic(), ctx))
        return sonuc(ad)

    def luca_calistir(self, anahtar, ctx, pg, sid, ay, yil, gunluk, iptal, onbellek=None, yaz=True):
        assert sid == "77"
        if iptal():
            raise luca.Iptal("İptal edildi.")
        s = self.calis(anahtar, luca_sorgu.AD[anahtar], iptal, ctx)
        if iptal():
            raise luca.Iptal("İptal edildi.")
        if anahtar == "luca_kebir":
            onbellek["kebir"] = "KEBIR"
        if anahtar.startswith("luca_mizan"):
            s["mesaj"] = f"kebir={onbellek.get('kebir')}"
        return s, {"tur": anahtar, "bayt": b"", "bas": None, "bit": None}

    def kosu(self, *anahtarlar, firma=F, engel=None):
        secim = {"firma": dict(firma), "ay": 11, "yil": 2026, "earsiv_gib": True, **{k: True for k in anahtarlar}}
        secilen = [(k, ad) for k, ad in tarayici.SORGULAR if k in anahtarlar]
        d = {"secim": secim, "secilen": secilen, "sonuclar": [None] * len(secilen), "deneme": [0] * len(secilen),
             "dokum_kayitlari": {}, "dosyalar": [], "engel": engel or {}}
        self.d = d
        bas = time.monotonic()
        self.ana._calistir_kaydet(d, list(range(len(secilen))))
        self.gecen = time.monotonic() - bas
        self.olay = [self.q.get() for _ in range(self.q.qsize())]
        return {k: s for (k, _), s in zip(secilen, d["sonuclar"])}

    def gunluk(self):
        return "\n".join(v for t, v in self.olay if t == "log")

    def yer(self, anahtar):
        return [("serit" if c[1] == "luca-serit" else "ana") for c in self.cagri if c[0] == anahtar]


class _Sayfa:
    def frame(self, name=None):
        return object()


@pytest.fixture
def o(monkeypatch, tmp_path):
    ort = Ortam(monkeypatch, tmp_path)
    yield ort
    if ort.ana.serit is not None:
        ort.ana.serit.gonder("kapat")
        ort.ana.serit.thread.join(5)
        assert not ort.ana.serit.thread.is_alive()


def sadelestir(s):
    return {k: {a: v for a, v in x.items() if a != "sorgu_zamani"} for k, x in s.items()}


HEPSI = ("kdv2", "s109", "okc", "luca_kebir", "luca_mizan_ay", "luca_hesap_plani")


def test_es_zamanli(o):
    o.sure = {k: 0.3 for k in HEPSI}
    s = o.kosu(*HEPSI)
    assert all(x["durum"] == "veri" for x in s.values())
    assert o.gecen < 1.5, o.gecen                              # sırayla 1.8 sn; en uzun şerit 0.9 sn
    assert o.yer("luca_kebir") == ["serit"] and o.yer("kdv2") == ["ana"]
    emk = [c for c in o.cagri if not c[0].startswith("luca")]
    lc = [c for c in o.cagri if c[0].startswith("luca")]
    assert min(c[2] for c in lc) < max(c[3] for c in emk) and min(c[2] for c in emk) < max(c[3] for c in lc)
    assert {c[4] for c in lc} == {"serit-ctx"}                 # ana işçinin Luca sayfasına şeritten dokunulmadı


def test_serit_ici_sira_ve_kebir_onbellegi(o):
    o.sure = {"kdv2": 0.1, "s109": 0.1, "luca_kebir": 0.1}
    s = o.kosu(*HEPSI)
    for grup in (("kdv2", "s109", "okc"), ("luca_kebir", "luca_mizan_ay", "luca_hesap_plani")):
        c = [x for x in o.cagri if x[0] in grup]
        assert [x[0] for x in c] == list(grup)
        assert all(a[3] <= b[2] for a, b in zip(c, c[1:]))     # şerit içinde üst üste binme yok
    assert s["luca_mizan_ay"]["mesaj"].startswith("kebir=KEBIR") and o.d["luca_onbellek"]["kebir"] == "KEBIR"
    assert [p.name for p in o.d["dosyalar"]] == ["sonuc.json", "luca_kebir.xlsx", "luca_mizan_ay.xlsx", "luca_hesap_plani.xlsx"]
    durum = {}
    for t, v in o.olay:
        if t == "sorgu_durum":
            durum.setdefault(v["anahtar"], []).append(v["durum"])
    assert all(v == ["bekliyor", "calisiyor", "veri", "veri"] for v in durum.values()) and set(durum) == set(HEPSI)


def test_giris_yapilamazsa_sirali(o):
    beklenen = sadelestir(o.kosu(*HEPSI))
    o.ana.serit.gonder("kapat")
    o.ana.serit.thread.join(5)
    o.ana.serit, o.cagri = None, []
    o.giris_hatasi = tarayici.GirisYapilamadi("Luca resimli güvenlik kodu istiyor")
    o.sure = {"kdv2": 0.1}
    s = o.kosu(*HEPSI)
    assert sadelestir(s) == beklenen and [c[0] for c in o.cagri] == list(HEPSI)
    assert {c[1] for c in o.cagri} == {threading.current_thread().name}
    assert o.gunluk().count("resimli güvenlik kodu") == 1      # tek satır not; kullanıcıya soru olayı yok
    assert {t for t, _ in o.olay} <= {"log", "sorgu_durum", "klasor", "bitti", "ayrinti"}
    o.giris_hatasi, o.cagri = None, []                          # ceza süresince yeniden giriş denenmez
    o.kosu(*HEPSI)
    assert set(o.yer("luca_kebir")) == {"ana"}


def test_giris_uzarsa_ana_isci_beklemez(o):
    o.giris_sn = 1.0
    s = o.kosu("kdv2", "luca_kebir", "luca_mizan_ay")
    assert o.gecen < 0.9 and o.yer("luca_kebir") == ["ana"] and all(x["durum"] == "veri" for x in s.values())
    assert len(o.cagri) == 3                                   # geç hazır olan şerit aynı sorguyu yeniden çalıştırmaz
    o.asil_bekle(1.1)
    assert len(o.cagri) == 3
    o.sure = {"kdv2": 0.2}
    o.giris_sn = 0
    o.kosu("kdv2", "luca_kebir")
    assert o.yer("luca_kebir") == ["ana", "serit"]


@pytest.mark.parametrize("hazirla", ["ikinci", "havuz_kapali", "havuz_dolu", "oto_dur", "kayit_yok", "kurulamadi"])
def test_serit_uygun_degilse_sirali(o, monkeypatch, hazirla):
    firma = dict(F)
    if hazirla == "ikinci":                                    # ikinci hesap: yan oturum ana iş parçacığında (eski davranış)
        firma["luca_hesap"] = "ikinci"
        o.ana.p = object()
        o.ana._yan_al().ctx = "ikinci-ctx"
    elif hazirla == "havuz_kapali":
        o.ayar["luca_isci_sayisi"] = 0
    elif hazirla == "havuz_dolu":
        monkeypatch.setattr(tarayici, "havuz_isci_sayisi", lambda: 3)
    elif hazirla == "oto_dur":
        tarayici.LUCA_OTO["dur"] = "x"
    elif hazirla == "kayit_yok":
        monkeypatch.setattr(tarayici, "luca_oto_mumkun", lambda: False)
    else:
        monkeypatch.setattr(tarayici.Isci, "_serit_kur", lambda s: 1 / 0)
    s = o.kosu("kdv2", "luca_kebir", "luca_mizan_ay", firma=firma)
    assert [c[0] for c in o.cagri] == ["kdv2", "luca_kebir", "luca_mizan_ay"] and o.ana.serit is None
    assert all(x["durum"] == "veri" for x in s.values()) and o.gunluk().count("paralel çalıştırılmıyor") == 1


def test_ayar_kapali(o):
    o.ayar["paralel_kosu"] = False
    o.kosu(*HEPSI)
    assert [c[0] for c in o.cagri] == list(HEPSI) and o.ana.serit is None
    assert "paralel" not in o.gunluk() and "şerid" not in o.gunluk()


def test_iptal_iki_seridi_durdurur(o):
    o.sure = {k: 5 for k in HEPSI}
    threading.Timer(0.4, o.ana.iptal).start()
    s = o.kosu(*HEPSI)
    assert o.gecen < 2
    assert len(o.cagri) == 2 and {c[0] for c in o.cagri} == {"kdv2", "luca_kebir"}
    for k in ("s109", "okc", "luca_kebir", "luca_mizan_ay", "luca_hesap_plani"):
        assert s[k]["durum"] == "calistirilmadi" and s[k]["mesaj"] == "İptal edildi", k
    assert dict(o.olay)["bitti"]["durdu"] == "İptal edildi"


def test_istisna_obur_seridi_dusurmez(o):
    o.davranis = {"luca_mizan_ay": lambda n, c: ValueError("beklenmedik"), "s109": lambda n, c: KeyError("bozuk")}
    s = o.kosu(*HEPSI)
    assert {k for k, x in s.items() if x["durum"] == "hata"} == {"luca_mizan_ay", "s109"}
    assert "beklenmedik" in s["luca_mizan_ay"]["mesaj"] and s["luca_mizan_ay"]["mesaj"].endswith("(3 denemede de hata)")
    assert s["luca_hesap_plani"]["durum"] == s["okc"]["durum"] == "veri"
    assert len(o.yer("luca_mizan_ay")) == len(o.yer("s109")) == 3


def test_tekrar_turu_ve_kalici_hata(o):
    ad = luca_sorgu.AD["luca_kebir"]
    o.sure = {"kdv2": 0.1}
    o.davranis = {"luca_kebir": lambda n, c: luca.LucaHatasi("geçici") if n == 1 else None,
                  "okc": lambda n, c: {**sonuc("okc", "hata", "yetki yok"), "kalici": True}}
    s = o.kosu(*HEPSI)
    assert ad and s["luca_kebir"]["durum"] == "veri" and s["luca_kebir"]["mesaj"].startswith("tamam")
    assert "(2. denemede alındı)" in s["luca_kebir"]["mesaj"]
    assert len(o.yer("okc")) == 1 and "kalıcı hata" in o.gunluk()


def test_serit_oturumu_duserse_ana_oturumda_surer(o):
    o.sure = {"kdv2": 0.2}

    def dus(n, ctx):
        return tarayici.LucaOturumYok("pencere kapandı") if ctx == "serit-ctx" else None
    o.davranis = {"luca_mizan_ay": dus}
    s = o.kosu(*HEPSI)
    assert all(x["durum"] == "veri" for x in s.values())
    assert o.yer("luca_kebir") == ["serit"] and o.yer("luca_mizan_ay") == ["serit", "ana"] and o.yer("luca_hesap_plani") == ["ana"]
    assert s["luca_mizan_ay"]["mesaj"].startswith("kebir=KEBIR") and "denemede" not in s["luca_mizan_ay"]["mesaj"]
    assert dict(o.olay)["bitti"]["durdu"] is None and o.ana.luca is None


def test_emukellef_dusunce_luca_surer(o):
    o.sure = {"luca_kebir": 0.2, "kdv2": 0.1}
    o.davranis = {"s109": lambda n, c: emukellef.OturumYok("düştü")}
    s = o.kosu(*HEPSI)
    assert s["kdv2"]["durum"] == "veri" and s["s109"]["durum"] == s["okc"]["durum"] == "calistirilmadi"
    assert all(s[k]["durum"] == "veri" for k in HEPSI if k.startswith("luca"))


def test_tek_hizmette_serit_acilmaz(o):
    o.kosu("luca_kebir", "luca_mizan_ay")
    o.kosu("kdv2", "okc")
    o.kosu("kdv2", "luca_kebir", engel={"emukellef": "giriş yok"})
    assert o.ana.serit is None and {c[1] for c in o.cagri} == {threading.current_thread().name}


def test_gib_isi_ayni_firmada_sirali(o, monkeypatch):
    """Aynı firmada GİB'den Getir iki oturumdan aynı anda yapılmaz; ikinci oturum ortak önbelleği kullanır."""
    serit = o.ana._serit_kur()
    try:
        assert serit._getir_onbellek is o.ana._getir_onbellek and serit.iptal_istendi is o.ana.iptal_istendi
        ust, icerde, getir = [0], [0], []

        def ae_getir(pg, fr, tur, *a, **k):
            icerde[0] += 1
            ust[0] = max(ust[0], icerde[0])
            o.asil_bekle(0.2)
            getir.append(tur)
            icerde[0] -= 1
            return {"tamam": True, "kaydedilen": 1, "kayitli": 0, "not": ""}
        monkeypatch.setattr(luca, "donem_bilgisi", lambda *a: {})
        monkeypatch.setattr(luca, "ae_belge_ekrani", lambda *a: None)
        monkeypatch.setattr(luca, "ae_getir", ae_getir)

        def al(isci, tur, cikan):
            with isci._gib_sirasi("77"):
                cikan.append(isci._luca_getir(None, "77", "9", tur, 10, 2026, "x"))
        c1, c2 = [], []
        t = [threading.Thread(target=al, args=a) for a in ((o.ana, "gib_efatura_alis", c1), (serit, "gib_efatura_alis", c2),
                                                           (serit, "gib_ebelge_alis", []))]
        [x.start() for x in t]
        [x.join(10) for x in t]
        assert ust[0] == 1 and sorted(getir) == ["gib_ebelge_alis"] * 2 + ["gib_efatura_alis"] * 2       # tür başına iki tarih aralığı
        assert bool(c1[0].get("onbellek")) != bool(c2[0].get("onbellek"))
        with o.ana._gib_sirasi("77"):                          # başka firma beklemez; beklerken iptal çalışır
            hata, baska = [], []

            def al_birak(isci):
                with isci._gib_sirasi("88"):
                    return True

            def bekle():
                try:
                    with serit._gib_sirasi("77"):
                        pass
                except luca.Iptal as e:
                    hata.append(e)
            x = threading.Thread(target=bekle)
            x.start()
            y = threading.Thread(target=lambda: baska.append(al_birak(serit)))
            y.start()
            y.join(2)
            assert baska == [True]
            o.ana.iptal_istendi.set()
            x.join(5)
            assert len(hata) == 1
    finally:
        serit.gonder("kapat")
        serit.thread.join(5)


def test_serit_hesap_dogrulamasi(monkeypatch, tmp_path):
    """Şerit yalnız ana oturumla aynı Luca müşteri numarasında kullanılır; numara bilinmiyorsa da kullanılmaz."""
    monkeypatch.setattr(tarayici, "sync_playwright", lambda: contextlib.nullcontext(object()))
    monkeypatch.setattr(tarayici, "LUCA_KIMLIK", tmp_path / "k.json")
    monkeypatch.setattr(luca, "luca_sayfasi", lambda ctx: object())
    monkeypatch.setattr(luca, "_musteri_id", lambda pg: "111")
    serit = tarayici.LucaSerit(tarayici.Isci(queue.Queue(), baslat=False))
    serit._acik_mi, serit._luca_oto_oturum = lambda: True, lambda: None
    try:
        for icerik in (None, "{}", '{"ana": "222"}'):
            if icerik:
                (tmp_path / "k.json").write_text(icerik, encoding="utf-8")
            with pytest.raises(tarayici.GirisYapilamadi):
                serit._oturum_sagla()
        (tmp_path / "k.json").write_text('{"ana": "111"}', encoding="utf-8")
        serit._oturum_sagla()
    finally:
        serit.gonder("kapat")
        serit.thread.join(5)


def test_ae_getir_sure_siniri_ve_gib_sirasi(monkeypatch):
    """AE ön getirmesi yön başına 20 dk ile sınırlıdır; getirmeyi fatura sorgusu da kullanacaksa faturanın sınırı geçerlidir. Fatura ön
    indirmesi firmanın GİB sırası alınarak yapılır."""
    monkeypatch.setattr(tarayici, "_GIB_KILITLERI", {})
    monkeypatch.setattr(luca, "firma_sec", lambda *a: "9")
    ana, cagri = tarayici.Isci(queue.Queue(), baslat=False), []
    r = {"not": "", "sorun": False, "tam": True, "eksik": False, "yeni": 0}
    monkeypatch.setattr(ana, "_luca_getir", lambda pg, sid, d, ekran, ay, yil, ad, **k: cagri.append(k) or r)
    assert ana._luca_ae_on_getir(None, "77", "luca_ae_alis", 11, 2026, "x")["tam"]
    assert [k["toplam_sn"] for k in cagri] == [1200, 1200] and all(1190 < k["bitis"] - time.monotonic() <= 1201 for k in cagri)
    cagri.clear()
    ana._getir_ortak = {("alis", "efatura")}
    ana._luca_ae_on_getir(None, "77", "luca_ae_alis", 11, 2026, "x")
    assert cagri[0] == {} and cagri[1]["toplam_sn"] == 1200

    def yedek(*a, **k):
        t = []
        x = threading.Thread(target=lambda: t.append(tarayici._GIB_KILITLERI["77"].acquire(blocking=False)))
        x.start()
        x.join()
        cagri.append(t)
        return {"satirlar": [], "kolonlar": [], "mesaj": ""}
    monkeypatch.setattr(ana, "_luca_fatura_yedegi", yedek)
    on = ana._luca_fatura_on_indir("efatura_gelen", F, 11, 2026, {}, [])
    assert cagri[-1] == [False] and on["not"] == ""             # indirme sürerken sıra başkasına verilmez
    assert tarayici._GIB_KILITLERI["77"].acquire(blocking=False)
