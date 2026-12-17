"""SGK işe giriş / işten çıkış bildirgeleri (17.12.2026): liste çözme, kayıt ve toplu dağıtım. Sahte veriyle.
Çalıştırma: python -X utf8 -m pytest -q test_giris_cikis.py"""
import base64
import io
import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cikti  # noqa: E402
import emukellef  # noqa: E402
import tarayici  # noqa: E402

ADRES = "https://deneme.emukellef.org"
PDF = b"%PDF-1.4\n%sahte\n"


@pytest.fixture(autouse=True)
def adres():
    eski = emukellef.ADRES
    emukellef.adres_ayarla(ADRES)
    yield
    emukellef.adres_ayarla(eski)


def satir(kid, mid, tur, tarih, vkn="1234567890", ad="Deneme Kişi", tckn="11111111110", islem="01.11.2026", sube="Merkez"):
    dosya = base64.b64encode(b"https://depo.invalid/x.pdf").decode()
    bag = (f'<a href=\\"{ADRES}\\/emukellef\\/goruntule?vn={vkn}&filetype=ise_giris_cikis&file={dosya}&amazon=true&yonetim=1\\" '
           f'target=\\"_blank\\"><i class=\\"fa\\"><\\/i>{tur}<\\/a>').replace('\\"', '"').replace("\\/", "/")
    return [f"<input type=\"checkbox\" class=\"checkboxSec\" value='{kid}'>",
            f'<a data-href="{ADRES}/emukellef/yonetim/mukellef/modal/ekle_guncelle?duzenle={mid}"><span>Deneme A.Ş.</span></a>',
            sube, bag, tckn, ad, tarih, islem, "", "<span> İndirmedi </span>"]


def test_satir_cozme():
    k = emukellef._giris_cikis_satir(satir("12261", 871, "İşe Giriş", "03.11.2026"))
    assert k["id"] == "12261" and k["mid"] == 871 and k["tur"] == "İşe Giriş" and k["tarih"] == "03.11.2026"
    assert k["vkn"] == "1234567890" and k["sube"] == "Merkez" and k["indirme"] == "İndirmedi"
    assert k["adres"].startswith(ADRES + "/emukellef/goruntule?")
    assert emukellef._giris_cikis_satir(satir("1", 2, "İşten Çıkış", "30.11.2026"))["tur"] == "İşten Çıkış"


@pytest.mark.parametrize("bozuk", [
    lambda s: s[:5],                                                     # eksik hücre
    lambda s: s[:3] + ["<a>İşe Giriş</a>"] + s[4:],                       # bağlantı yok
    lambda s: s[:6] + ["3.11.2026"] + s[7:],                              # tarih biçimi
    lambda s: s[:3] + [s[3].replace("İşe Giriş", "Başka")] + s[4:],        # tür tanınmıyor
    lambda s: s[:3] + [s[3].replace(ADRES, "https://kotu.invalid")] + s[4:],   # başka alan adı
    lambda s: s[:3] + [s[3].replace("ise_giris_cikis", "vergi")] + s[4:],      # başka belge türü
])
def test_bozuk_satir(bozuk):
    with pytest.raises(ValueError):
        emukellef._giris_cikis_satir(bozuk(satir("1", 2, "İşe Giriş", "03.11.2026")))


class SahteYanit:
    def __init__(self, veri, status=200, govde=None):
        self.status, self.url, self.headers = status, "", {}
        self._b = govde if govde is not None else json.dumps(veri).encode()

    def json(self):
        return json.loads(self._b)

    def text(self):
        return self._b.decode()

    def body(self):
        return self._b


def test_liste_istegi(monkeypatch):
    gonderilen = []

    def post(ctx, sayfa, yol, form):
        gonderilen.append((sayfa, yol, form))
        midler = [int(v) for k, v in form if k == "user_id[]"]
        data = [satir(str(100 + m), m, "İşe Giriş", "02.11.2026") for m in midler]
        return SahteYanit({"draw": 1, "recordsTotal": 999, "recordsFiltered": len(data), "data": data})
    monkeypatch.setattr(emukellef, "_post", post)
    monkeypatch.setattr(emukellef, "GIRIS_CIKIS_PARCA", 2)
    k, h = emukellef.ise_giris_cikis_liste(None, [5, 3, 9], 11, 2026)
    assert len(gonderilen) == 2 and not h and [x["mid"] for x in k] == [3, 5, 9]
    sayfa, yol, form = gonderilen[0]
    assert sayfa == "ise_giris_cikis_listele" and yol == "ise_giris_cikis_listele/datatable"
    f = dict(form)
    assert f["ay"] == "11" and f["yil"] == "2026" and f["length"] == "-1" and f["islem_turu"] == "tumu"
    assert [v for a, v in form if a == "user_id[]"] == ["5", "3"]


