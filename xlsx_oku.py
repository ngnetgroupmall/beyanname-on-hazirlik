# -*- coding: utf-8 -*-
"""Excel (xlsx) dosyasını TEK geçişte okur: ilk sayfanın satırları + tüm sayfaların hücre özeti.

Neden (21.12.2026 ölçümü): büyük firmalarda Luca kebiri bir koşuda 4–6 kez baştan okunuyordu (yapı kontrolü, satırlar, "aynı içerik"
özeti, yazılan dosyanın doğrulaması, eski kopyalarla karşılaştırma). Okuma başına büyük kebirde (15 MB, 200 bin satır) ~30 sn,
orta boy kebirde ~6 sn. Aynı baytlar için özet burada saklanır; satır okuma ile özet tek geçişte çıkar.

Özetin biçimi cikti._xlsx_hucre_ozeti ile birebir aynıdır (sayfa sırası + adı + hücre değerleri); o işlev buraya bakar.
"""
import collections
import hashlib
import io
import threading
import warnings

_KILIT = threading.Lock()
_OZETLER = collections.OrderedDict()        # sha256(dosya baytları) -> hücre özeti (yalnız kısa metin saklanır; satırlar saklanmaz)
_EN_COK = 64


def _anahtar(bayt):
    return hashlib.sha256(bayt).hexdigest()


def _sakla(anahtar, ozet):
    with _KILIT:
        _OZETLER[anahtar] = ozet
        _OZETLER.move_to_end(anahtar)
        while len(_OZETLER) > _EN_COK:
            _OZETLER.popitem(last=False)


def oku(bayt, satir_iste=True):
    """-> (ilk çalışma sayfasının satırları [liste listesi] ya da None, tüm sayfaların hücre özeti). Okunamayan dosya hata verir."""
    from openpyxl import load_workbook
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(io.BytesIO(bayt), read_only=True)
    try:
        ilk = wb.worksheets[0] if satir_iste and wb.worksheets else None
        satirlar = [] if ilk is not None else None
        h = hashlib.sha256()
        for i, ad in enumerate(wb.sheetnames):
            ws = wb[ad]
            h.update(f"\x00sayfa {i}\x00{ad!r}\x00".encode("utf-8"))     # sayfanın sırası ve adı
            if not hasattr(ws, "iter_rows"):     # grafik sayfası: hücre yok, yalnız adı ve sırası özete girer
                continue
            if hasattr(ws, "reset_dimensions"):
                ws.reset_dimensions()            # Luca dosyalarında boyut bilgisi yanlış (A1)
            topla = ws is ilk
            for r in ws.iter_rows(values_only=True):
                h.update(repr(r).encode("utf-8"))
                if topla:
                    satirlar.append(list(r))
        ozet = h.hexdigest()
    finally:
        wb.close()
    _sakla(_anahtar(bayt), ozet)
    return satirlar, ozet


def satirlar(bayt):
    """İlk çalışma sayfasının satırları (özet de hesaplanıp saklanır: aynı dosyanın sonraki 'aynı mı' karşılaştırması okumaz)."""
    return oku(bayt)[0]


def ozet(bayt):
    """Tüm sayfaların hücre özeti; aynı baytlar daha önce okunduysa dosya yeniden açılmaz."""
    a = _anahtar(bayt)
    with _KILIT:
        o = _OZETLER.get(a)
    return o if o is not None else oku(bayt, satir_iste=False)[1]
