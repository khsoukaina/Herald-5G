#!/usr/bin/env bash
# Banc 01 : free5GC complet sous Docker (NRF, AMF, SMF, UPF, PCF, UDM, UDR, AUSF, NSSF, CHF, NEF, WebUI)
# + gNB UERANSIM. Clone free5gc-compose au commit testé, active l'API Monitoring Event du NEF,
# coupe OAuth2 (option), récupère ou construit les images free5GC v4.3.1, démarre le tout.
#   bench/01_core_up.sh           démarrage
#   bench/01_core_up.sh down      arrêt complet
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

compose_file() { cat "$H_PATH_BENCH_DIR/compose_file" 2>/dev/null || echo docker-compose.yaml; }

if [ "${1:-}" = "down" ]; then
  cd "$COMPOSE_DIR" && docker compose -f "$(compose_file)" down
  exit 0
fi

# --- 1. free5gc-compose au commit testé ----------------------------------------
is_compose_clone() {
  [ -d "$1/.git" ] && [[ "$(git -C "$1" remote get-url origin 2>/dev/null)" == *free5gc-compose* ]]
}
if [ -e "$COMPOSE_DIR" ] && ! is_compose_clone "$COMPOSE_DIR"; then
  # Dossier déjà présent mais pas un clone git de free5gc-compose (ancienne installation, archive...) :
  # on arrête ce qu'il aurait lancé, puis on le met de côté au lieu de l'écraser.
  backup="${COMPOSE_DIR}.ancien-$(date +%Y%m%d-%H%M%S)"
  log "$COMPOSE_DIR existe mais n'est pas un clone de free5gc-compose"
  for f in docker-compose.yaml docker-compose.yml docker-compose-build.yaml; do
    if [ -f "$COMPOSE_DIR/$f" ]; then
      log "arrêt des conteneurs lancés depuis $COMPOSE_DIR/$f"
      (cd "$COMPOSE_DIR" && docker compose -f "$f" down) || true
    fi
  done
  mv "$COMPOSE_DIR" "$backup"
  log "ancien dossier conservé dans $backup"
fi
if [ ! -e "$COMPOSE_DIR" ]; then
  log "clonage de free5gc-compose dans $COMPOSE_DIR"
  git clone "$H_FREE5GC_COMPOSE_REPO" "$COMPOSE_DIR"
fi
cd "$COMPOSE_DIR"
git fetch -q origin || true
# -f : les fichiers de config que ce script réécrit (nefcfg, nrfcfg) ne bloquent pas le changement de commit
git checkout -q -f "$H_FREE5GC_COMPOSE_REF" || die "commit $H_FREE5GC_COMPOSE_REF introuvable"
log "free5gc-compose @ $(git rev-parse --short HEAD)"

# Conteneurs free5GC laissés par une autre installation : mêmes noms, donc conflit au démarrage.
others=""
for c in upf mongodb nrf amf ausf nssf pcf smf udm udr chf n3iwf tngf nef webui ueransim n3iwue; do
  if docker inspect "$c" >/dev/null 2>&1; then
    wd="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$c" 2>/dev/null || true)"
    [ "$wd" = "$COMPOSE_DIR" ] || others="$others $c"
  fi
done
if [ -n "$others" ]; then
  log "conteneurs d'une autre installation free5GC :$others"
  if [ "${HERALD_YES:-0}" = 1 ]; then ans=o; else read -r -p "Les supprimer pour démarrer le banc HERALD ? [o/N] " ans; fi
  case "$ans" in
    o|O|y|Y) for c in $others; do docker rm -f "$c" >/dev/null; done; log "conteneurs supprimés" ;;
    *) die "arrêtez-les d'abord (docker rm -f$others), puis relancez" ;;
  esac
fi

# --- 2. configuration du NEF : API Monitoring Event activée --------------------------
cat > config/nefcfg.yaml <<'EOF'
info:
  version: 1.0.1
  description: "NEF initial local configuration (HERALD, Monitoring Event active)"

configuration:
  sbi:
    scheme: http
    registerIPv4: nef.free5gc.org
    bindingIPv4: nef.free5gc.org
    port: 8000
    tls:
      verify: false
      pem: cert/nef.pem
      key: cert/nef.key
  nrfUri: http://nrf.free5gc.org:8000
  nrfCertPem: cert/nrf.pem
  serviceList:
    - serviceName: nnef-pfdmanagement
    - serviceName: nnef-oam
    - serviceName: 3gpp-traffic-influence
    - serviceName: 3gpp-monitoring-event   # API AF Monitoring Event (TS 29.122), NEF >= v1.2.7
    - serviceName: nnef-callback           # rappels AMF/SMF vers le NEF

logger:
  enable: true
  level: info
  reportCaller: false
EOF
log "nefcfg.yaml : 3gpp-monitoring-event activé"

if [ "$H_FREE5GC_OAUTH" = "false" ]; then
  sed -i 's/^\(\s*oauth:\s*\)true/\1false/' config/nrfcfg.yaml
  log "nrfcfg.yaml : OAuth2 désactivé (à déclarer dans le papier)"
fi
grep -n "oauth" config/nrfcfg.yaml || true

# --- 3. images free5GC ------------------------------------------------------------
# Seuls les NF utiles à HERALD sont lancés. N3IWF, TNGF et N3IWUE (accès non 3GPP), SCP et BSF sont laissés
# de côté : inutiles ici, et l'adresse fixe de N3IWF (10.100.200.15) entre en conflit avec les adresses
# attribuées aux autres conteneurs (« Address already in use »).
SERVICES_FIRST=(db free5gc-nrf free5gc-amf)      # l'AMF a une adresse fixe (10.100.200.16) : il démarre en premier
SERVICES_REST=(free5gc-upf free5gc-ausf free5gc-nssf free5gc-pcf free5gc-smf free5gc-udm free5gc-udr
               free5gc-chf free5gc-nef free5gc-webui ueransim)
