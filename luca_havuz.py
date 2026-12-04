"""Luca işçi havuzu: Claude'un Luca işleri (komut.py luca ...) ana işçiyi BEKLEMEDEN, firma başına paralel çalışır (05.12.2026).

Ana işçi (tarayici.Isci) E-Mükellef/Luca sorgularını tek iş parçacığında sırayla yapar; toplu sorgu sürerken gelen Luca işi
eskiden bitişi beklerdi. Havuzdaki her işçi:
  - ayrı iş parçacığı + ayrı sync_playwright + ayrı kalıcı Chrome profili (chrome-profil-luca-<no>, ekran dışı pencere),
  - kendi Luca oturumu (luca_kasasi'ndaki giriş bilgisi + totp_kasasi'ndaki Authenticator anahtarıyla kendisi girer;
    kullanıcı 05.12.2026: Luca aynı kullanıcıyla eş zamanlı birden çok oturuma izin verir).
Ayrı oturum olduğu için havuzdaki firma seçimi ana işçinin Luca indirmelerine (ve birbirine) karışmaz.

Kurallar:
  - Aynı Luca firmasına aynı anda tek iş (firma kilidi; ana işçinin o an çalıştığı firma da kilitli sayılır). Firma içi sıra korunur.
  - İşçi sayısı ayar 'luca_isci_sayisi' (0 = havuz kapalı, eski sıralı davranış; varsayılan 3, en çok 6). İşçi iş gelince açılır.
  - Boşta kalan işçi 15 dk sonra kapanır (açık kalan son işçi 60 dk). Boştayken 4 dk'da bir oturum yoklanır (canlı tutar).
  - Girişler sıralı (GIRIS_KILIDI); her giriş havuzda daha önce kullanılmamış bir Authenticator zaman adımıyla.
  - Giriş yapılamazsa (iş BAŞLAMADAN) iş ana oturuma devredilir; başlamış iş asla başka oturumda yeniden çalıştırılmaz.
  - Art arda 2 giriş hatası: havuz 15 dk kapanır (hesap kilitlenmesin).
Havuz yöneticisi (LucaHavuzu) arayüz iş parçacığında yaşar; işçiler Tkinter'a dokunmaz, yalnız kuyruğa olay yazar.
"""
import os
import queue
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import ayar
import luca
import luca_islem
import luca_kasasi
import tarayici
import totp_kasasi

KOK = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "KdvOnHazirlik"
VARSAYILAN, TAVAN = 3, 6
BOSTA_KAPAN = int(os.environ.get("KDV_LUCA_BOSTA_SN") or 15 * 60)    # ortam değişkeni yalnız test için
SON_KAPAN = int(os.environ.get("KDV_LUCA_SON_SN") or 60 * 60)
CANLI_TUT = 240
KUYRUK_SINIRI = 20
YUVA_CEZA, HAVUZ_CEZA = 10 * 60, 15 * 60

GIRIS_KILIDI = threading.Lock()
_TOTP_KILIDI = threading.Lock()
_TOTP_KULLANILAN = {}                               # hesap adı -> son kullanılan zaman adımı


def isci_sayisi():
    try:
        n = int(ayar.ayarlari_oku().get("luca_isci_sayisi", VARSAYILAN))
    except (TypeError, ValueError, OSError):
        n = VARSAYILAN
    return max(0, min(TAVAN, n))


