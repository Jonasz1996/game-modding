#!/usr/bin/env bash
# ModLab — one-line install / update for Linux
#   curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
# Running the same command again updates ModLab: the existing .env (your secrets) is never overwritten.
#
# Options (environment variables):
#   NONINTERACTIVE=1       never ask; install Docker automatically if it is missing
#   MODLAB_DIR=/opt/modlab install folder
#   MODLAB_PORT=8000       web port (only used when .env is created)
#   MODLAB_BRANCH=main     branch of jbogaert-labs/modlab to take compose.yaml from
#   MODLAB_COMPOSE_URL=…   take compose.yaml from another URL (testing)
set -euo pipefail

REPO="modlab"
ORG="jbogaert-labs"
BRANCH="${MODLAB_BRANCH:-main}"
DIR="${MODLAB_DIR:-/opt/${REPO}}"
PORT="${MODLAB_PORT:-8000}"
DOCS_URL="https://docs.jbogaert.be/${REPO}/"
RAW_URL="https://raw.githubusercontent.com/${ORG}/${REPO}/${BRANCH}"
COMPOSE_URL="${MODLAB_COMPOSE_URL:-${RAW_URL}/compose.yaml}"

# Requirements "without optional parts" (same values as the first table in README.md and docs/install.md;
# measured: ~170 MB RAM and 1.8 GB disk at rest). Local AI on the same machine needs more: see "With everything".
MIN_CPUS=2;      REC_CPUS=4
MIN_RAM_MB=512;  REC_RAM_MB=2048
MIN_DISK_GB=5;   REC_DISK_GB=20

if [ -t 1 ]; then B=$'\e[1m'; R=$'\e[31m'; Y=$'\e[33m'; G=$'\e[32m'; N=$'\e[0m'; else B=""; R=""; Y=""; G=""; N=""; fi
info() { printf '%s==>%s %s\n' "$B" "$N" "$*"; }
ok()   { printf '%s ✓%s %s\n' "$G" "$N" "$*"; }
warn() { printf '%s ! %s%s\n' "$Y" "$*" "$N" >&2; }
die()  { printf '%s ✗ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }

# root for /opt, Docker install and chown; otherwise sudo
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  command -v sudo >/dev/null 2>&1 || die "Run as root or install sudo."
  SUDO="sudo"
fi

# Ask a yes/no question via /dev/tty (stdin is the script itself with curl | bash)
ask_yes() {
  local prompt="$1" answer=""
  if [ "${NONINTERACTIVE:-0}" = "1" ]; then return 0; fi
  if ! { : >/dev/tty; } 2>/dev/null; then
    die "No terminal to ask on. Run again with NONINTERACTIVE=1 to answer yes automatically."
  fi
  printf '%s [Y/n] ' "$prompt" >/dev/tty
  read -r answer </dev/tty || answer=""
  case "$answer" in ""|y|Y|yes|YES|j|J|ja) return 0 ;; *) return 1 ;; esac
}

rand_hex()    { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }
fernet_key()  { head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'; }

echo "${B}ModLab installer${N}  ($DOCS_URL)"

# 1. CPU architecture
case "$(uname -m)" in
  x86_64|amd64)  ARCH=amd64 ;;
  aarch64|arm64) ARCH=arm64 ;;
  *) die "CPU architecture $(uname -m) is not supported (amd64 or arm64 needed)." ;;
esac
CPUS="$(nproc 2>/dev/null || echo 1)"
if [ "$CPUS" -lt "$MIN_CPUS" ]; then die "$CPUS CPU core(s); ModLab needs at least $MIN_CPUS."; fi
if [ "$CPUS" -lt "$REC_CPUS" ]; then warn "$CPUS CPU cores; $REC_CPUS or more recommended (audio analyses get slow)."; fi
ok "CPU: $ARCH, $CPUS cores"

# 2. RAM (MemTotal is a bit below the nominal size, so allow 10% margin)
RAM_MB=$(( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1024 ))
if [ "$RAM_MB" -lt $(( MIN_RAM_MB * 9 / 10 )) ]; then die "${RAM_MB} MB RAM; ModLab needs at least ${MIN_RAM_MB} MB."; fi
if [ "$RAM_MB" -lt $(( REC_RAM_MB * 9 / 10 )) ]; then warn "${RAM_MB} MB RAM; ${REC_RAM_MB} MB recommended for audio analyses (local AI on this machine: 4 GB or more)."; fi
ok "RAM: ${RAM_MB} MB"

