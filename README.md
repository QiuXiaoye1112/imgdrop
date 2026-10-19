# ImgDrop

ImgDrop 是单用户、自托管的图片图床：上传图片、服务器端处理、历史管理和链接复制集中在一个轻量网页里。它不包含注册、多用户、API Key、OAuth、Docker、外部数据库或对象存储。

## 快速安装

参考 [vps-monitor 的部署中心主机流程](https://github.com/QiuXiaoye1112/vps-monitor#部署中心主机)，在 Debian/Ubuntu 主机上执行：

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
sudo ./install.sh
```

安装脚本会创建 `/srv/img/venv`，安装 FastAPI、Uvicorn、Pillow 和 SQLite 业务层，交互式初始化用户名/密码，并注册：

- `imgdrop-web.service`：主服务，默认监听 `0.0.0.0:18080`；
- `imgdrop-cleanup.timer`：每小时清理已到期的自动删除图片。

没有域名时直接访问：

```text
http://服务器公网IP:18080
```

域名和 HTTPS 不参与主服务安装；需要反向代理时请看 [`nginx.md`](nginx.md)。仓库里的 Nginx 文件只是参考模板，安装脚本不会安装或覆盖 Nginx。

## 自定义监听

```bash
sudo ./install.sh --bind 0.0.0.0 --port 18080
```

升级时直接重复执行安装命令。脚本会保留已有的监听参数、`IMG_SESSION_SECRET`、用户名、密码、SQLite 数据库和全部图片；不会清空 `/srv/img/files` 或 `/srv/img/app/state`。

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
