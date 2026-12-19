"""Canlı önizleme penceresi (19.12.2026): ekranın sağ altında, her zaman üstte, odak çalmayan küçük pencere.
Ana pencere simge durumuna küçültülse de görünür kalır (transient değildir). Kareleri onizleme.DEPO'dan yoklar; tarayıcıya
hiçbir şey göndermez (salt izleme). Başlıktaki kaynak adına tıklamak: Otomatik → Ana → Luca-1 … arasında geçiş;
resme çift tık: ana pencereyi öne getirir; ✕: önizlemeyi kapatır (ana penceredeki 'Canlı izleme' düğmesi / F9 yeniden açar)."""
import os
import time
import tkinter as tk

import onizleme

ZEMIN, BASLIK, YAZI_RENK, SOLUK = "#0f1d33", "#1c3557", "white", "#9fb3cc"
YAZI = "Segoe UI"
TIK_MS = 250


def calisma_alani(pencere):
    """Görev çubuğu hariç çalışma alanı (sol, üst, sağ, alt); Windows dışında tüm ekran."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):    # SPI_GETWORKAREA
                return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
    return 0, 0, pencere.winfo_screenwidth(), pencere.winfo_screenheight() - 48


class OnizlemePenceresi(tk.Toplevel):
    def __init__(self, kok, kapat=lambda: None, boyut="kucuk", boyut_degisti=lambda b: None):
        super().__init__(kok)
        self.kok = kok
        self._kapat_geri, self._boyut_geri = kapat, boyut_degisti
        self.boyut = boyut if boyut in onizleme.BOYUTLAR else "kucuk"
        self.secim = None                           # None: otomatik; yoksa kaynak adı
        self.onceki = None                          # son gösterilen (ad, sayfa_no)
        self.son_sayac = -1
        self.resim = tk.PhotoImage()
        self._surukle = None
        self._tik_no = None
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=ZEMIN, highlightthickness=1, highlightbackground="#3a5f90")
        self._kur()
        self._konumla()
        self.after(50, self._odaksiz_yap)
        self._tik()

    # ---- kurulum
    def _kur(self):
        ust = tk.Frame(self, bg=BASLIK)
        ust.pack(fill="x")
        self.l_kaynak = tk.Label(ust, text="● Canlı izleme", bg=BASLIK, fg=YAZI_RENK, font=(YAZI, 9, "bold"), cursor="hand2", anchor="w")
        self.l_kaynak.pack(side="left", padx=(8, 4), pady=3)
        self.l_kaynak.bind("<Button-1>", lambda e: self._kaynak_degistir())
        b_kapat = tk.Label(ust, text="✕", bg=BASLIK, fg=YAZI_RENK, font=(YAZI, 10, "bold"), cursor="hand2", padx=8)
        b_kapat.pack(side="right")
        b_kapat.bind("<Button-1>", lambda e: self._kapat_geri())
        self.b_boyut = tk.Label(ust, text="", bg=BASLIK, fg=YAZI_RENK, font=(YAZI, 10, "bold"), cursor="hand2", padx=6)
        self.b_boyut.pack(side="right")
        self.b_boyut.bind("<Button-1>", lambda e: self._boyut_degistir())
        for w in (ust,):
            w.bind("<ButtonPress-1>", self._surukle_bas)
            w.bind("<B1-Motion>", self._surukle_tasi)
        en, boy = onizleme.BOYUTLAR[self.boyut]
        self.alan = tk.Frame(self, bg=ZEMIN, width=en, height=boy)
        self.alan.pack()
        self.alan.pack_propagate(False)
        self.l_resim = tk.Label(self.alan, bg=ZEMIN, fg=SOLUK, font=(YAZI, 10), image="", text="İşlem bekleniyor…", compound="center")
        self.l_resim.pack(fill="both", expand=True)
        self.l_resim.bind("<Double-Button-1>", lambda e: self._ana_pencere())
        self.l_not = tk.Label(self, text="", bg=ZEMIN, fg=SOLUK, font=(YAZI, 8), anchor="w")
        self.l_not.pack(fill="x", padx=6, pady=(1, 3))
        self._boyut_yazisi()

    def _boyut_yazisi(self):
        self.b_boyut.configure(text="－" if self.boyut == "buyuk" else "＋")

    def _konumla(self):
        self.update_idletasks()
        x, y = onizleme.sag_alt(calisma_alani(self), self.winfo_reqwidth(), self.winfo_reqheight())
        self.geometry(f"+{x}+{y}")

    def _odaksiz_yap(self):
        """Tıklanınca odak çalmasın, görev çubuğunda/Alt+Tab'da görünmesin (WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)."""
        if os.name != "nt":
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            h = int(self.wm_frame(), 16) or self.winfo_id()
            ex = u.GetWindowLongW(h, -20)
            u.SetWindowLongW(h, -20, ex | 0x08000000 | 0x80)
        except Exception:
            pass

    # ---- kullanıcı eylemleri
    def _surukle_bas(self, e):
        self._surukle = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _surukle_tasi(self, e):
        if self._surukle:
            self.geometry(f"+{e.x_root - self._surukle[0]}+{e.y_root - self._surukle[1]}")

    def _kaynak_degistir(self):
        sira = [None] + onizleme.DEPO.kaynaklar()
        i = sira.index(self.secim) if self.secim in sira else 0
        self.secim = sira[(i + 1) % len(sira)]
        self.onceki, self.son_sayac = None, -1
        self._ciz(zorla=True)

    def _boyut_degistir(self):
        self.boyut = "buyuk" if self.boyut == "kucuk" else "kucuk"
        en, boy = onizleme.BOYUTLAR[self.boyut]
        self.alan.configure(width=en, height=boy)
        self._boyut_yazisi()
        self.son_sayac = -1
        self._konumla()
        self._boyut_geri(self.boyut)

    def _ana_pencere(self):
        try:
            self.kok.deiconify()
            self.kok.lift()
            self.kok.focus_force()
        except tk.TclError:
            pass

    # ---- yoklama
    def _tik(self):
        try:
            self._ciz()
        except tk.TclError:
            return
        except Exception:
            pass
        self._tik_no = self.after(TIK_MS, self._tik)

    def _ciz(self, zorla=False):
        k = onizleme.DEPO.son(self.secim, self.onceki)
        etiket = "Otomatik" if self.secim is None else self.secim
        if k is None:
            self.l_kaynak.configure(text=f"● {etiket} · işlem yok", fg=SOLUK)
            if self.son_sayac != 0:
                self.l_resim.configure(image="", text="İşlem bekleniyor…")
                self.l_not.configure(text="")
                self.son_sayac = 0
            return
        self.onceki = (k["ad"], k["sayfa_no"])
        yas = time.monotonic() - k["zaman"] if k["zaman"] else None
        canli = k["mesgul"] or (yas is not None and yas < 5)
        site = onizleme.site_adi(k["url"]) if k["url"] else ""
        bas = k["ad"] if self.secim is None else etiket
        self.l_kaynak.configure(text=f"{'●' if canli else '○'} {bas}" + (f" · {site}" if site else "")
                                + ("" if self.secim else "  (otomatik)"), fg="#7ee2a8" if canli else SOLUK)
        durum = k["not"] or ""
        if not canli and yas is not None:
            durum = f"Boşta — son görüntü {time.strftime('%H:%M:%S', time.localtime(time.time() - yas))}" + (f" · {durum}" if durum else "")
        self.l_not.configure(text=durum[:90])
        if k["sayac"] == self.son_sayac and not zorla:
            return
        self.son_sayac = k["sayac"]
        if k["sayfa_no"] is None:
            self.l_resim.configure(image="", text="Görüntü yok")
        elif k["b64"] is None:
            self.l_resim.configure(image="", text="Giriş ekranı (gizlendi)")
        else:
            try:
                self.resim.configure(data=k["b64"], format="png")
                self.l_resim.configure(image=self.resim, text="")
            except tk.TclError:
                pass

    def kapat(self):
        if self._tik_no:
            try:
                self.after_cancel(self._tik_no)
            except tk.TclError:
                pass
        try:
            self.destroy()
        except tk.TclError:
            pass
