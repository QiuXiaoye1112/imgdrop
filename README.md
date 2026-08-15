# ImgDrop

轻量的私有图片上传主服务：原生 HTML/CSS/JavaScript 前端 + Python 标准库后端。没有 Docker、数据库或复杂图床程序。

本仓库只负责部署主服务，不安装、不配置、不管理 Nginx、Caddy、Apache 或 HTTPS。域名、反向代理和证书完全由用户自行处理。

## 一键部署

适用于 Debian/Ubuntu 新主机。新主机需要可以使用 `sudo`。

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
sudo ./install.sh
```

安装脚本会自动：

- 安装 Python、`cwebp` 和 OpenSSL；
- 创建无终端登录权限的 `imgdrop` 服务账号；
- 初始化用户名和密码；
- 部署网页、Python API、systemd 服务和容量检查定时器；
- 让主服务默认监听 `127.0.0.1:18080`。

首次运行会交互式询问初始用户名和密码。重复执行更新时会保留已有用户名、密码、会话密钥和图片文件。

## 监听地址和端口

默认只监听本机回环地址，适合由用户自己的反向代理接入：

```bash
sudo ./install.sh
```

如果没有域名、需要临时通过公网 IP 直接访问：

```bash
sudo ./install.sh --bind 0.0.0.0 --port 18080
```

端口默认是 `18080`，也可以自定义：

```bash
sudo ./install.sh --bind 127.0.0.1 --port 28080
```

使用公网监听时请自行配置防火墙。HTTP 明文方式只适合临时测试，正式使用建议由你自己的 HTTPS 反向代理接入。

## 反向代理接入

用户自行配置反向代理时，只需要把：

- `/api/` 转发到主服务；
- 网页静态文件指向 `/srv/img/web`；
- 图片路径指向 `/srv/img/files`，只允许 GET/HEAD。

主服务会根据请求的 `Host` 和 `X-Forwarded-Proto` 自动生成图片链接，因此域名完全属于反向代理层，不需要写入安装命令或主服务配置。

## 目录和服务

- 图片：`/srv/img/files/YYYY/MM/随机文件名.webp`
- 网页：`/srv/img/web`
- 后端：`/srv/img/app/server.py`
- 账号状态：`/srv/img/app/state`
- systemd：`imgdrop-web.service`
- 容量检查：`img-quota-check.timer`
- 默认监听：`127.0.0.1:18080`

网页上传不需要 SFTP 或图床 SSH 密钥；SSH 密钥只用于服务器管理。

## 更新

```bash
git pull
sudo ./install.sh
```

如果安装时使用了自定义监听地址或端口，更新时重复传入相同的 `--bind` 和 `--port` 参数。

Git 仓库不包含图片、密码和密钥。新主机迁移时，图片目录和 `/srv/img/app/state` 需要从备份恢复。
