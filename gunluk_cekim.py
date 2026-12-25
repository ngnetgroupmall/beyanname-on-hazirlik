"""Günlük artımlı fatura çekme (kullanıcı isteği 25.12.2026): sık kullanılan firmaların faturaları her gün, son çekilen tarihten
bugüne kadar çekilir (E-Mükellef'te GİB sorgusu + aktarım + XML indirme, Luca'da 'GİB'den Getir'); iş aya yayılır, KDV zamanı
yalnız eksikler iner. KDV koşusunun tam ay sorgusu aynen sürer (geç tarihli belgenin güvencesi odur).

Bu modül saf mantıktır: tarih aralığı, saat denetimi ve durum dosyası (VERI/gunluk_cekim.json). Dosyayı YALNIZ işçi iş parçacığı
yazar (tarayici.Isci._g_gunluk_cek); arayüz yalnız okur. Biçim:
  {"firmalar": {"<e-mükellef adresi>|<mükellef no>": {"efatura_gelen": "2026-12-24", "earsiv": "2026-12-22", …,
                                                    "luca:<ekran türü>": "2026-12-24", "luca_atla": {"<ekran türü>": "2027-01-01"},
                                                    "son": "25.12.2026 08:31"}}}
Tarih = o kaynakta GİB'den KESİNTİSİZ sorgulanan son gün; E-Mükellef ve Luca ayrı ilerler (biri kapalıyken öbürü boşluk bırakmaz).
Sonraki çekim GERI_GUN gün geriden başlar (geç düşen belge)."""
import json
import os
import time
from datetime import date, datetime, timedelta

import ayar

DOSYA = ayar.VERI / "gunluk_cekim.json"
GERI_GUN = {"efatura": 15, "earsiv": 7}         # örtüşme: e-fatura tek istekle sorgulanır (geniş tutmak bedava), e-arşiv gün gün
GIB_GECIKME = {"efatura": 1, "earsiv": 3}       # GİB bugünü (e-fatura) / son 3 günü (e-arşiv) sorgulatmıyor
EN_COK_GUN = 92                                 # uzun aradan sonra en çok bu kadar gün geriye gidilir (eskisi KDV koşusunda taranır)
ATLA_GUN = 7                                    # Luca getirmesi hiçbir belge kaydedemeden kesilen ekran bu kadar gün atlanır
YENIDEN_DK = 60                                 # yarıda kalan (oturum düştü, program kapandı) otomatik koşu en erken bu kadar sonra yinelenir
ANAHTARLAR = ("efatura_gelen", "efatura_giden", "earsiv", "earsiv_giden")
VARSAYILAN_SAAT = "08:30"


def _tarih(metin):
    try:
        return date.fromisoformat(str(metin))
    except (TypeError, ValueError):
        return None