def _totp_kod(ad, kayit, iptal):
    """Bu hesapta havuzun henüz kullanmadığı bir zaman adımının kodu; gerekirse sonraki adımı bekler (kod gönderim anında üretilir)."""
    while True:
        with _TOTP_KILIDI:
            simdi = time.time()
            adim = int(simdi // kayit["sure"])
            kalan = totp_kasasi.kalan(kayit, simdi)
            if _TOTP_KULLANILAN.get(ad) != adim and kalan >= 3:
                _TOTP_KULLANILAN[ad] = adim
                return totp_kasasi.kod(kayit, simdi)
        if iptal():
            raise tarayici.Iptal()
        time.sleep(min(kalan + 0.3, 31))


class GirisYapilamadi(Exception):
    pass


class LucaIsci(tarayici.Isci):
    """Havuzun bir yuvası. Görevler: ("is", istek=..., kid=...) ve "kapat". Olaylar yalnız log/ayrinti ve ("luca_havuz", {...})."""

    def __init__(self, no, olay_kuyrugu):
        self.no = no                                # Isci.__init__ iş parçacığını başlatmadan ÖNCE kurulmalı
        super().__init__(olay_kuyrugu, profil=KOK / f"chrome-profil-luca-{no}", ad=f"luca-isci-{no}")

    # ana işçinin olayları (calisiyor, gorev_bitti, durum, luca_firmalar…) arayüze gitmez: arayüzün durumunu bozmasınlar
    def _olay(self, tur, veri=None):
        if tur in ("log", "ayrinti"):
            self.olaylar.put((tur, f"[Luca-{self.no}] {veri}"))
        elif tur == "luca_havuz":
            self.olaylar.put((tur, {"isci": self.no, **veri}))

    def _bildir(self, tur, **veri):
        self._olay("luca_havuz", {"tur": tur, **veri})

    def _calis(self):
        try:
            with sync_playwright() as p:
                self.p = p
                try:
                    while True:
                        try:
                            sira, gorev, kw = self.gorevler.get(timeout=CANLI_TUT)
                        except queue.Empty:
                            self._canli_tut()
                            continue
                        if gorev == "kapat":
                            break
                        if gorev == "is":
                            if sira <= self.iptal_sira:     # kuyruktayken iptal edildi (ör. kapanış): hiç başlamaz
                                self._bildir("sonuc", kid=kw.get("kid"), baslamadi=True, hata="iptal edildi")
                                continue
                            self.iptal_istendi.clear()
                            self._g_is(**kw)
                finally:
                    self._tarayici_kapat()
        except Exception as e:
            self._log(f"HATA: işçi durdu: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")
        finally:
            self._bildir("kapandi")

    def _canli_tut(self):
        if self.ctx is None:
            return
        try:
            oturum = self._luca_kontrol()           # salt okunur dönem sorgusu: oturumu da canlı tutar
            self._ekran_disi_denetle()
        except Exception:
            oturum = False
        self._bildir("oturum", oturum=oturum)

    def _oturum_sagla(self):
        if not self._acik_mi():
            self._tarayici_kapat()
            self._tarayici_baslat(False, ekran_disi=True)
        if self._luca_kontrol():
            return
        if luca.portal_sayfasi(self.ctx) is not None and self._luca_paketi_dene():
            return
        m, k, pr = luca_kasasi.oku()
        if not pr:
            raise GirisYapilamadi("kayıtlı Luca giriş bilgisi yok (programın Luca giriş penceresinde bilgileri kaydedin)")
        gizli = (m, k, pr)
        with GIRIS_KILIDI:
            self._log("Luca oturumu açılıyor…")
            durum, mesaj = luca.giris_yap(self.ctx, m, k, pr)
            deneme = 0
            while durum == "dogrulama":
                if not (isinstance(mesaj, dict) and mesaj.get("iki_asamali")):
                    raise GirisYapilamadi("Luca resimli güvenlik kodu istiyor; paralel oturum açılamadı")
                ad = totp_kasasi.hesap_adi("luca", m, k)
                kayit = totp_kasasi.oku(ad)
                if kayit is None:
                    raise GirisYapilamadi("bu Luca hesabının Authenticator anahtarı programda kayıtlı değil")
                if deneme >= 2:
                    raise GirisYapilamadi("Authenticator kodu kabul edilmedi")
                deneme += 1
                durum, mesaj = luca.giris_kod(self.ctx, m, k, pr, _totp_kod(ad, kayit, self._iptal_mi))
            if durum != "tamam":
                raise GirisYapilamadi(f"Luca girişi {durum}: " + luca._ayikla(str(mesaj)[:200], gizli))
            self._on_kaydet()
            luca.uygulama_ac(self.ctx, gunluk=self._log)
        self._ekran_disi_denetle()
        if not self._luca_kontrol():
            raise GirisYapilamadi("Luca açıldı ama oturum doğrulanamadı")
        self._log("Luca oturumu açıldı.")

    def _fazla_pencereleri_kapat(self):
        """Firma değişirken önceki firmanın açılır pencereleri kapanır (yanlış pencerede iş yapılmasın)."""
        ana = luca.luca_sayfasi(self.ctx)
        if ana is None or ana.frame(name="frm4") is None:
            return
        for pg in list(self.ctx.pages):
            try:
                if pg is not ana and not pg.is_closed() and luca.HOST_DESENI.fullmatch(urlparse(pg.url).hostname or ""):
                    pg.close()
            except Exception:
                pass

    def _g_is(self, istek, kid, ilk_firma=False):
        self._bildir("durum", durum="giris", kid=kid)
        try:
            self._oturum_sagla()
        except tarayici.Iptal:
            self._bildir("sonuc", kid=kid, baslamadi=True, hata="iptal edildi")
            return
        except Exception as e:
            m = str(e).splitlines()[0][:300] if str(e) else ""
            if not isinstance(e, GirisYapilamadi):
                m = f"{type(e).__name__}: " + luca._ayikla(m, tuple(x for x in luca_kasasi.oku() if x))
            self._log(f"Luca oturumu açılamadı: {m}")
            self._bildir("sonuc", kid=kid, baslamadi=True, giris_hatasi=True, hata=m)
            return
        if ilk_firma:
            self._fazla_pencereleri_kapat()
        if self._iptal_mi():
            self._bildir("sonuc", kid=kid, baslamadi=True, hata="iptal edildi")
            return
        self._bildir("durum", durum="calisiyor", kid=kid)
        try:
            ozet = luca_islem.calistir(self.ctx, istek, self._log, self._iptal_mi)
            if ozet.get("durum") == "hata" and not self._luca_kontrol():
                ozet["hata"] = "Luca oturumu düşmüş olabilir: " + str(ozet.get("hata"))
        except (luca.Iptal, tarayici.Iptal):
            ozet = {"durum": "hata", "hata": "iptal edildi", "belirsiz": bool(istek.get("yazma"))}
        except Exception as e:
            ozet = {"durum": "hata", "hata": f"{type(e).__name__}: {str(e).splitlines()[0][:400] if str(e) else ''}",
                    "belirsiz": bool(istek.get("yazma"))}
        finally:
            try:
                self._ekran_disi_denetle()
            except Exception:
                pass
        self._bildir("sonuc", kid=kid, ozet=ozet)


class LucaHavuzu:
    """Arayüz iş parçacığında çalışır. geri(kid, durum, **ek): komut kaydını günceller; ana_kuyruga(kid, istek, neden): eski yola devreder;
    mesgul_sirketler(): ana işçinin o an çalıştığı Luca şirket no'ları."""

    def __init__(self, olay_kuyrugu, geri, ana_kuyruga, mesgul_sirketler=lambda: set(), gunluk=lambda m: None, isci_sinifi=LucaIsci):
        self.olaylar, self.geri, self.ana_kuyruga = olay_kuyrugu, geri, ana_kuyruga
        self.mesgul_sirketler, self.gunluk, self.isci_sinifi = mesgul_sirketler, gunluk, isci_sinifi
        self.isciler = {}                           # no -> {isci, durum, kid, sirket, donem, son, oturum}
        self.bekleyen = []                          # [(kid, istek)] FIFO
        self.calisan = {}                           # kid -> (no, istek)
        self.yuva_ceza = {}                         # no -> bu zamana kadar kullanılmaz
        self.ardisik_hata = 0
        self.kapali_kadar, self.kapali_neden = 0.0, ""

    # ---- durum
    def etkin(self):
        """-> (etkin mi, neden). Etkin değilse istekler eski yoldan (ana oturum) çalışır."""
        if isci_sayisi() == 0:
            return False, "paralel Luca oturumu kapalı (Ayarlar)"
        if time.time() < self.kapali_kadar:
            return False, self.kapali_neden
        m, k, pr = luca_kasasi.oku()
        if not pr:
            return False, "kayıtlı Luca giriş bilgisi yok"
        if totp_kasasi.oku(totp_kasasi.hesap_adi("luca", m, k)) is None:
            return False, "Luca Authenticator anahtarı kayıtlı değil"
        return True, ""

    def ozet(self):
        e, neden = self.etkin()
        return {"etkin": e, "neden": neden, "sinir": isci_sayisi(),
                "isciler": [{"no": no, "durum": r["durum"], "is": r["kid"], "sirket": r["sirket"], "oturum": r["oturum"],
                             "son": time.strftime("%H:%M:%S", time.localtime(r["son"]))} for no, r in sorted(self.isciler.items())],
                "bekleyen": [kid for kid, _ in self.bekleyen]}

    def mesgul_mu(self):
        return bool(self.bekleyen or self.calisan)

    def yazma_suruyor(self):
        return any(i.get("yazma") for _, i in self.calisan.values())

    # ---- iş kabulü ve dağıtım
    def ekle(self, kid, istek):
        """-> None (kabul) ya da red nedeni."""
        if len(self.bekleyen) >= KUYRUK_SINIRI:
            return "Luca kuyruğu dolu"
        self.bekleyen.append((kid, istek))
        self.geri(kid, "bekliyor", neden="sırada")
        self.dagit()
        return None

    def _isci_sec(self, sirket, bekleyen_sirketler):
        simdi = time.time()
        bos = [(no, r) for no, r in self.isciler.items() if r["durum"] == "bosta"]
        for no, r in bos:
            if r["sirket"] == sirket:
                return no
        serbest = [(r["son"], no) for no, r in bos if r["oturum"] and r["sirket"] not in bekleyen_sirketler]
        if serbest:
            return min(serbest)[1]
        if len(self.isciler) < isci_sayisi():
            for no in range(1, TAVAN + 3):
                if no not in self.isciler and self.yuva_ceza.get(no, 0) <= simdi:
                    try:
                        isci = self.isci_sinifi(no, self.olaylar)
                    except Exception as e:
                        self.gunluk(f"UYARI: Luca işçisi {no} başlatılamadı: {type(e).__name__}")
                        self.yuva_ceza[no] = simdi + YUVA_CEZA
                        continue
                    self.isciler[no] = {"isci": isci, "durum": "bosta", "kid": None, "sirket": None, "donem": None,
                                        "son": simdi, "oturum": False}
                    return no
        diger = [(r["son"], no) for no, r in bos if r["sirket"] not in bekleyen_sirketler] or [(r["son"], no) for no, r in bos]
        return min(diger)[1] if diger else None

    def dagit(self):
        e, neden = self.etkin()
        if not e:                                   # havuz kullanılamıyor: bekleyenler eski yola
            while self.bekleyen:
                kid, istek = self.bekleyen.pop(0)
                self.ana_kuyruga(kid, istek, neden)
            return
        kilitli = {i.get("sirket_id") for _, i in self.calisan.values()} | {str(s) for s in self.mesgul_sirketler() if s}
        onunde = set()
        for kid, istek in list(self.bekleyen):
            s = istek.get("sirket_id")
            if s in kilitli or s in onunde:
                onunde.add(s)
                continue
            no = self._isci_sec(s, {i.get("sirket_id") for k, i in self.bekleyen if k != kid})
            if no is None:
                break
            r = self.isciler[no]
            donem = (istek.get("ay"), istek.get("yil"))
            devam = r["sirket"] == s and r["donem"] == donem
            self.bekleyen.remove((kid, istek))
            self.calisan[kid] = (no, istek)
            kilitli.add(s)
            r.update({"durum": "calisiyor", "kid": kid, "son": time.time()})
            r["isci"].gonder("is", istek=istek, kid=kid, ilk_firma=r["sirket"] is not None and not devam)   # firma ya da dönem değişti
            self.geri(kid, "calisiyor", isci=no, devam=devam)

    # ---- işçi olayları
    def olay(self, v):
        no, tur = v.get("isci"), v.get("tur")
        r = self.isciler.get(no)
        if tur == "kapandi":
            r = self.isciler.pop(no, None)
            for kid, (n, istek) in list(self.calisan.items()):          # iş sürerken kapandı (çöktü)
                if n == no:
                    del self.calisan[kid]
                    self.geri(kid, "hata", neden="Luca işçisi beklenmedik biçimde kapandı",
                              luca={"durum": "hata", "hata": "işçi kapandı", "belirsiz": bool(istek.get("yazma"))})
            self.dagit()
            return
        if r is None:
            return
        if tur == "oturum":
            r["oturum"] = bool(v.get("oturum"))
        elif tur == "durum":
            if r["durum"] != "kapaniyor":
                r["durum"] = v.get("durum") or r["durum"]
            if v.get("durum") == "giris" and not r["oturum"]:      # oturumu açık işçi için "açılıyor" yazılmaz
                kid = v.get("kid")
                if kid in self.calisan:
                    self.geri(kid, "calisiyor", isci=no, neden="Luca oturumu açılıyor")
        elif tur == "sonuc":
            kid = v.get("kid")
            n, istek = self.calisan.pop(kid, (None, {}))
            r.update({"durum": "bosta" if r["durum"] != "kapaniyor" else "kapaniyor", "kid": None, "son": time.time()})
            if v.get("baslamadi"):
                r["oturum"] = False
                if v.get("giris_hatasi"):
                    self.ardisik_hata += 1
                    self.yuva_ceza[no] = time.time() + YUVA_CEZA
                    self._kapat_yuva(no)
                    if self.ardisik_hata >= 2:
                        self.kapali_kadar = time.time() + HAVUZ_CEZA
                        self.kapali_neden = f"Luca paralel oturumu açılamadı ({v.get('hata')}); 15 dk eski yoldan çalışılır"
                        self.gunluk("UYARI: " + self.kapali_neden)
                    self.ana_kuyruga(kid, istek, f"paralel oturum: {v.get('hata')}")
                else:                                   # iş başlamadan iptal edildi
                    self.geri(kid, "hata", neden=v.get("hata") or "başlamadan durdu", luca={"durum": "hata", "hata": v.get("hata")})
            else:
                self.ardisik_hata = 0
                r.update({"oturum": True, "sirket": istek.get("sirket_id"), "donem": (istek.get("ay"), istek.get("yil"))})
                ozet = v.get("ozet") or {}
                ozet["isci"] = no
                self.geri(kid, "bitti" if ozet.get("durum") == "bitti" else "hata", neden=ozet.get("hata"), luca=ozet)
            self.dagit()

    def _kapat_yuva(self, no):
        r = self.isciler.get(no)
        if r and r["durum"] != "kapaniyor":
            r["durum"] = "kapaniyor"
            r["isci"].gonder("kapat")

    def tik(self):
        """Saniyede bir: boşta kalan işçileri kapatır, ayar düşürüldüyse fazlasını kapatır, bekleyenleri dağıtır."""
        simdi = time.time()
        sinir = isci_sayisi()
        acik = [no for no, r in self.isciler.items() if r["durum"] != "kapaniyor"]
        for no in sorted(acik, key=lambda n: self.isciler[n]["son"]):
            r = self.isciler[no]
            if r["durum"] != "bosta":
                continue
            kalan = len([n for n in self.isciler if self.isciler[n]["durum"] != "kapaniyor"])
            sure = simdi - r["son"]
            if kalan > sinir or (sure > BOSTA_KAPAN and (kalan > 1 or sure > SON_KAPAN)):
                self._kapat_yuva(no)
        if self.bekleyen:
            self.dagit()

    def iptal(self, kid=None):
        for k, (no, _) in self.calisan.items():
            if kid in (None, k) and no in self.isciler:
                self.isciler[no]["isci"].iptal()

    def kapat_hepsi(self):
        for no in list(self.isciler):
            try:
                self.isciler[no]["isci"].iptal()
            except Exception:
                pass
            self._kapat_yuva(no)

    def is_parcaciklari(self):
        return [r["isci"].thread for r in self.isciler.values() if getattr(r["isci"], "thread", None)]
