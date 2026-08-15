# ImgDrop

轻量的自托管图片上传服务：原生 HTML/CSS/JavaScript 前端 + Python 标准库后端。没有 Docker、数据库或复杂图床程序。

本仓库只负责主服务，不安装、不配置、不管理 Nginx、Caddy、Apache 或 HTTPS。域名、反向代理和证书由用户自行处理。

## 部署主服务

适用于 Debian/Ubuntu 新主机。默认安装到 `/srv/img`，监听 `0.0.0.0:18080`，不需要域名。

### 1. 下载

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
```

### 2. 安装并启动

```bash
sudo ./install.sh
```

安装脚本会自动：

- 安装 Python、`cwebp` 和 OpenSSL；
- 创建无终端登录权限的 `imgdrop` 服务账号；
- 交互式初始化用户名和密码；
- 部署网页、Python API、systemd 服务、密码管理命令和容量检查定时器；
- 启动 `imgdrop-web.service`。

### 3. 修改密码

```bash
sudo imgdrop-password
```

命令会隐藏输入新密码，保存后自动重启服务。网页中的“设置”也可以修改密码。

### 4. 放行端口

在云服务器安全组和系统防火墙放行 TCP `18080`。例如使用 UFW：

```bash
sudo ufw allow 18080/tcp
```

### 5. 访问

浏览器打开：

```text
http://服务器公网IP:18080
```

使用安装时设置的用户名和密码登录。

没有域名时，直接使用公网 IP 即可。域名只在你配置 Nginx 等反向代理时使用，不参与主服务安装。

## 自定义监听

默认是 `0.0.0.0:18080`。也可以指定监听地址和端口：

```bash
sudo ./install.sh --bind 0.0.0.0 --port 28080
```

如果只让本机反向代理访问：

```bash
sudo ./install.sh --bind 127.0.0.1 --port 18080
```

主服务会根据请求的 `Host` 和 `X-Forwarded-Proto` 自动生成图片链接，因此不需要 `--domain` 或 `--public-url`。

## 服务管理

```bash
systemctl status imgdrop-web
systemctl restart imgdrop-web
journalctl -u imgdrop-web -f
```

## 更新

```bash
git pull
sudo ./install.sh
```

如果安装时使用了自定义地址或端口，更新时重复传入相同的 `--bind` 和 `--port` 参数。

## 目录

- 图片：`/srv/img/files/YYYY/MM/随机文件名.webp`
- 网页：`/srv/img/web`
- 后端：`/srv/img/app/server.py`
- 账号状态：`/srv/img/app/state`
- 密码命令：`/usr/local/sbin/imgdrop-password`
- systemd：`imgdrop-web.service`
- 容量检查：`img-quota-check.timer`

网页上传不需要 SFTP 或图床 SSH 密钥；SSH 密钥只用于服务器管理。Git 仓库不包含图片、密码和密钥。
