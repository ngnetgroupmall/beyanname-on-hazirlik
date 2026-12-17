# Beyanname Ön Hazırlık — Linux sunucu (VPS) kurulumu

Kullanıcı kararları (18.12.2026): programın tamamı sunucuda da çalışır (Luca yazma dahil); indirilenler Google Drive'a
(`Firmalar` klasörü) kopyalanır; giriş bilgileri sunucuda şifreli kasada durur ve program gözetimsiz açılır;
ekrana Tailscale üzerinden noVNC ile girilir; bilgisayardaki program ile sunucudaki **nöbetleşe** çalışır (aynı anda değil).

## Nasıl çalışır

- Aynı Tk arayüzü sanal ekranda (Xvfb `:99` + openbox) açılır; Chrome gerçek pencereyle (`headless=False`) çalışır.
- Ekrana erişim: `x11vnc` (yalnız 127.0.0.1) → noVNC (`127.0.0.1:6080`) → `tailscale serve` (yalnız Tailscale ağı). İnternete açık port yok.
- Claude/komut aracı aynıdır: `~/boh-venv/bin/python -X utf8 komut.py ...`. `komut.py ac` → `systemctl --user start boh`.
- Veri: `~/.local/share/KdvOnHazirlik` (0700). Kayıt kökü: `~/Firmalar`.
- Şifre kasası: AES-256-GCM (`kasa_linux.py`). Ana anahtar `systemd-creds` ile sunucuya bağlı şifreli
  (`/etc/credstore.encrypted/boh-kasa`); açılışta `boh-anahtar.service` onu belleğe (`/run/boh/kasa.key`) çözer.
  Windows'taki DPAPI kayıtları taşınamaz: girişler sunucuda bir kez yeniden kaydedilir.
- Drive: `drive_gonder.sh` 15 dakikada bir (`boh-drive.timer`) `rclone copy ~/Firmalar gdrive:Firmalar`; Drive'da hiçbir şey
  silinmez, üzerine yazılan dosyanın eskisi `_Firmalar_Eski/<zaman>` altına gider.

## Sunucuda çalışmayan işler (yalnız Windows)

Windows masaüstü programı gerektirdiklerinden Linux'ta açık bir "yalnız Windows" hatası verirler:
GİB'den E-Mükellef'e aktarma (E-Mükellef.exe), Mihsap Desktop entegratör listesi, LucaProxy robotu (`--robot sgk`).

## Kurulum sırası

1. **Erişim denemesi (önce):** Kurulumdan sonra ilk iş E-Mükellef, Luca (iki hesap), GİB, Mihsap ve UTTS'nin sunucu
   IP'sinden açıldığını noVNC'de görmek. Cloudflare doğrulaması geçmiyorsa ya da site IP'yi reddediyorsa **atlatma yapılmaz**;
   o site için iş bilgisayarda kalır.
2. Root (kullanıcı çalıştırır): `sudo bash root_kurulum.sh claude`, ardından Tailscale (`tailscale up`, `tailscale serve --bg 6080`).
3. `claude` kullanıcısı: depo `~/kdv-skills/program` (bu depo) — `scripts/` üst klasörde (kdv-skills) olmalı.
   `bash kurulum/linux/kullanici_kurulum.sh`
4. `firmalar.json`'u `~/.local/share/KdvOnHazirlik/` altına koy (depoya girmez), `klasorleri_ac.py` ile firma klasörlerini aç.
5. `komut.py ac`; noVNC'den E-Mükellef (resimli kod), Luca (iki hesap, Authenticator anahtarları) ve Mihsap girişlerini kaydet.
6. `rclone config` → ad `gdrive`, tür Google Drive, ofisin Google hesabı (yetki: bilgisayarda `rclone authorize "drive"`);
   `rclone.conf` 0600. Sonra `systemctl --user enable --now boh-drive.timer`.
7. Salt okuma deneme işi (tek firma), sonra Drive'da aynı ağaçta göründüğünü kontrol; en son Luca yazma denemesi (tek test firması).

## Güncelleme

Sunucuda otomatik güncelleme (paket) yok: `cd ~/kdv-skills/program && git pull && python komut.py yeniden`.

## Dikkat

- Bilgisayardaki ve sunucudaki program **aynı anda** aynı hesaplarla çalıştırılmaz (oturum düşer, Authenticator kodu reddedilir).
- Sunucudaki Claude oturumu da `claude` kullanıcısıdır; kasa anahtarını teknik olarak okuyabilir. Tam yalıtım istenirse program
  ayrı bir Linux kullanıcısında çalıştırılmalı.
- `drive_gonder.sh` yalnız `~/Firmalar`'ı gönderir; Chrome profili, kasa ve komut klasörü Drive'a gitmez.