SERVICES_BUILD=(free5gc-nrf free5gc-amf "${SERVICES_REST[@]}")
TAG="$H_FREE5GC_IMAGE_TAG"
file="docker-compose.yaml"
build="$H_FREE5GC_BUILD_FROM_SOURCE"
if [ "$build" = "auto" ]; then
  if docker pull -q "free5gc/nef:$TAG" >/dev/null 2>&1; then build=no; else build=yes; fi
  log "images free5gc:$TAG sur Docker Hub : $([ "$build" = no ] && echo oui || echo 'non, construction depuis les sources')"
fi
if [ "$build" = "yes" ]; then
  file="docker-compose-build.yaml"
  if [ ! -d base/free5gc/.git ] || [ "$(git -C base/free5gc describe --tags 2>/dev/null)" != "$H_FREE5GC_SOURCE_REF" ]; then
    rm -rf base/free5gc
    git clone --recursive --branch "$H_FREE5GC_SOURCE_REF" -j "$(nproc)" https://github.com/free5gc/free5gc.git base/free5gc
  fi
  stamp="$H_PATH_BENCH_DIR/built_ref"
  if [ "${HERALD_REBUILD:-0}" != 1 ] && [ "$(cat "$stamp" 2>/dev/null)" = "$H_FREE5GC_SOURCE_REF" ] \
     && docker image inspect free5gc/nef:latest >/dev/null 2>&1; then
    log "images déjà construites pour $H_FREE5GC_SOURCE_REF (HERALD_REBUILD=1 pour reconstruire)"
  else
    log "construction des images (long : 20 à 40 min la première fois)"
    make all
    docker compose -f "$file" build "${SERVICES_BUILD[@]}"
    echo "$H_FREE5GC_SOURCE_REF" > "$stamp"
  fi
else
  printf 'FREE5GC_IMAGE_TAG=%s\n' "$TAG" > .env
  docker compose -f "$file" pull "${SERVICES_FIRST[@]}" "${SERVICES_REST[@]}"
fi
echo "$file" > "$H_PATH_BENCH_DIR/compose_file"

# --- 4. démarrage ------------------------------------------------------------------
log "démarrage du cœur ($file)"
docker compose -f "$file" down --remove-orphans >/dev/null 2>&1 || true   # repart d'un état propre
docker compose -f "$file" up -d "${SERVICES_FIRST[@]}"
for _ in $(seq 30); do running amf && break; sleep 2; done
docker compose -f "$file" up -d --no-recreate "${SERVICES_REST[@]}"
# Diagnostic d'un conteneur arrêté : affiche ses derniers journaux et la cause la plus probable.
diagnose() {
  local c="$1" logs
  logs="$(docker logs --tail 40 "$c" 2>&1 || true)"
  echo "----- docker logs --tail 40 $c -----" >&2
  echo "$logs" >&2
  echo "-------------------------------------" >&2
  case "$logs" in
    *serviceName*|*"3gpp-monitoring-event"*)
      echo "CAUSE PROBABLE : l'image du NEF est antérieure à v1.2.7 (Monitoring Event inconnu)." >&2
      echo "  -> HERALD_REBUILD=1 bench/01_core_up.sh   (reconstruit les images depuis free5GC $H_FREE5GC_SOURCE_REF)" >&2 ;;
    *"config version"*)
      echo "CAUSE PROBABLE : version du fichier de configuration refusée par cette version du NF." >&2 ;;
    *"no such host"*|*"connection refused"*|*NRF*|*nrf*)
      echo "CAUSE PROBABLE : le NRF ou un autre NF n'était pas encore prêt ; relancez bench/01_core_up.sh." >&2 ;;
    *"address already in use"*|*"Address already in use"*)
      echo "CAUSE PROBABLE : adresse ou port déjà pris ; docker network inspect ${H_FREE5GC_BRIDGE#br-}" >&2 ;;
  esac
}
for c in nrf amf smf upf pcf udm udr ausf nssf nef webui ueransim; do
  for _ in $(seq 30); do running "$c" && break; sleep 2; done
  if ! running "$c"; then
    log "$c arrêté : nouvel essai de démarrage dans 10 s (les autres NF sont maintenant prêts)"
    sleep 10
    docker start "$c" >/dev/null 2>&1 || true
    sleep 8
  fi
  if ! running "$c"; then
    diagnose "$c"
    die "le conteneur $c ne démarre pas (journaux ci-dessus)"
  fi
done
sleep 5
for c in nef amf smf upf; do   # un NF peut démarrer puis s'arrêter quelques secondes plus tard
  running "$c" || { diagnose "$c"; die "le conteneur $c s'est arrêté après le démarrage"; }
done

# --- 5. vérification : la route Monitoring Event du NEF existe ----------------------------
NEF="$(nef_url)"
body="$(curl -s --max-time 5 "$NEF/3gpp-monitoring-event/v1/${H_AF_AF_ID}/subscriptions" || true)"
case "$body" in
  *"AF is not found"*|"["*) log "NEF $NEF : API Monitoring Event disponible" ;;
  *) die "le NEF ne sert pas /3gpp-monitoring-event (réponse : ${body:-aucune}). Version du NEF < v1.2.7 ?" ;;
esac
log "terminé. Étape suivante : bench/02_provision_ue.sh"
