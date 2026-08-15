#!/usr/bin/env bash
set -Eeuo pipefail

[[ "${EUID}" -eq 0 ]] || { printf '%s\n' '错误：请使用 sudo 执行。' >&2; exit 1; }

STATE_DIR=/srv/img/app/state
PASSWORD_FILE="$STATE_DIR/password.hash"

id imgdrop >/dev/null 2>&1 || { printf '%s\n' '错误：未找到 imgdrop 服务账号，请先运行 install.sh。' >&2; exit 1; }
install -d -o imgdrop -g imgdrop -m 0700 "$STATE_DIR"

while true; do
  read -r -s -p '新密码（至少 12 位）：' NEW_PASSWORD
  printf '\n'
  read -r -s -p '再次输入新密码：' CONFIRM_PASSWORD
  printf '\n'
  if [[ ${#NEW_PASSWORD} -lt 12 ]]; then
    printf '%s\n' '密码至少需要 12 位，请重新输入。' >&2
  elif [[ "$NEW_PASSWORD" != "$CONFIRM_PASSWORD" ]]; then
    printf '%s\n' '两次密码不一致，请重新输入。' >&2
  else
    break
  fi
done

TEMP_FILE="$(mktemp "$STATE_DIR/.password.XXXXXX")"
trap 'rm -f "$TEMP_FILE"' EXIT
IMGDROP_PASSWORD="$NEW_PASSWORD" python3 - <<'PY' > "$TEMP_FILE"
import base64
import hashlib
import os
import secrets

password = os.environ["IMGDROP_PASSWORD"].encode("utf-8")
iterations = 310000
salt = secrets.token_bytes(16)
digest = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
b64 = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
print(f"pbkdf2_sha256${iterations}${b64(salt)}${b64(digest)}")
PY
unset NEW_PASSWORD CONFIRM_PASSWORD IMGDROP_PASSWORD
chown imgdrop:imgdrop "$TEMP_FILE"
chmod 600 "$TEMP_FILE"
mv -f "$TEMP_FILE" "$PASSWORD_FILE"
systemctl restart imgdrop-web.service
printf '%s\n' '密码已修改，ImgDrop 服务已重启。'
