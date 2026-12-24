"""Luca güvenlik kodu görüntüsü (23.12.2026): pencerede okunacak boyda gösterilir. Ağ yok; yerel sahte sayfa, gizli Chrome.
Çalıştırma: python -X utf8 -m pytest -q test_luca_captcha.py"""
import base64
import struct
import sys
import tkinter as tk
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import luca  # noqa: E402
import onhazirlik  # noqa: E402


def png(en, boy):
    def parca(ad, veri):
        return struct.pack(">I", len(veri)) + ad + veri + struct.pack(">I", zlib.crc32(ad + veri))
    return (b"\x89PNG\r\n\x1a\n" + parca(b"IHDR", struct.pack(">IIBBBBB", en, boy, 8, 2, 0, 0, 0))
            + parca(b"IDAT", zlib.compress((b"\0" + b"\x30\x60\x90" * en) * boy)) + parca(b"IEND", b""))


def boyut(veri):
    assert veri[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", veri[16:24])


GIRDI = {"id": "captcha-input", "name": "captcha", "type": "text", "dolu": False}
KUTU = "<input id='captcha-input' name='captcha' type='text' style='margin:300px 0 0 400px'>"
ADRES = "https://luca.invalid"


@pytest.fixture(scope="module")
def tarayici_():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


@pytest.fixture
def ac(tarayici_):
    """ac(gövde, resim) -> (sayfa, resim isteklerinin listesi). Bütün istekler yerelde yanıtlanır."""
    acik = []

    def yap(govde, resim=png(330, 120), resim_adresi=ADRES):
        ctx = tarayici_.new_context(viewport={"width": 1280, "height": 900})
        acik.append(ctx)
        istekler = []

        def yanit(r):
            if "captchaImage" in r.request.url:
                istekler.append(r.request.url)
                return r.fulfill(body=resim, content_type="image/png") if resim else r.abort()
            if r.request.url == ADRES + "/":
                return r.fulfill(body=f"<!doctype html><body>{govde}</body>", content_type="text/html; charset=utf-8")
            return r.abort()
        ctx.route("**/*", yanit)
        pg = ctx.new_page()
        pg.goto(ADRES + "/", wait_until="domcontentloaded")
        return pg, istekler
    yield yap
    for c in acik:
        c.close()


def test_dogal_boyut_ve_tek_istek(ac):
    """Sayfada küçültülmüş olsa da resim doğal boyutunda gelir; adres yeniden istenmez (yeni istek yeni kod üretir)."""
    pg, istekler = ac("<img src='captchaImage.erp?x=1' style='width:110px;height:40px'>" + KUTU)
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI)) == (330, 120)
    assert len(istekler) == 1


def test_gec_yuklenen_resim(ac):
    pg, _ = ac(KUTU + "<script>setTimeout(() => { const i = new Image(); i.src = 'captchaImage.erp'; document.body.append(i); }, 900)</script>")
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI)) == (330, 120)


def test_canvas_okunamazsa_ekran_goruntusu(ac):
    """Başka kökenden resim canvas'ı kilitler: öğenin kendi ekran görüntüsü alınır."""
    pg, istekler = ac("<img src='https://baska.invalid/captchaImage.erp' style='width:330px;height:120px'>" + KUTU)
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI)) == (330, 120)
    assert len(istekler) == 1


def test_bozuk_resimde_eski_yol(ac):
    pg, _ = ac("<img src='captchaImage.erp' style='width:330px;height:120px'>" + KUTU, resim=None)
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI)) == (720, 340)


def test_gizli_resim_alinmaz(ac):
    pg, _ = ac("<img src='captchaImage.erp' style='display:none'>" + KUTU)
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI)) == (720, 340)


def test_authenticator_ekrani_degismedi(ac, monkeypatch):
    monkeypatch.setattr(luca, "_captcha_resmi", lambda pg: pytest.fail("Authenticator ekranında resim aranmaz"))
    pg, _ = ac(KUTU)
    assert boyut(luca._dogrulama_goruntusu(pg, GIRDI, iki_asamali=True)) == (720, 340)


@pytest.mark.parametrize("en, boy, iki_asamali, beklenen", [
    (330, 120, False, (660, 240)),                  # Luca'nın güvenlik kodu: iki kat
    (720, 340, False, (720, 340)),                  # yedek görüntü (kod kutusunun çevresi): küçültülmez
    (1440, 680, False, (720, 340)),
    (720, 340, True, (360, 170)),                   # Authenticator ekranı: önceki gibi
])
def test_penceredeki_boyut(en, boy, iki_asamali, beklenen):
    try:
        kok = tk.Tk()
    except tk.TclError:
        pytest.skip("ekran yok")
    kok.withdraw()
    try:
        r = onhazirlik.dogrulama_resmi(tk.PhotoImage(master=kok, data=base64.b64encode(png(en, boy))), iki_asamali)
        assert (r.width(), r.height()) == beklenen
    finally:
        kok.destroy()
