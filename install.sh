#!/usr/bin/env bash
set -Eeuo pipefail

umask 022

die() {
  printf '错误：%s\n' "$1" >&2
  exit 1
}

usage() {
  cat <<'EOF'
用法：sudo ./install.sh --domain img.example.com --email admin@example.com

参数：
  --domain DOMAIN   图床访问域名，DNS 必须已经解析到本机
  --email EMAIL     Let's Encrypt 证书通知邮箱
EOF
}

[[ "${EUID}" -eq 0 ]] || die "请使用 sudo 执行。"

DOMAIN="${IMGDROP_DOMAIN:-}"
EMAIL="${IMGDROP_EMAIL:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain)
      [[ $# -ge 2 ]] || die "--domain 缺少参数。"
      DOMAIN="$2"
      shift 2
      ;;
    --email)
      [[ $# -ge 2 ]] || die "--email 缺少参数。"
      EMAIL="$2"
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

[[ -n "$DOMAIN" ]] || die "请提供 --domain。"
[[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || die "域名格式不正确。"
[[ -n "$EMAIL" ]] || die "请提供 --email。"
[[ "$EMAIL" == *@*.* ]] || die "邮箱格式不正确。"

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_SRC="$SCRIPT_DIR/outputs/ImgDropWeb"
QUOTA_SRC="$SCRIPT_DIR/work"
APP_DIR=/srv/img/app
WEB_DIR=/srv/img/web
IMG_DIR=/srv/img/files
STATE_DIR="$APP_DIR/state"
ENV_FILE=/etc/imgdrop-web.env
SERVICE_FILE=/etc/systemd/system/imgdrop-web.service
NGINX_NAME="imgdrop-${DOMAIN}.conf"
NGINX_AVAILABLE="/etc/nginx/sites-available/$NGINX_NAME"
NGINX_ENABLED="/etc/nginx/sites-enabled/$NGINX_NAME"

[[ -f "$APP_SRC/server.py" ]] || die "找不到应用文件：$APP_SRC/server.py"

if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y python3 nginx certbot webp openssl ca-certificates
else
  die "当前脚本只支持 Debian/Ubuntu 系统。"
fi

command -v python3 >/dev/null 2>&1 || die "未找到 python3。"
command -v nginx >/dev/null 2>&1 || die "未找到 nginx。"
command -v certbot >/dev/null 2>&1 || die "未找到 certbot。"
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
IMG_PUBLIC_URL=https://$DOMAIN
IMG_USERNAME_FILE=$STATE_DIR/username
IMG_PASSWORD_FILE=$STATE_DIR/password.hash
IMG_SESSION_SECRET=$SESSION_SECRET
IMG_CAPACITY_BYTES=3221225472
IMG_MAX_BYTES=10485760
IMG_MAX_FILES=20
EOF
chmod 600 "$ENV_FILE"

install -o root -g root -m 0644 "$APP_SRC/imgdrop-web.service" "$SERVICE_FILE"
install -o root -g root -m 0755 "$QUOTA_SRC/img-quota-check.sh" /usr/local/sbin/img-quota-check
install -o root -g root -m 0644 "$QUOTA_SRC/img-quota-check.service" /etc/systemd/system/img-quota-check.service
install -o root -g root -m 0644 "$QUOTA_SRC/img-quota-check.timer" /etc/systemd/system/img-quota-check.timer

install -d -o root -g root -m 0755 /var/www/letsencrypt /etc/nginx/sites-available /etc/nginx/sites-enabled

if [[ ! -e "$NGINX_AVAILABLE" ]] && nginx -T 2>/dev/null | grep -Eq "server_name[[:space:]]+$DOMAIN([[:space:];]|$)"; then
  die "检测到已有 Nginx 站点使用 $DOMAIN，为避免覆盖，已停止。"
fi

HTTP_TMP="$(mktemp)"
FULL_TMP="$(mktemp)"
cleanup() {
  rm -f "$HTTP_TMP" "$FULL_TMP"
}
trap cleanup EXIT

cat > "$HTTP_TMP" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/letsencrypt;
        default_type text/plain;
        try_files \$uri =404;
    }
    location / { return 404; }
}
EOF
install -o root -g root -m 0644 "$HTTP_TMP" "$NGINX_AVAILABLE"
ln -sfn "$NGINX_AVAILABLE" "$NGINX_ENABLED"
nginx -t
systemctl reload nginx

certbot certonly --webroot --webroot-path /var/www/letsencrypt --domain "$DOMAIN" --email "$EMAIL" --agree-tos --non-interactive --keep-until-expiring

sed "s/__DOMAIN__/$DOMAIN/g" "$APP_SRC/nginx-imgdrop.conf" > "$FULL_TMP"
install -o root -g root -m 0644 "$FULL_TMP" "$NGINX_AVAILABLE"

systemctl daemon-reload
systemctl enable --now imgdrop-web.service
systemctl enable --now img-quota-check.timer
nginx -t
systemctl reload nginx

printf '\n安装完成：\n'
printf '  网址： https://%s\n' "$DOMAIN"
printf '  图片： %s\n' "$IMG_DIR"
printf '  服务： imgdrop-web.service\n'
printf '  更新： git pull && sudo ./install.sh --domain %s --email %s\n' "$DOMAIN" "$EMAIL"
