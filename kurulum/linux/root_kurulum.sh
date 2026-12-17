#!/bin/bash
# Beyanname On Hazirlik - sunucu kurulumu, ROOT kismi. Kullanici calistirir:  sudo bash root_kurulum.sh [kullanici]
# Yaptiklari: paketler (Xvfb, openbox, x11vnc, noVNC, rclone, fontlar), Google Chrome, saat dilimi + NTP,
# kullanici servisleri icin linger, sifre kasasi ana anahtari (systemd-creds ile sunucuya bagli) + boh-anahtar servisi.
# Tekrar calistirmak zararsizdir (mevcut anahtar SILINMEZ / degistirilmez).
set -euo pipefail
KUL="${1:-claude}"
id "$KUL" >/dev/null
BURASI="$(cd "$(dirname "$0")" && pwd)"

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y xvfb xauth openbox x11vnc novnc websockify rclone \
    fonts-dejavu fonts-liberation fonts-noto-color-emoji curl ca-certificates
if ! command -v google-chrome >/dev/null; then
    t=$(mktemp -d); curl -fsSL -o "$t/chrome.deb" https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    DEBIAN_FRONTEND=noninteractive apt-get install -y "$t/chrome.deb"; rm -rf "$t"
fi
timedatectl set-timezone Europe/Istanbul
timedatectl set-ntp true || true
loginctl enable-linger "$KUL"

# --- sifre kasasi ana anahtari (32 bayt rastgele; duz metin diske yazilmaz)
install -d -m 0700 /etc/credstore.encrypted
if [ ! -s /etc/credstore.encrypted/boh-kasa ]; then
    if command -v systemd-creds >/dev/null; then
        head -c 32 /dev/urandom | systemd-creds encrypt --name=boh-kasa - /etc/credstore.encrypted/boh-kasa
    else
        echo "HATA: systemd-creds yok (systemd 250+ gerekir). Ubuntu surumunu bildirin." >&2; exit 1
    fi
    chmod 600 /etc/credstore.encrypted/boh-kasa
    echo "Kasa anahtari olusturuldu. UYARI: bu dosya yalniz BU sunucuda cozulur; sunucu yeniden kurulursa sifreler yeniden girilir."
fi
sed "s/^User=claude$/User=$KUL/" "$BURASI/systemd/boh-anahtar.service" > /etc/systemd/system/boh-anahtar.service
systemctl daemon-reload
systemctl enable --now boh-anahtar.service
systemctl restart boh-anahtar.service
test -s /run/boh/kasa.key && echo "Kasa anahtari hazir: /run/boh/kasa.key (bellekte)."

echo
echo "Root kismi bitti. Tailscale icin (bir kez):"
echo "  curl -fsSL https://tailscale.com/install.sh | sh && tailscale up"
echo "  tailscale serve --bg 6080      # noVNC yalniz sizin Tailscale aginizdan acilir"
echo "Sonra $KUL kullanicisiyla: bash $BURASI/kullanici_kurulum.sh"
