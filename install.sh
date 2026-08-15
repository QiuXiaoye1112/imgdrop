#!/usr/bin/env bash
set -Eeuo pipefail

umask 022

die() {
  printf '错误：%s\n' "$1" >&2
  exit 1
}

usage() {
  cat <<'EOF'
用法：sudo ./install.sh [参数]

参数：
  --public-url URL  图片对外访问地址，用于生成复制链接
  --bind ADDRESS    监听地址，默认 127.0.0.1
  --port PORT       监听端口，默认 18080
EOF
}

[[ "${EUID}" -eq 0 ]] || die "请使用 sudo 执行。"

BIND="${IMGDROP_BIND:-127.0.0.1}"
PORT="${IMGDROP_PORT:-18080}"
PUBLIC_URL="${IMGDROP_PUBLIC_URL:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --public-url)
      [[ $# -ge 2 ]] || die "--public-url 缺少参数。"
      PUBLIC_URL="$2"
      shift 2
      ;;
    --bind)
      [[ $# -ge 2 ]] || die "--bind 缺少参数。"
      BIND="$2"
      shift 2
      ;;
    --port)
      [[ $# -ge 2 ]] || die "--port 缺少参数。"
      PORT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      die "未知参数：$1"
      ;;
  esac
done

[[ "$BIND" =~ ^[A-Za-z0-9_.:-]+$ ]] || die "--bind 格式不正确。"
[[ "$PORT" =~ ^[0-9]+$ ]] && ((PORT >= 1 && PORT <= 65535)) || die "--port 必须是 1-65535。"
if [[ -z "$PUBLIC_URL" ]]; then
  if [[ "$BIND" == "0.0.0.0" || "$BIND" == "::" ]]; then
    die "监听公网地址时，请同时提供 --public-url。"
  fi
  PUBLIC_URL="http://$BIND:$PORT"
fi
PUBLIC_URL="${PUBLIC_URL%/}"
[[ "$PUBLIC_URL" =~ ^https?://[^[:space:]]+$ ]] || die "--public-url 格式不正确。"

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_SRC="$SCRIPT_DIR/outputs/ImgDropWeb"
QUOTA_SRC="$SCRIPT_DIR/work"
APP_DIR=/srv/img/app
WEB_DIR=/srv/img/web
IMG_DIR=/srv/img/files
STATE_DIR="$APP_DIR/state"
ENV_FILE=/etc/imgdrop-web.env
SERVICE_FILE=/etc/systemd/system/imgdrop-web.service

[[ -f "$APP_SRC/server.py" ]] || die "找不到应用文件：$APP_SRC/server.py"

if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y python3 webp openssl ca-certificates
else
  die "当前脚本只支持 Debian/Ubuntu 系统。"
fi

command -v python3 >/dev/null 2>&1 || die "未找到 python3。"
command -v cwebp >/dev/null 2>&1 || die "未找到 cwebp。"
command -v openssl >/dev/null 2>&1 || die "未找到 openssl。"

if ! id imgdrop >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin imgdrop
fi

install -d -o root -g root -m 0755 "$APP_DIR" "$WEB_DIR"
install -d -o imgdrop -g imgdrop -m 0755 "$IMG_DIR"
install -d -o imgdrop -g imgdrop -m 0700 "$STATE_DIR"

install -o root -g root -m 0755 "$APP_SRC/server.py" "$APP_DIR/server.py"
install -o root -g root -m 0644 "$APP_SRC/index.html" "$WEB_DIR/index.html"
install -o root -g root -m 0644 "$APP_SRC/app.js" "$WEB_DIR/app.js"
install -o root -g root -m 0644 "$APP_SRC/styles.css" "$WEB_DIR/styles.css"
install -o root -g root -m 0644 "$APP_SRC/avatar.png" "$WEB_DIR/avatar.png"

valid_username() {
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$ ]]
}

if [[ ! -s "$STATE_DIR/username" ]]; then
  while true; do
    read -r -p '初始用户名（3-32 位字母、数字、点、横线或下划线）：' INITIAL_USERNAME
    if valid_username "$INITIAL_USERNAME"; then
      break
    fi
    printf '%s\n' '用户名格式不正确，请重新输入。' >&2
  done
  printf '%s\n' "$INITIAL_USERNAME" > "$STATE_DIR/username"
  chown imgdrop:imgdrop "$STATE_DIR/username"
  chmod 600 "$STATE_DIR/username"
fi

if [[ ! -s "$STATE_DIR/password.hash" ]]; then
  while true; do
    read -r -s -p '初始密码（至少 12 位）：' INITIAL_PASSWORD
    printf '\n'
    read -r -s -p '再次输入初始密码：' INITIAL_PASSWORD_CONFIRM
    printf '\n'
    if [[ ${#INITIAL_PASSWORD} -lt 12 ]]; then
      printf '%s\n' '密码至少需要 12 位。' >&2
    elif [[ "$INITIAL_PASSWORD" != "$INITIAL_PASSWORD_CONFIRM" ]]; then
      printf '%s\n' '两次密码不一致。' >&2
    else
      break
    fi
  done
  IMGDROP_INITIAL_PASSWORD="$INITIAL_PASSWORD" python3 - <<'PY' > "$STATE_DIR/password.hash"
import base64
import hashlib
import os
import secrets

password = os.environ["IMGDROP_INITIAL_PASSWORD"].encode("utf-8")
iterations = 310000
salt = secrets.token_bytes(16)
digest = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
b64 = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
print(f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}")
PY
  unset IMGDROP_INITIAL_PASSWORD INITIAL_PASSWORD INITIAL_PASSWORD_CONFIRM
  chown imgdrop:imgdrop "$STATE_DIR/password.hash"
  chmod 600 "$STATE_DIR/password.hash"
fi

SESSION_SECRET=""
if [[ -r "$ENV_FILE" ]]; then
  SESSION_SECRET="$(sed -n 's/^IMG_SESSION_SECRET=//p' "$ENV_FILE" | tail -n 1)"
fi
[[ -n "$SESSION_SECRET" ]] || SESSION_SECRET="$(openssl rand -hex 32)"

cat > "$ENV_FILE" <<EOF
IMG_PUBLIC_URL=$PUBLIC_URL
IMG_USERNAME_FILE=$STATE_DIR/username
IMG_PASSWORD_FILE=$STATE_DIR/password.hash
IMG_SESSION_SECRET=$SESSION_SECRET
IMG_BIND=$BIND
IMG_PORT=$PORT
IMG_CAPACITY_BYTES=3221225472
IMG_MAX_BYTES=10485760
IMG_MAX_FILES=20
EOF
chmod 600 "$ENV_FILE"

install -o root -g root -m 0644 "$APP_SRC/imgdrop-web.service" "$SERVICE_FILE"
install -o root -g root -m 0755 "$QUOTA_SRC/img-quota-check.sh" /usr/local/sbin/img-quota-check
install -o root -g root -m 0644 "$QUOTA_SRC/img-quota-check.service" /etc/systemd/system/img-quota-check.service
install -o root -g root -m 0644 "$QUOTA_SRC/img-quota-check.timer" /etc/systemd/system/img-quota-check.timer

systemctl daemon-reload
systemctl enable --now imgdrop-web.service
systemctl enable --now img-quota-check.timer

printf '\n安装完成：\n'
printf '  服务： %s:%s\n' "$BIND" "$PORT"
printf '  对外地址： %s\n' "$PUBLIC_URL"
printf '  图片： %s\n' "$IMG_DIR"
printf '  systemd： imgdrop-web.service\n'
printf '  更新： git pull && sudo ./install.sh --public-url %s --bind %s --port %s\n' "$PUBLIC_URL" "$BIND" "$PORT"
