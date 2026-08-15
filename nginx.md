# Nginx 反向代理参考

ImgDrop 主服务默认监听 `0.0.0.0:18080`，不要求域名，也不负责 HTTPS。没有域名时可以直接用 `http://服务器IP:18080`；有域名时再由 Nginx 或其他反向代理提供 HTTPS。

仓库里的 [`deploy/nginx.conf`](deploy/nginx.conf) 只是参考模板，安装脚本不会覆盖现有 Nginx 配置。使用前请替换域名和证书路径，并在已有站点配置中合并对应的 `location`。

必须保留的代理头：

```nginx
proxy_set_header Host $host;
proxy_set_header X-Forwarded-Host $host;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
```

同时在 `/etc/imgdrop-web.env` 设置：

```text
IMG_TRUST_PROXY=1
IMG_COOKIE_SECURE=auto
```

`client_max_body_size` 至少应覆盖 20 张 × 10 MiB 的批量上传，再留出 multipart 边界空间；模板使用 `210m`。修改环境文件后执行 `sudo systemctl restart imgdrop-web`。