def test_liste_istenmeyen_mukellef_ve_eksik(monkeypatch):
    monkeypatch.setattr(emukellef, "_post", lambda *a: SahteYanit({"recordsFiltered": 1, "data": [satir("1", 77, "İşe Giriş", "02.11.2026")]}))
    with pytest.raises(RuntimeError):
        emukellef.ise_giris_cikis_liste(None, [5], 11, 2026)
    monkeypatch.setattr(emukellef, "_post", lambda *a: SahteYanit({"recordsFiltered": 3, "data": [satir("1", 5, "İşe Giriş", "02.11.2026")]}))
    with pytest.raises(RuntimeError):                # liste eksik geldi
        emukellef.ise_giris_cikis_liste(None, [5], 11, 2026)
    bozuk = satir("2", 5, "İşe Giriş", "2.11.2026")
    monkeypatch.setattr(emukellef, "_post", lambda *a: SahteYanit({"recordsFiltered": 2, "data": [satir("1", 5, "İşe Giriş", "02.11.2026"), bozuk]}))
    k, h = emukellef.ise_giris_cikis_liste(None, [5], 11, 2026)
    assert len(k) == 1 and len(h) == 1


def test_pdf_denetimi(monkeypatch):
    k = emukellef._giris_cikis_satir(satir("1", 2, "İşe Giriş", "03.11.2026"))
    monkeypatch.setattr(emukellef, "_get", lambda ctx, sayfa, adres: SahteYanit(None, govde=PDF))
    assert emukellef.giris_cikis_pdf(None, k) == PDF
    monkeypatch.setattr(emukellef, "_get", lambda ctx, sayfa, adres: SahteYanit(None, govde=b"<html>giris</html>"))
    with pytest.raises(RuntimeError):
        emukellef.giris_cikis_pdf(None, k)
    with pytest.raises(RuntimeError):
        emukellef.giris_cikis_pdf(None, {**k, "adres": "https://kotu.invalid/emukellef/goruntule?x=1"})


def test_yasak_uclar_kodda_yok():
    kaynak = Path(emukellef.__file__).read_text(encoding="utf-8")
    for yasak in ("ise_giris_cikis_toplu", "ise_giris_cikis_mail", "ise_giris_cikis_sms", "ise_giris_cikis_whatsapp", "ise_giris_cikis_bildirim"):
        assert yasak + '"' not in kaynak and yasak + "/" not in kaynak


def test_ozet_ve_aylar():
    ks = [emukellef._giris_cikis_satir(satir(str(i), 2, t, d, sube=s)) for i, (t, d, s) in
          enumerate([("İşe Giriş", "03.11.2026", "A"), ("İşten Çıkış", "30.11.2026", "A"), ("İşe Giriş", "01.10.2026", "B")])]
    assert emukellef.giris_cikis_ozeti(ks) == [["2026-10", "B", 1, 0], ["2026-11", "A", 1, 1]]
    assert emukellef.giris_cikis_aylari(1, 2027) == [(12, 2026), (1, 2027)]
    assert emukellef.giris_cikis_aylari(11, 2026) == [(10, 2026), (11, 2026)]


@pytest.fixture
def kok(monkeypatch):
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "Deneme").mkdir()
        monkeypatch.setattr(cikti, "FIRMALAR", Path(d))
        yield Path(d)


def test_excel_formul_enjeksiyonu_yok():
    from openpyxl import load_workbook
    k = emukellef._giris_cikis_satir(satir("1", 2, "İşe Giriş", "03.11.2026", ad="=HYPERLINK(\"x\")"))
    wb = load_workbook(io.BytesIO(cikti.giris_cikis_excel("Deneme", "1234567890", 2026, 11, [k], {})))
    degerler = [c.value for r in wb.active.iter_rows() for c in r if c.value is not None]
    assert "=HYPERLINK(\"x\")" in degerler and "İNDİRİLEMEDİ" in degerler
    assert all(c.data_type != "f" for r in wb.active.iter_rows() for c in r)


def isci(monkeypatch, pdf=PDF):
    i = tarayici.Isci.__new__(tarayici.Isci)
    i.ctx, i._log, i._iptal_mi = None, lambda m: None, lambda: False
    istek = []

    def indir(ctx, k):
        istek.append(k["id"])
        if pdf is None:
            raise RuntimeError("PDF gelmedi")
        return pdf
    monkeypatch.setattr(emukellef, "giris_cikis_pdf", indir)
    return i, istek


