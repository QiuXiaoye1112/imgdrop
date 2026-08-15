# ImgDrop

轻量的私有图片上传主服务：原生 HTML/CSS/JavaScript 前端 + Python 标准库后端。没有 Docker、数据库或复杂图床程序。

本仓库只负责部署主服务，不安装、不配置、不管理 Nginx、Caddy、Apache 或 HTTPS。反向代理和证书由用户自行配置。

## 一键部署

适用于 Debian/Ubuntu 新主机。执行前请确认：

- 已经准备好自己的反向代理；
- 反向代理可以访问本机 `127.0.0.1:18080`；
- 新主机可以使用 `sudo`；
- 不要把密码、SSH 私钥或 `/etc/imgdrop-web.env` 上传到 Git。

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
sudo ./install.sh --public-url https://img.example.com
```

安装脚本会自动：

- 安装 Python、`cwebp` 和 OpenSSL；
- 创建无终端登录权限的 `imgdrop` 服务账号；
- 初始化用户名和密码；
- 部署网页、Python API、systemd 服务和容量检查定时器；
- 让主服务监听 `127.0.0.1:18080`。

首次运行会交互式询问初始用户名和密码。重复执行更新时会保留已有用户名、密码、会话密钥和图片文件。

`--public-url` 只用于生成图片复制链接，不会创建任何 Web 服务器配置。省略时默认使用 `https://img.ethantechie.top`。

## 反向代理需要接入的内容

用户自行配置反向代理时，需要把：

- `/api/` 转发到 `http://127.0.0.1:18080`；
- 网页静态文件指向 `/srv/img/web`；
- 图片路径指向 `/srv/img/files`，只允许 GET/HEAD；
- 外部域名与 `--public-url` 保持一致。

主服务默认不直接暴露公网，只监听本机回环地址。

## 目录和服务

- 图片：`/srv/img/files/YYYY/MM/随机文件名.webp`
- 网页：`/srv/img/web`
- 后端：`/srv/img/app/server.py`
- 账号状态：`/srv/img/app/state`
- systemd：`imgdrop-web.service`
- 容量检查：`img-quota-check.timer`
- 默认端口：`127.0.0.1:18080`

网页上传不需要 SFTP 或图床 SSH 密钥；SSH 密钥只用于服务器管理。

## 更新

```bash
git pull
sudo ./install.sh --public-url https://img.example.com
```

Git 仓库不包含图片、密码和密钥。新主机迁移时，图片目录和 `/srv/img/app/state` 需要从备份恢复。
