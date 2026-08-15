#!/usr/bin/env bash
set -Eeuo pipefail

umask 022

die() { printf '错误：%s\n' "$1" >&2; exit 1; }
env_value() { [[ -r "$ENV_FILE" ]] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 || true; }
set_env_value() {
  local key="$1" value="$2"
  if grep -q "^${key}=" "$ENV_FILE" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}
ensure_env_value() {
  local key="$1" value="$2"
  [[ -n "$(env_value "$key")" ]] || set_env_value "$key" "$value"
}

usage() {
  cat <<'EOF'
用法：sudo ./install.sh [参数]

参数：
  --bind ADDRESS    监听地址，默认 0.0.0.0（已有配置会保留）
  --port PORT       监听端口，默认 18080（已有配置会保留）
EOF
}

[[ ${EUID} -eq 0 ]] || die '请使用 sudo 执行。'
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE=/etc/imgdrop-web.env
APP_DIR=/srv/img/app
WEB_DIR=/srv/img/web
IMG_DIR=/srv/img/files
STATE_DIR="$APP_DIR/state"
VENV_DIR=/srv/img/venv
UPGRADE_BACKUP=
STAGED_VENV=
SERVICE_WAS_ACTIVE=0
SERVICE_EXISTS=0
DB_PATH=
DB_BACKUP=

rollback_upgrade() {
  printf '%s\n' '健康检查失败，正在恢复升级前版本。' >&2
  systemctl stop imgdrop-web.service >/dev/null 2>&1 || true
  if [[ -d "$UPGRADE_BACKUP/src" ]]; then
    rm -rf "$APP_DIR/src"
    cp -a "$UPGRADE_BACKUP/src" "$APP_DIR/src"
  fi
  if [[ -d "$UPGRADE_BACKUP/web" ]]; then
    rm -rf "$WEB_DIR"
    cp -a "$UPGRADE_BACKUP/web" "$WEB_DIR"
  fi
  if [[ -d "$UPGRADE_BACKUP/venv-old" ]]; then
    rm -rf "$VENV_DIR"
    mv "$UPGRADE_BACKUP/venv-old" "$VENV_DIR"
  fi
  if [[ -f "$UPGRADE_BACKUP/env" ]]; then
    install -o root -g root -m 0600 "$UPGRADE_BACKUP/env" "$ENV_FILE"
  fi
  if [[ -s "$DB_BACKUP" ]]; then
    runuser -u imgdrop -- python3 - "$DB_BACKUP" "$DB_PATH" <<'PY'
import sqlite3, sys
source = sqlite3.connect(sys.argv[1])
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
PY
  fi
  systemctl daemon-reload
  if ((SERVICE_WAS_ACTIVE)); then systemctl restart imgdrop-web.service || true; fi
  rm -rf "$UPGRADE_BACKUP"
  exit 1
}

EXISTING_BIND="$(env_value IMG_BIND)"
EXISTING_PORT="$(env_value IMG_PORT)"
EXISTING_SECRET="$(env_value IMG_SESSION_SECRET)"
EXISTING_TRUST_PROXY="$(env_value IMG_TRUST_PROXY)"
EXISTING_COOKIE_SECURE="$(env_value IMG_COOKIE_SECURE)"
BIND="${IMGDROP_BIND:-${EXISTING_BIND:-0.0.0.0}}"
PORT="${IMGDROP_PORT:-${EXISTING_PORT:-18080}}"
TRUST_PROXY="${EXISTING_TRUST_PROXY:-0}"
COOKIE_SECURE="${EXISTING_COOKIE_SECURE:-auto}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --bind) [[ $# -ge 2 ]] || die '--bind 缺少参数。'; BIND="$2"; shift 2;;
    --port) [[ $# -ge 2 ]] || die '--port 缺少参数。'; PORT="$2"; shift 2;;
    -h|--help) usage; exit 0;;
    *) usage >&2; die "未知参数：$1";;
  esac
done

[[ "$BIND" =~ ^[A-Za-z0-9_.:%-]+$ ]] || die '--bind 格式不正确。'
[[ "$PORT" =~ ^[0-9]+$ ]] && ((PORT >= 1 && PORT <= 65535)) || die '--port 必须是 1-65535。'
[[ "$TRUST_PROXY" =~ ^(0|1|true|false)$ ]] || die 'IMG_TRUST_PROXY 必须是 0/1。'
[[ "$COOKIE_SECURE" =~ ^(auto|0|1|true|false)$ ]] || die 'IMG_COOKIE_SECURE 必须是 auto/0/1。'

[[ -f "$SCRIPT_DIR/requirements.txt" ]] || die '找不到 requirements.txt。'
[[ -d "$SCRIPT_DIR/src/imgdrop" ]] || die '找不到 src/imgdrop。'
[[ -d "$SCRIPT_DIR/web" ]] || die '找不到 web。'

