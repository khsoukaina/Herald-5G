#!/usr/bin/env bash
# Banc 00 : outils système et module noyau gtp5g. Une seule fois, sur la machine du banc (Ubuntu 22.04/24.04).
# Prérequis : Docker Engine + plugin « docker compose » déjà installés (https://docs.docker.com/engine/install/),
# et votre utilisateur dans le groupe docker (sudo usermod -aG docker "$USER", puis reconnexion).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

log "paquets système"
sudo apt-get update
sudo apt-get install -y git curl jq gawk iproute2 iputils-ping tcpdump tshark build-essential \
  "linux-headers-$(uname -r)" util-linux coreutils

command -v docker >/dev/null || die "Docker absent : installez Docker Engine puis relancez"
docker compose version >/dev/null 2>&1 || die "plugin « docker compose » absent"
docker info >/dev/null 2>&1 || die "docker ne répond pas sans sudo : ajoutez-vous au groupe docker et reconnectez-vous"

log "module noyau gtp5g ${H_FREE5GC_GTP5G_REF} (plan utilisateur de l'UPF)"
if grep -q '^gtp5g ' /proc/modules; then
  log "gtp5g déjà chargé : $(modinfo -F version gtp5g 2>/dev/null || echo 'version inconnue')"
else
  tmp="$(mktemp -d)"
  git clone --depth 1 --branch "$H_FREE5GC_GTP5G_REF" https://github.com/free5gc/gtp5g.git "$tmp/gtp5g"
  make -C "$tmp/gtp5g"
  sudo make -C "$tmp/gtp5g" install
  sudo modprobe gtp5g
  rm -rf "$tmp"
  grep -q '^gtp5g ' /proc/modules || die "gtp5g ne se charge pas (en-têtes du noyau ? Secure Boot ?)"
fi

log "transfert IP (nécessaire au routage vers l'UE)"
sudo sysctl -w net.ipv4.ip_forward=1 >/dev/null

log "contrôles"
for b in git curl jq gawk tc ping tcpdump tshark nsenter docker; do
  if command -v "$b" >/dev/null 2>&1; then echo "   OK        $b"; else echo "   MANQUANT  $b"; fi
done
log "terminé. Étape suivante : bench/01_core_up.sh"
