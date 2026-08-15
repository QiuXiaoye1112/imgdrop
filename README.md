# ImgDrop

一个轻量的私有图片上传网站：原生 HTML/CSS/JavaScript 前端 + Python 标准库后端 + Nginx。没有 Docker、数据库或复杂图床程序。

## 一键部署

适用于 Debian/Ubuntu 新主机。执行前请确认：

- 域名已经解析到新主机；
- 80/443 端口可以从公网访问；
- 新主机可以使用 `sudo`；
- 不要把密码、SSH 私钥或 `/etc/imgdrop-web.env` 上传到 Git。

```bash
git clone https://github.com/QiuXiaoye1112/imgdrop.git
cd imgdrop
sudo ./install.sh --domain img.example.com --email admin@example.com
```

安装脚本会自动：

- 安装 Python、Nginx、Certbot 和 `cwebp`；
- 创建无终端登录权限的 `imgdrop` 服务账号；
- 初始化用户名和密码；
- 部署网页、Python API、systemd 服务和 Nginx 配置；
- 申请并配置 Let's Encrypt HTTPS 证书；
- 启用图片容量检查定时器。

首次运行会交互式询问初始用户名和密码。重复执行更新时会保留已有用户名、密码、会话密钥和图片文件。

## 目录和服务

- 图片：`/srv/img/files/YYYY/MM/随机文件名.webp`
- 网页：`/srv/img/web`
- 后端：`/srv/img/app/server.py`
- 账号状态：`/srv/img/app/state`
- systemd：`imgdrop-web.service`
- 容量检查：`img-quota-check.timer`

Nginx 只提供图片读取和网页访问，上传接口由本机 `127.0.0.1:18080` 上的 Python 服务处理。网页上传不需要 SFTP 或图床 SSH 密钥；SSH 密钥只用于服务器管理。

## 更新

```bash
git pull
sudo ./install.sh --domain img.example.com --email admin@example.com
```

安装器只管理自己的 Nginx 配置文件，不会覆盖其他站点配置。新主机迁移时，图片目录和 `/srv/img/app/state` 需要从备份恢复；Git 仓库本身不包含图片、密码和密钥。