if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y python3 python3-venv python3-pip python3-dev build-essential ca-certificates openssl libjpeg-dev zlib1g-dev libpng-dev libwebp-dev
else
  die '当前脚本只支持 Debian/Ubuntu 系统。'
fi

command -v python3 >/dev/null 2>&1 || die '未找到 python3。'
command -v openssl >/dev/null 2>&1 || die '未找到 openssl。'

if ! id imgdrop >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin imgdrop
fi

install -d -o root -g root -m 0755 /srv/img "$APP_DIR" "$APP_DIR/src" "$WEB_DIR"
install -d -o imgdrop -g imgdrop -m 0755 "$IMG_DIR"
install -d -o imgdrop -g imgdrop -m 0700 "$STATE_DIR"

STAGED_VENV="$(mktemp -d /srv/img/.imgdrop-venv.XXXXXX)"
python3 -m venv "$STAGED_VENV"
"$STAGED_VENV/bin/python" -m pip install --disable-pip-version-check --upgrade pip
"$STAGED_VENV/bin/pip" install --disable-pip-version-check -r "$SCRIPT_DIR/requirements.txt"

if systemctl cat imgdrop-web.service >/dev/null 2>&1; then
  SERVICE_EXISTS=1
  if systemctl is-active --quiet imgdrop-web.service; then
    SERVICE_WAS_ACTIVE=1
    systemctl stop imgdrop-web.service
  fi
fi

UPGRADE_BACKUP="$(mktemp -d /srv/img/.imgdrop-upgrade.XXXXXX)"
[[ -d "$APP_DIR/src" ]] && cp -a "$APP_DIR/src" "$UPGRADE_BACKUP/src"
[[ -d "$WEB_DIR" ]] && cp -a "$WEB_DIR" "$UPGRADE_BACKUP/web"
[[ -f "$ENV_FILE" ]] && cp -a "$ENV_FILE" "$UPGRADE_BACKUP/env"
if [[ -d "$VENV_DIR" ]]; then mv "$VENV_DIR" "$UPGRADE_BACKUP/venv-old"; fi
mv "$STAGED_VENV" "$VENV_DIR"
STAGED_VENV=
rm -rf "$APP_DIR/src" "$WEB_DIR"
install -d -o root -g root -m 0755 "$APP_DIR/src" "$WEB_DIR"

while IFS= read -r -d '' file; do
  relative="${file#"$SCRIPT_DIR/src/imgdrop/"}"
  install -d -o root -g root -m 0755 "$APP_DIR/src/imgdrop/$(dirname "$relative")"
  install -o root -g root -m 0644 "$file" "$APP_DIR/src/imgdrop/$relative"
done < <(find "$SCRIPT_DIR/src/imgdrop" -type f -print0)

while IFS= read -r -d '' file; do
  relative="${file#"$SCRIPT_DIR/web/"}"
  install -d -o root -g root -m 0755 "$WEB_DIR/$(dirname "$relative")"
  install -o root -g root -m 0644 "$file" "$WEB_DIR/$relative"
done < <(find "$SCRIPT_DIR/web" -type f -print0)
install -o root -g root -m 0644 "$SCRIPT_DIR/outputs/ImgDropWeb/avatar.png" "$WEB_DIR/avatar.png"

valid_username() { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$ ]]; }
if [[ ! -s "$STATE_DIR/username" ]]; then
  while true; do
    read -r -p '初始用户名（3-32 位字母、数字、点、横线或下划线）：' INITIAL_USERNAME
    if valid_username "$INITIAL_USERNAME"; then break; fi
    printf '%s\n' '用户名格式不正确，请重新输入。' >&2
  done
  printf '%s\n' "$INITIAL_USERNAME" > "$STATE_DIR/username"
  chown imgdrop:imgdrop "$STATE_DIR/username"; chmod 600 "$STATE_DIR/username"
fi