# 3. Free disk space where ModLab and Docker store data
check_disk() {
  local path="$1" label="$2" free_gb
  while [ ! -d "$path" ]; do path="$(dirname "$path")"; done
  free_gb=$(( $(df -Pk "$path" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
  if [ "$free_gb" -lt "$MIN_DISK_GB" ]; then die "$label ($path): ${free_gb} GB free; at least ${MIN_DISK_GB} GB needed."; fi
  if [ "$free_gb" -lt "$REC_DISK_GB" ]; then warn "$label ($path): ${free_gb} GB free; ${REC_DISK_GB} GB recommended."; fi
  ok "Disk $label: ${free_gb} GB free"
}
check_disk "$DIR" "install folder"
check_disk /var/lib/docker "Docker"

# 4. Docker
if ! command -v docker >/dev/null 2>&1; then
  warn "Docker is not installed."
  if ask_yes "Install Docker now with the official script (get.docker.com)?"; then
    info "Installing Docker…"
    curl -fsSL https://get.docker.com | $SUDO sh
    $SUDO systemctl enable --now docker 2>/dev/null || true
  else
    die "Docker is needed. Install it (https://docs.docker.com/engine/install/) and run this command again."
  fi
fi
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  if [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
    DOCKER="$SUDO docker"
  else
    die "Docker is installed but not running. Start it (sudo systemctl start docker) and run this command again."
  fi
fi
ok "Docker $($DOCKER version --format '{{.Server.Version}}' 2>/dev/null || echo '?')"

# 5. Compose v2
if ! $DOCKER compose version >/dev/null 2>&1; then
  die "Docker Compose v2 is missing ('docker compose'). Install the docker-compose-plugin package and run this command again."
fi
ok "$($DOCKER compose version | head -n1)"

# 6. compose.yaml from GitHub
info "Getting compose.yaml from ${ORG}/${REPO} (${BRANCH}) into ${DIR}"
$SUDO mkdir -p "$DIR/data"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
curl -fsSL "$COMPOSE_URL" -o "$TMP" || die "Could not download $COMPOSE_URL"
grep -q '^services:' "$TMP" || die "Downloaded compose.yaml is not valid."
$SUDO install -m 644 "$TMP" "$DIR/compose.yaml"
# the container runs as user 10001; it must be able to write its data folder
$SUDO chown 10001:10001 "$DIR/data"

# 7. .env with random secrets — never overwrite an existing one
if [ -f "$DIR/.env" ]; then
  ok "Existing .env kept (update)"
else
  info "Creating .env with random secrets"
  umask 077
  cat >"$TMP" <<EOF
# ModLab settings — created by install.sh on $(date -u +%Y-%m-%d). Keep this file private.
MODLAB_PORT=${PORT}
MODLAB_TAG=latest
# encrypts stored API keys; keep it with your backups of the data folder
MODLAB_SECRET_KEY=$(fernet_key)
# shared secret between ModLab and the optional AI worker (use the same value as AI_WORKER_TOKEN there)
MODLAB_AI_WORKER_TOKEN=$(rand_hex 32)
# optional
FREESOUND_API_KEY=
MODLAB_OLLAMA_URL=http://host.docker.internal:11434
MODLAB_AI_WORKER_URL=
TZ=${TZ:-Europe/Brussels}
EOF
  $SUDO install -m 600 "$TMP" "$DIR/.env"
  ok ".env created (chmod 600)"
fi

# 8. Pull and start
info "Pulling the image and starting ModLab"
cd "$DIR"
$DOCKER compose pull
$DOCKER compose up -d

PORT_NOW="$(awk -F= '/^MODLAB_PORT=/ {print $2}' "$DIR/.env" | tail -n1)"
PORT_NOW="${PORT_NOW:-8000}"
HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
ok "${B}ModLab is running.${N}"
echo "   Open:  http://${HOST_IP:-localhost}:${PORT_NOW}/"
echo "   Docs:  ${DOCS_URL}"
echo "   Folder: ${DIR}  (update: run the same command again)"
echo "   FH6 telemetry: in the game set Data Out IP to this machine, port 5685 (UDP)."
echo "   Local AI on this machine needs more RAM/disk: see \"With everything\" in the docs."
