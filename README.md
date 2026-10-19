# ImgDrop

ImgDrop 是单用户、自托管的图片图床：上传图片、服务器端处理、历史管理和链接复制集中在一个轻量网页里。它不包含注册、多用户、API Key、OAuth、Docker、外部数据库或对象存储。

## 搭建方式

### 1. 准备服务器

需要一台使用 systemd 的 Debian/Ubuntu 服务器，Python 3.10 或以上，并有 root 或 sudo 权限。安装时需要能访问系统软件源和 Python 软件源；安装脚本会自动安装 Python 虚拟环境、图片处理依赖和运行服务。

先通过 SSH 登录服务器，再安装 Git：

```bash
ssh 你的用户名@服务器公网IP
sudo apt-get update
sudo apt-get install -y git ca-certificates
```

以下命令都在服务器上执行。使用 root 登录时，可省略命令前的 `sudo`。

### 2. 下载并安装

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
sudo ./install.sh
```

如果仓库是私有的，需要使用有仓库权限的 GitHub 账号认证，或改用已配置 SSH Key 的方式下载：

```bash
git clone git@github.com:QiuXiaoye1112/imgdrop.git
```

两种下载方式选一种即可。安装脚本会提示设置初始用户名和密码：

- 用户名：3–32 位字母、数字、点、横线或下划线，首位必须是字母或数字。
- 密码：至少 12 位，输入时终端不会显示字符。

安装完成后会创建 `/srv/img/venv`，安装 FastAPI、Uvicorn、Pillow 和 SQLite 业务层，并注册开机启动服务：

- `imgdrop-web.service`：主服务，默认监听 `0.0.0.0:18080`。
- `imgdrop-cleanup.timer`：每小时清理已到期的自动删除图片。

### 3. 访问网页

首次安装默认可以直接通过 IP 访问，不需要域名：

```text
http://服务器公网IP:18080
```

在云厂商安全组和服务器防火墙中放行 TCP `18080` 端口。如果已启用 UFW，可执行：

```bash
sudo ufw allow 18080/tcp
```

使用安装时设置的账号登录，选择、拖入或粘贴图片即可上传。在“图片处理设置”中可设置格式转换、水印、自动复制和自动删除，修改后点击“保存处理设置”。

上传后自动复制的是所选格式的图片链接。浏览器可能限制 HTTP 页面或没有用户操作授权的剪贴板写入；需要更好的复制兼容性时，配置 HTTPS。复制受限时，页面也提供本次结果的复制按钮和可选中的文本。

### 4. 检查是否安装成功

在服务器上执行：

```bash
sudo systemctl status imgdrop-web --no-pager
sudo systemctl status imgdrop-cleanup.timer --no-pager
curl -fsS http://127.0.0.1:18080/healthz
```

健康检查应返回包含 `"ok": true` 的 JSON。如果本机检查正常，但浏览器无法访问，检查监听地址、端口及安全组/防火墙；如果服务启动失败，查看日志：

```bash
sudo journalctl -u imgdrop-web -n 100 --no-pager
```

没有安装 `curl` 时，可以先执行 `sudo apt-get install -y curl`。如果更改了监听端口，上面的访问地址和检查命令也要使用对应端口。

## 自定义端口与 HTTPS

自定义监听地址和端口：

```bash
sudo ./install.sh --bind 0.0.0.0 --port 18080
```

使用同一台服务器上的 Nginx 反向代理时，可以只监听本机：

```bash
sudo ./install.sh --bind 127.0.0.1 --port 18080
```

此时通过域名的反向代理访问网页。域名和 HTTPS 不参与主服务安装；Nginx 的域名、证书、请求体大小和代理头配置请看 [`nginx.md`](nginx.md) 与 [`deploy/nginx.conf`](deploy/nginx.conf)。安装脚本不会安装或覆盖 Nginx，也不会申请证书。

配置 HTTPS 反代后，编辑环境文件：

```bash
sudo nano /etc/imgdrop-web.env
```

将以下配置设为：

```text
IMG_BIND=127.0.0.1
IMG_TRUST_PROXY=1
IMG_COOKIE_SECURE=auto
```

保存后重启应用；修改了 Nginx 配置时先检查，再重载：

```bash
sudo systemctl restart imgdrop-web
sudo nginx -t && sudo systemctl reload nginx
```

## 更新升级

进入最初下载的仓库目录，拉取 `main` 的最新代码，再运行安装脚本：

```bash
cd /你的仓库路径/imgdrop
git switch main
git pull --ff-only origin main
sudo ./install.sh
```

脚本会保留已有的监听参数、`IMG_SESSION_SECRET`、用户名、密码、SQLite 数据库和全部图片。升级会重新安装运行环境并重启服务；完成后检查 `/healthz`，浏览器刷新页面以加载新版界面。

升级前建议备份 `/srv/img/files`、`/srv/img/app/state` 和 `/etc/imgdrop-web.env`。备份 SQLite 时应使用 SQLite 备份工具，或先停止 `imgdrop-web.service` 和 `imgdrop-cleanup.timer`、等待正在执行的清理服务结束，再复制数据，完成后启动主服务和定时器。

## 账号

网页右上角账户菜单可以修改用户名或密码。修改后当前会话会退出。忘记密码时可以使用：

```bash
sudo imgdrop-password
```

该命令只替换密码哈希，不修改用户名、会话密钥、图片和数据库。

## 目录与数据

```text
/srv/img/files/YYYY/MM/随机文件名
/srv/img/app/state/username
/srv/img/app/state/password.hash
/srv/img/app/state/imgdrop.sqlite3
/srv/img/web
/srv/img/venv
```

首次启动或升级会运行幂等迁移，把已有图片补录到 SQLite；已有文件路径和公开 URL 不变。需要手动重跑时：

```bash
sudo -u imgdrop env PYTHONPATH=/srv/img/app/src /srv/img/venv/bin/python \
  -m imgdrop.services.migration --reconcile