if [[ ! -s "$STATE_DIR/password.hash" ]]; then
  while true; do
    read -r -s -p '初始密码（至少 12 位）：' INITIAL_PASSWORD; printf '\n'
    read -r -s -p '再次输入初始密码：' INITIAL_PASSWORD_CONFIRM; printf '\n'
    if [[ ${#INITIAL_PASSWORD} -lt 12 ]]; then
      printf '%s\n' '密码至少需要 12 位。' >&2
    elif [[ "$INITIAL_PASSWORD" != "$INITIAL_PASSWORD_CONFIRM" ]]; then
      printf '%s\n' '两次密码不一致。' >&2
    else break; fi
  done
  IMGDROP_INITIAL_PASSWORD="$INITIAL_PASSWORD" python3 - <<'PY' > "$STATE_DIR/password.hash"
import base64, hashlib, os, secrets
password = os.environ["IMGDROP_INITIAL_PASSWORD"].encode("utf-8")
iterations = 310000
salt = secrets.token_bytes(16)
digest = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
b64 = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
print(f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}")
PY
  unset IMGDROP_INITIAL_PASSWORD INITIAL_PASSWORD INITIAL_PASSWORD_CONFIRM
  chown imgdrop:imgdrop "$STATE_DIR/password.hash"; chmod 600 "$STATE_DIR/password.hash"
fi

SESSION_SECRET="${EXISTING_SECRET:-$(openssl rand -hex 32)}"
install -d -o root -g root -m 0755 "$(dirname "$ENV_FILE")"
[[ -f "$ENV_FILE" ]] || : > "$ENV_FILE"
ensure_env_value IMG_USERNAME_FILE "$STATE_DIR/username"
ensure_env_value IMG_PASSWORD_FILE "$STATE_DIR/password.hash"
set_env_value IMG_SESSION_SECRET "$SESSION_SECRET"
set_env_value IMG_BIND "$BIND"
set_env_value IMG_PORT "$PORT"
set_env_value IMG_TRUST_PROXY "$TRUST_PROXY"
set_env_value IMG_COOKIE_SECURE "$COOKIE_SECURE"
ensure_env_value IMG_CAPACITY_BYTES 3221225472
ensure_env_value IMG_MAX_BYTES 10485760
ensure_env_value IMG_MAX_FILES 20
ensure_env_value IMG_MAX_REQUEST_BYTES 211812352
ensure_env_value IMG_MAX_PIXELS 100000000
ensure_env_value IMG_SESSION_TTL 604800
chmod 600 "$ENV_FILE"

install -o root -g root -m 0644 "$SCRIPT_DIR/deploy/imgdrop-web.service" /etc/systemd/system/imgdrop-web.service
install -o root -g root -m 0644 "$SCRIPT_DIR/deploy/imgdrop-cleanup.service" /etc/systemd/system/imgdrop-cleanup.service
install -o root -g root -m 0644 "$SCRIPT_DIR/deploy/imgdrop-cleanup.timer" /etc/systemd/system/imgdrop-cleanup.timer
install -o root -g root -m 0755 "$SCRIPT_DIR/imgdrop-password.sh" /usr/local/sbin/imgdrop-password

chown -R root:root "$APP_DIR/src" "$WEB_DIR"
chown -R imgdrop:imgdrop "$STATE_DIR" "$IMG_DIR"
chmod 0700 "$STATE_DIR"
DB_PATH="$(env_value IMG_DB_PATH)"
[[ -n "$DB_PATH" ]] || DB_PATH="$STATE_DIR/imgdrop.sqlite3"
if [[ -s "$DB_PATH" ]]; then
  DB_BACKUP="$STATE_DIR/.imgdrop.sqlite3.upgrade-backup.$$"
  runuser -u imgdrop -- python3 - "$DB_PATH" "$DB_BACKUP" <<'PY'
import sqlite3, sys
source = sqlite3.connect(sys.argv[1])
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
PY
fi
runuser -u imgdrop -- env PYTHONPATH="$APP_DIR/src" "$VENV_DIR/bin/python" -m imgdrop.services.migration --reconcile

for old_unit in img-quota-check.timer img-quota-check.service; do
  systemctl disable --now "$old_unit" >/dev/null 2>&1 || true
  rm -f "/etc/systemd/system/$old_unit"
done

systemctl daemon-reload
systemctl enable imgdrop-web.service
systemctl restart imgdrop-web.service
systemctl enable --now imgdrop-cleanup.timer

health_check() {
  for _ in $(seq 1 30); do
    if python3 - "$PORT" <<'PY'
import sys, urllib.request
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/healthz", timeout=1) as response:
        raise SystemExit(0 if response.status == 200 else 1)
except Exception:
    raise SystemExit(1)
PY
    then return 0; fi
    sleep 1
  done
  return 1
}
if ! health_check; then rollback_upgrade; fi
rm -f "$DB_BACKUP"
rm -rf "$UPGRADE_BACKUP"

printf '\n安装/升级完成：\n'
printf '  服务： %s:%s\n' "$BIND" "$PORT"
if [[ "$BIND" == '0.0.0.0' || "$BIND" == '::' ]]; then
  SERVER_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
  [[ -n "$SERVER_IP" ]] && printf '  访问： http://%s:%s\n' "$SERVER_IP" "$PORT"
  printf '  防火墙：请放行 TCP %s\n' "$PORT"
fi
printf '  图片： %s（不会清空）\n' "$IMG_DIR"
printf '  状态： %s（不会重置）\n' "$STATE_DIR"
printf '  服务： imgdrop-web.service\n'
printf '  清理： imgdrop-cleanup.timer\n'