def test_firma_kaydi_ve_tekrar(kok, monkeypatch):
    i, istek = isci(monkeypatch)
    f = {"ad": "Deneme", "klasor": "Deneme", "vkn": "1234567890"}
    ks = [emukellef._giris_cikis_satir(satir("1", 2, "İşe Giriş", "03.11.2026")),
          emukellef._giris_cikis_satir(satir("2", 2, "İşten Çıkış", "31.10.2026")),
          emukellef._giris_cikis_satir(satir("3", 2, "İşe Giriş", "04.11.2026", vkn="9999999999"))]   # başka VKN
    say = i._giris_cikis_kaydet(f, ks)
    assert (say["yeni"], say["ayni"], say["yabanci"], say["indirilemedi"]) == (2, 0, 1, 0) and istek == ["2", "1"]
    kas = kok / "Deneme" / "Beyannameler" / "MUHSGK" / "2026-11" / cikti.GIRIS_CIKIS_KLASORU
    eki = kok / "Deneme" / "Beyannameler" / "MUHSGK" / "2026-10" / cikti.GIRIS_CIKIS_KLASORU
    assert len(list(kas.glob("*.pdf"))) == 1 and len(list(eki.glob("*.pdf"))) == 1
    assert len(list(kas.glob("*.xlsx"))) == 1 and "(kayıt 1)" in next(kas.glob("*.pdf")).name
    istek.clear()
    say = i._giris_cikis_kaydet(f, ks)               # ikinci çalıştırma: indirme yok, Excel aynı
    assert istek == [] and say["ayni"] == 2 and all(d == "ayni" for _, d in say["excel"])
    assert len(list(kas.glob("*.xlsx"))) == 1


def test_indirilemeyen_pdf(kok, monkeypatch):
    i, _ = isci(monkeypatch, pdf=None)
    say = i._giris_cikis_kaydet({"ad": "Deneme", "klasor": "Deneme", "vkn": ""},
                                [emukellef._giris_cikis_satir(satir("1", 2, "İşe Giriş", "03.11.2026"))])
    assert say["indirilemedi"] == 1 and len(say["excel"]) == 1


def test_toplu_dagitim(kok, monkeypatch):
    i, _ = isci(monkeypatch)
    olaylar = []
    i._olay = lambda t, v=None: olaylar.append((t, v))
    i._acik_mi = lambda: True
    i._durum_bildir = lambda: None
    monkeypatch.setattr(emukellef, "oturum_var_mi", lambda ctx: True)
    ks = [emukellef._giris_cikis_satir(satir("1", 2, "İşe Giriş", "03.11.2026")),
          emukellef._giris_cikis_satir(satir("2", 3, "İşten Çıkış", "05.11.2026", vkn="5555555555"))]
    istenen = []
    monkeypatch.setattr(emukellef, "ise_giris_cikis_liste", lambda ctx, m, a, y, iptal=None: (istenen.append(list(m)) or ks, []))
    firmalar = [{"id": 2, "ad": "Deneme", "klasor": "Deneme", "vkn": "1234567890", "unvan": "Deneme A.Ş."},
                {"id": 3, "ad": "Klasörsüz", "klasor": None, "vkn": "5555555555", "unvan": "Klasörsüz Ltd"},
                {"id": 4, "ad": "Kayıtsız", "klasor": None, "vkn": "", "unvan": "Kayıtsız"}]
    i._g_giris_cikis_toplu(firmalar, 11, 2026)
    tur, b = olaylar[-1]
    assert tur == "giris_cikis_bitti" and b["durum"] == "veri" and istenen == [[2, 3, 4]]
    assert [x["ad"] for x in b["firmalar"]] == ["Deneme"] and b["klasorsuz"] == ["Klasörsüz (1)"]
    genel = kok.joinpath(*cikti.GIRIS_CIKIS_GENEL)
    assert len(list(genel.glob("2026-11 *.xlsx"))) == 1 and not (kok / "Klasörsüz").exists()


def test_sorgu_kaydi():
    assert "sgk_giris_cikis" in dict(tarayici.SORGULAR) and tarayici.hizmet("sgk_giris_cikis") == "emukellef"
    s = emukellef._sonuc(emukellef.GIRIS_CIKIS, "", "veri", "", emukellef.GIRIS_CIKIS_KOLON, [["2026-11", "A", 1, 0]], 3)
    assert tarayici.kisa_sonuc("sgk_giris_cikis", s) == "3 bildirge"