```

分类是 SQLite 中的逻辑分类，不会创建真实图片目录，也不会移动或重命名图片文件。历史页面可以新建、重命名、删除分类，以及批量移动图片；删除分类只会把图片恢复到未分类，图片文件和公开 URL 不变。上传页面的“上传到”选择框也支持指定分类。

## 配置

环境文件是 `/etc/imgdrop-web.env`。主要选项：

```text
IMG_BIND=0.0.0.0
IMG_PORT=18080
IMG_TRUST_PROXY=0
IMG_COOKIE_SECURE=auto
```

使用 Nginx HTTPS 反代时，将 `IMG_TRUST_PROXY=1`，并保留 `Host`、`X-Forwarded-Host`、`X-Forwarded-Proto` 代理头。直接 HTTP IP 访问保持 `IMG_COOKIE_SECURE=auto` 即可。

批量上传请求还受 `IMG_MAX_REQUEST_BYTES` 限制，默认覆盖 20 张 × 10 MiB 图片及 multipart 边界；已有环境中的容量、单张大小、批量数量、像素上限和会话时间会在升级时保留。

## 服务管理

```bash
sudo systemctl status imgdrop-web
sudo systemctl restart imgdrop-web
sudo journalctl -u imgdrop-web -f
sudo systemctl status imgdrop-cleanup.timer
```

## 当前边界

- 自动复制有独立开关和格式选择，修改后需点击“保存处理设置”；关闭时不会自动写入剪贴板。开启后会尝试复制本次上传的全部链接。HTTPS 和浏览器权限会影响复制结果；自动复制被拦截时，可点击“复制本次…”按钮重试，或选中文字手动复制。
- JPG/JPEG/PNG 可按设置转换 WebP；WebP、GIF、AVIF 默认保留输入格式；GIF 不加水印。
- 单张最大 10 MiB，一次最多 20 张，容量默认 3 GiB，像素上限默认 1 亿像素。
- 自动删除设置关闭后不会取消已经写入 `delete_at` 的排期；手动删除不可恢复。
- AVIF 在不同 Pillow 构建中的解码支持不同，服务会校验 AVIF 容器并保留原始字节；因此不会对 AVIF 做水印或重新编码。

本仓库只负责本地代码、安装脚本和服务模板；不会自动部署、提交或推送。