def _ay_basi(g, kaydir=0):
    """g'nin ayının 1'i; kaydir: ay farkı (-1 önceki ay, +1 sonraki ay)."""
    n = g.year * 12 + g.month - 1 + kaydir
    return date(n // 12, n % 12 + 1, 1)


def aralik(son, bugun, tur, ust=None):
    """son: o kaynakta sorgulanan son gün (date ya da None); tur: 'efatura' | 'earsiv'.
    -> (bas, bit, atlanan) ya da None (çekilecek gün yok). İlk çalıştırmada önceki ayın 1'inden başlanır. atlanan: uzun aradan
    sonra EN_COK_GUN sınırı yüzünden günlük çekimde sorgulanmayan (ilk, son) gün aralığı ya da None.
    ust: bitişin ek üst sınırı (e-arşivde GİB'in o anki son günü: gece 00:00–03:00 arası yerel tarihe göre bir gün geridedir)."""
    bit = bugun - timedelta(days=GIB_GECIKME[tur])
    if ust is not None:
        bit = min(bit, ust)
    if son is None:
        bas, atlanan = _ay_basi(bugun, -1), None
    else:
        bas, atlanan = min(son, bit) - timedelta(days=GERI_GUN[tur] - 1), None
        alt = bit - timedelta(days=EN_COK_GUN - 1)
        if bas < alt:
            if son + timedelta(days=1) < alt:
                atlanan = (son + timedelta(days=1), alt - timedelta(days=1))
            bas = alt
    return (bas, bit, atlanan) if bas <= bit else None


def parcalar(bas, bit):
    """Aralığı takvim aylarına böler -> [(yil, ay, parça başı, parça sonu)]."""
    cikis = []
    while bas <= bit:
        son = _ay_basi(bas, 1) - timedelta(days=1)
        cikis.append((bas.year, bas.month, bas, min(son, bit)))
        bas = son + timedelta(days=1)
    return cikis


def emk_cagrilari(bas, bit, tur, onceki_ay=True):
    """E-Mükellef sorgu çağrıları -> [(yil, ay, b, e)]: (yil, ay) fatura ayının sorgusu b–e GİB günleriyle çalışır.
    e-fatura: GİB sorgusu fatura tarihine göredir; aralık ay ay bölünür.
    e-arşiv: GİB günü, faturanın ayından SONRAKİ aya sarkabilir (emukellef.e_arsiv ay + sonraki ayı sorgular); bu yüzden her gün hem
    kendi ayının hem önceki ayın sorgusunda yer alır (önceki ay faturası yeni ayın gününde görünürse doğru aya aktarılıp indirilir).
    onceki_ay=False (ilk çalıştırma): başlangıç ayından önceki ayın sorgusu eklenmez (o ay kapsam dışı)."""
    if tur != "earsiv":
        return parcalar(bas, bit)
    cikis, m = [], _ay_basi(bas, -1 if onceki_ay else 0)
    while m <= bit:
        b, e = max(bas, m), min(bit, _ay_basi(m, 2) - timedelta(days=1))
        if b <= e:
            cikis.append((m.year, m.month, b, e))
        m = _ay_basi(m, 1)
    return cikis


def son_tam_gun(bas, bit, cagrilar):
    """cagrilar: [(b, e, gib_bitis | None)] -> bas'tan itibaren TÜM çağrılarında kesintisiz sorgulanmış son gün ya da None.
    Bir çağrı hiç sorgulayamadıysa (None) onun aralığının başından, yarıda kaldıysa kaldığı günden öteye geçilmez."""
    son = bit
    for b, e, g in cagrilar:
        if g is None:
            son = min(son, b - timedelta(days=1))
        elif g < e:
            son = min(son, g)
    return son if son >= bas else None


def saat_coz(metin):
    """'SS:DD' -> (saat, dakika); geçersizse varsayılan."""
    try:
        s, d = str(metin).strip().split(":")
        s, d = int(s), int(d)
        if 0 <= s <= 23 and 0 <= d <= 59:
            return s, d
    except (TypeError, ValueError, AttributeError):
        pass
    return tuple(int(x) for x in VARSAYILAN_SAAT.split(":"))


def zamani_geldi(ayarlar, simdi=None):
    """Otomatik çekim şimdi başlamalı mı: ayar açık, bugünkü koşu tamamlanmamış, seçilen saat geçmiş ve son deneme (yarıda
    kaldıysa) en az YENIDEN_DK dakika önce. gunluk_cekim_son: tamamlanan son koşunun günü; gunluk_cekim_deneme: son başlatma anı."""
    simdi = simdi or datetime.now()
    if not ayarlar.get("gunluk_cekim"):
        return False
    if str(ayarlar.get("gunluk_cekim_son") or "") == simdi.date().isoformat():
        return False
    if (simdi.hour, simdi.minute) < saat_coz(ayarlar.get("gunluk_cekim_saat")):
        return False
    try:
        deneme = datetime.fromisoformat(str(ayarlar.get("gunluk_cekim_deneme") or ""))
    except ValueError:
        return True
    return not (timedelta(0) <= simdi - deneme < timedelta(minutes=YENIDEN_DK))


# ---------------------------------------------------------------- durum dosyası
def oku(dosya=None):
    try:
        d = json.loads((dosya or DOSYA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"firmalar": {}}
    if not isinstance(d, dict) or not isinstance(d.get("firmalar"), dict):
        return {"firmalar": {}}
    return d


def _oku_kati(dosya=None):
    """Yazmadan önceki okuma: dosya YOKSA boş; geçici okuma hatasında (dosya o an tutuluyor) birkaç kez dener, yine olmazsa OSError
    yükseltir (boş sayıp üzerine yazmak bütün firmaların durumunu silerdi). Bozuk içerik '.bozuk' adıyla saklanıp boş başlanır."""
    dosya = dosya or DOSYA
    for deneme in range(5):
        try:
            metin = dosya.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return {"firmalar": {}}
        except OSError:
            if deneme == 4:
                raise
            time.sleep(0.2)
    try:
        d = json.loads(metin)
        if isinstance(d, dict) and isinstance(d.get("firmalar"), dict):
            return d
    except ValueError:
        pass
    try:
        os.replace(dosya, dosya.with_name(dosya.name + ".bozuk"))
    except OSError:
        pass
    return {"firmalar": {}}


def yaz(d, dosya=None):
    dosya = dosya or DOSYA
    dosya.parent.mkdir(parents=True, exist_ok=True)
    gecici = dosya.with_name(f"{dosya.name}.{os.getpid()}.tmp")
    gecici.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(gecici, dosya)                   # kendi durum dosyamız


def firma_anahtari(adres, mid):
    return f"{str(adres).replace('https://', '').strip('/')}|{mid}"


def firma_durumu(anahtar, dosya=None):
    k = oku(dosya)["firmalar"].get(anahtar)
    return k if isinstance(k, dict) else {}


def son_tarih(kayit, kaynak):
    return _tarih(kayit.get(kaynak))


def luca_kaynagi(ekran_tur):
    return "luca:" + ekran_tur


def luca_atlanir(kayit, ekran_tur, bugun):
    """Bu ekranda Luca 'GİB'den Getir' şimdilik atlanıyor mu -> atlamanın bittiği gün (date) ya da None."""
    atla = kayit.get("luca_atla")
    t = _tarih(atla.get(ekran_tur)) if isinstance(atla, dict) else None
    return t if (t is not None and bugun < t) else None


def ilerlet(anahtar, kaynak=None, bitis=None, luca_atla=None, luca_ac=None, bugun=None, dosya=None):
    """Firma kaydını günceller, dosyayı yazar, güncel kaydı döner. bitis (date): kaynağın yeni son günü (geriye gitmez).
    luca_atla: ekran türü ATLA_GUN gün atlanır; luca_ac: ekranın atlaması kalkar (getirme yeniden çalıştı)."""
    d = _oku_kati(dosya)
    k = d["firmalar"].get(anahtar)
    if not isinstance(k, dict):
        k = d["firmalar"][anahtar] = {}
    if kaynak and bitis:
        eski = _tarih(k.get(kaynak))
        if eski is None or bitis > eski:
            k[kaynak] = bitis.isoformat()
    atla = dict(k["luca_atla"]) if isinstance(k.get("luca_atla"), dict) else {}
    if luca_atla:
        atla[luca_atla] = ((bugun or date.today()) + timedelta(days=ATLA_GUN)).isoformat()
    if luca_ac:
        atla.pop(luca_ac, None)
    if atla:
        k["luca_atla"] = atla
    else:
        k.pop("luca_atla", None)
    k["son"] = datetime.now().strftime("%d.%m.%Y %H:%M")
    yaz(d, dosya)
    return k
