"""luca_islem._ag_korumasi: LucaProxy (localhost) dalı ve luca.yerel_ag_izni (09.12.2026)."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import luca
import luca_islem


class SahteRoute:
    def __init__(self, url, method="GET", govde=b""):
        self.request = SimpleNamespace(url=url, method=method, post_data_buffer=govde, post_data=govde.decode(), resource_type="fetch")
        self.sonuc = None

    def abort(self):
        self.sonuc = "kesildi"

    def continue_(self):
        self.sonuc = "gecti"


class SahteCtx:
    def __init__(self, hata=None):
        self.izinler, self.hata, self.yonlendir = [], hata, None

    def route(self, desen, f):
        self.yonlendir = f

    def unroute(self, desen, f):
        self.yonlendir = None

    def grant_permissions(self, izin, origin=None):
        if self.hata:
            raise RuntimeError(self.hata)
        self.izinler.append((tuple(izin), origin))


def kur(yazma, robot=False):
    ctx = SahteCtx()
    b = SimpleNamespace(ctx=ctx, yazma=yazma, robot=robot, engellenen=[], yazma_istekleri=0)
    dosya = Path(tempfile.mkdtemp()) / "ag.jsonl"
    luca_islem._ag_korumasi(b, dosya)
    return ctx, b, dosya


def gonder(ctx, *a, **k):
    r = SahteRoute(*a, **k)
    ctx.yonlendir(r)
    return r.sonuc


def test_okuma_kipinde_yerel_post_kesilir_govde_yazilmaz():
    ctx, b, dosya = kur(False)
    assert gonder(ctx, "http://localhost:15822/sgk/gonder", "POST", b'{"sifre":"gizli123"}') == "kesildi"
    assert gonder(ctx, "http://127.0.0.1:15822/bilinmeyen.json") == "kesildi"
    assert gonder(ctx, "http://localhost:15822/test.json") == "gecti"
    assert gonder(ctx, "http://localhost:15822/x", "OPTIONS") == "gecti"
    assert len(b.engellenen) == 2 and b.yazma_istekleri == 0
    metin = dosya.read_text(encoding="utf-8")
    assert "gizli123" not in metin and json.loads(metin.splitlines()[0])["govde_uzunluk"] == 20


def test_yazma_kipinde_robot_bayragiyla_gecer_ve_sayilir():
    ctx, b, _ = kur(True, robot=True)
    assert gonder(ctx, "http://localhost:15822/Luca/jqRequest.do", "POST", b"x") == "gecti"
    assert gonder(ctx, "http://localhost:15822/test.json") == "gecti"
    assert b.yazma_istekleri == 1 and not b.engellenen


def test_yazma_kipinde_robot_bayragi_yoksa_kesilir():
    # 11.12.2026: Luca'nın GİB robotu (109 Sorgula) yazma kipli işte bile açılmamalı
    ctx, b, _ = kur(True)
    assert gonder(ctx, "http://localhost:15822/Luca/jqRequest.do", "POST", b"x") == "kesildi"
    assert gonder(ctx, "http://localhost:15822/test.json") == "gecti"
    assert b.yazma_istekleri == 0 and "robot bayrağı yok" in b.engellenen[0]


def test_robot_yalniz_lucaproxy_portuna():
    ctx, b, _ = kur(True, robot=True)
    assert gonder(ctx, "http://localhost:8080/baska", "POST", b"x") == "kesildi"
    assert gonder(ctx, "http://localhost:15822/Luca/jqRequest.do", "POST", b"x") == "gecti"


def test_okuma_kipinde_robot_bayragi_ise_yaramaz():
    ctx, b, _ = kur(False, robot=True)
    assert gonder(ctx, "http://localhost:15822/Luca/jqRequest.do", "POST", b"x") == "kesildi"


def test_robot_izni_kurallari():
    ri = luca_islem.robot_izni
    assert ri({"robot": "sgk", "yazma": True, "islem": "betik", "dosya": "D:/x/scripts/luca_betik/esgk_rapor_sorgu.py"})
    assert not ri({"robot": "sgk", "yazma": True, "islem": "betik", "dosya": "D:/x/scripts/luca_betik/kdv1_islem.py"})
    assert ri({"robot": "sgk", "yazma": True, "islem": "js"})
    assert not ri({"robot": "sgk", "yazma": False, "islem": "js"})
    assert not ri({"robot": "gib", "yazma": True, "islem": "js"})
    assert not ri({"yazma": True, "islem": "js"})


def test_diger_hostlar_eskisi_gibi():
    ctx, b, _ = kur(False)
    assert gonder(ctx, "https://www.google.com/a.js", "POST", b"x") == "gecti"
    assert gonder(ctx, "https://auygs.luca.com.tr/Luca/fisKaydet.do", "POST", b"x") == "kesildi"


def test_yerel_ag_izni_yalniz_luca_kokenine():
    ctx = SahteCtx()
    assert luca.yerel_ag_izni(ctx) == "verildi"
    assert luca.yerel_ag_izni(ctx, "auygs.luca.com.tr") == "zaten"
    assert luca.yerel_ag_izni(ctx, "auygs13.luca.com.tr") == "verildi"
    assert luca.yerel_ag_izni(ctx, "agiris.luca.com.tr") == "luca dışı"
    assert luca.yerel_ag_izni(ctx, "kotu.com") == "luca dışı"
    assert ctx.izinler == [(("local-network-access",), "https://auygs.luca.com.tr"), (("local-network-access",), "https://auygs13.luca.com.tr")]
    assert luca.yerel_ag_izni(SahteCtx("bilinmeyen izin")).startswith("HATA")


# ---- gib530: yalnız e-Arşiv faturası görüntüle/indir (kullanıcı kararı 21.12.2026)
def kur530(yazma=False):
    ctx = SahteCtx()
    b = SimpleNamespace(ctx=ctx, yazma=yazma, robot=False, gib530=True, engellenen=[], yazma_istekleri=0)
    luca_islem._ag_korumasi(b, Path(tempfile.mkdtemp()) / "ag.jsonl")
    return ctx, b


U530 = "http://localhost:15822/Luca/jqRequest.do?ettn=x&belgeNumarasi=GIB1&_u="
GOVDE = b"userid=kullanici&sifre=gizli"


def test_gib530_view_download_gecer_sayilmaz():
    ctx, b = kur530()
    assert gonder(ctx, U530 + "ea530:view", "POST", GOVDE) == "gecti"
    assert gonder(ctx, U530 + "ea530:download", "POST", GOVDE) == "gecti"
    assert b.yazma_istekleri == 0 and not b.engellenen


def test_gib530_diger_istekler_kesilir():
    ctx, b = kur530()
    assert gonder(ctx, U530 + "ea530:list530", "POST", GOVDE) == "kesildi"
    assert gonder(ctx, U530 + "ea530:view&_u=ea530:list530", "POST", GOVDE) == "kesildi"   # tekrarlı _u
    assert gonder(ctx, "http://localhost:15822/Luca/jqRequest.do?_u=", "POST", GOVDE) == "kesildi"
    assert gonder(ctx, U530 + "ea530:view", "POST", GOVDE + b"&_u=ea530:list530") == "kesildi"  # gövdede _u
    assert gonder(ctx, U530 + "ea530:view", "POST", b"") == "kesildi"
    assert gonder(ctx, U530 + "ea530:view", "GET") == "kesildi"
    assert gonder(ctx, "http://localhost:15822/sgk/gonder?_u=ea530:view", "POST", GOVDE) == "kesildi"
    assert gonder(ctx, "http://localhost:8080/Luca/jqRequest.do?_u=ea530:view", "POST", GOVDE) == "kesildi"
    assert gonder(ctx, "http://127.0.0.1:15822/Luca/jqRequest.do?_u=ea530:view", "POST", GOVDE) == "kesildi"
    assert len(b.engellenen) == 9


def test_gib530_bayragi_yoksa_kesilir():
    ctx, b, _ = kur(False)
    assert gonder(ctx, U530 + "ea530:view", "POST", GOVDE) == "kesildi"


def test_gib530_izni_yalniz_okuma_js_ekran():
    assert luca_islem.gib530_izni({"robot": "gib530", "islem": "js"})
    assert luca_islem.gib530_izni({"robot": "gib530", "islem": "ekran"})
    assert not luca_islem.gib530_izni({"robot": "gib530", "islem": "js", "yazma": True})
    assert not luca_islem.gib530_izni({"robot": "gib530", "islem": "betik"})
    assert not luca_islem.gib530_izni({"robot": "sgk", "islem": "js"})
    assert not luca_islem.robot_izni({"robot": "gib530", "islem": "js", "yazma": True})