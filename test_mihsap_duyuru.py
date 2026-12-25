"""Mihsap duyuru penceresi (25.12.2026): tıklamaları örten tanıtım penceresi kapatılır; başka pencereye dokunulmaz. Yerel sayfa, ağ yok."""
import pytest
from playwright.sync_api import sync_playwright

import mihsap
import mihsap_masaustu

SAYFA = """<aside><div class="ant-menu">menü</div></aside>
<div role="tab" onclick="window.sekme=(window.sekme||0)+1; fetch('https://app.mihsap.com/api/mali-musavir/all-faturas',{method:'POST',body:'{}'})">İptal Edilenler</div>
<script>
function ac(sinif, dugmeler) {
  const d = document.createElement('div'); d.className = 'ant-modal-wrap';
  d.style = 'position:fixed;inset:0;background:#0008';
  d.innerHTML = `<div class="ant-modal ${sinif}" role="dialog"><h2>Pencere başlığı</h2><p>Pencere metni</p>${dugmeler}</div>`;
  d.querySelectorAll('button').forEach(b => b.onclick = () => { window.basilan = b.className; setTimeout(() => d.style.display = 'none', 300); });
  document.body.append(d);
}
const DUYURU = ['bt-live-popup', '<button class="bt-live-popup__close">×</button><button class="bt-live-popup__cta">Şifreleri Girmeye Başla</button>'];
const MFA = ['', '<button class="mfa">Onayla</button>'];
</script>"""


@pytest.fixture(scope="module")
def tarayici():
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            pytest.skip("Chrome yok")
        yield b
        b.close()


@pytest.fixture
def pg(tarayici):
    ctx = tarayici.new_context()
    ctx.route("**/*", lambda r: r.fulfill(json={"success": True, "sonucValue": {"content": []}}) if "/api/" in r.request.url
              else r.fulfill(body=SAYFA, content_type="text/html; charset=utf-8"))
    pg = ctx.new_page()
    pg.goto(mihsap.ADRES)
    yield pg
    ctx.close()


def _sekme_tikla(pg, sure=4000):
    pg.set_default_timeout(sure)
    return mihsap._yanit(pg, lambda r: mihsap._yol(r) == "/api/mali-musavir/all-faturas", lambda: pg.locator('[role="tab"]').click(), sure=sure)


@pytest.mark.parametrize("gecikme", [0, 400])
def test_duyuru_kapatilip_sekme_acilir(pg, gecikme):
    with mihsap.DuyuruBekcisi(pg):
        pg.evaluate(f"setTimeout(() => ac(...DUYURU), {gecikme})")
        pg.wait_for_timeout(gecikme + 50)
        assert _sekme_tikla(pg)["success"] and pg.evaluate("[window.sekme, window.basilan]") == [1, "bt-live-popup__close"]


def test_tekrar_acilan_duyuru_ve_blok_sonrasi(pg):
    for _ in range(2):                              # her sorguda yeniden: bekçi kaldırılıp yeniden kurulabilir
        with mihsap.DuyuruBekcisi(pg):
            pg.evaluate("ac(...DUYURU)")
            _sekme_tikla(pg)
    pg.evaluate("window.basilan = null; ac(...DUYURU)")
    with pytest.raises(mihsap.MihsapHatasi, match="açık pencere var: Pencere başlığı$"):
        _sekme_tikla(pg, 1500)
    assert pg.evaluate("window.basilan") is None


def test_baska_pencereye_dokunulmaz(pg):
    pg.evaluate("ac(...MFA)")
    with mihsap.DuyuruBekcisi(pg), pytest.raises(mihsap.MihsapHatasi, match="açık pencere"):
        _sekme_tikla(pg, 1500)
    assert not mihsap.duyuru_kapat(pg)
    assert "Pencere metni" in mihsap_masaustu._elle_pencere(pg)
    assert pg.evaluate("[window.sekme, window.basilan]") == [None, None]


def test_bekci_acikken_elle_kapatma_cakismaz(pg):
    with mihsap.DuyuruBekcisi(pg):
        pg.evaluate("ac(...DUYURU)")
        assert mihsap.duyuru_kapat(pg)
        _sekme_tikla(pg)


def test_masaustu_duyuru_engel_degil(pg):
    pg.evaluate("ac(...DUYURU)")
    assert mihsap_masaustu._elle_pencere(pg) == "" and pg.evaluate("window.basilan") == "bt-live-popup__close"
