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


def kur(yazma):
    ctx = SahteCtx()
    b = SimpleNamespace(ctx=ctx, yazma=yazma, engellenen=[], yazma_istekleri=0)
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


def test_yazma_kipinde_gecer_ve_sayilir():
    ctx, b, _ = kur(True)
    assert gonder(ctx, "http://localhost:15822/sgk/gonder", "POST", b"x") == "gecti"
    assert gonder(ctx, "http://localhost:15822/test.json") == "gecti"
    assert b.yazma_istekleri == 1 and not b.engellenen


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
