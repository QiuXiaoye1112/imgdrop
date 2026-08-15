server {
    listen 80;
    server_name img.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name img.example.com;

    root /srv/img/web;
    autoindex off;
    client_max_body_size 100m;

    location ^~ /api/ {
        proxy_pass http://127.0.0.1:18080;
    }

    location ~* "^/[0-9]{4}/[0-9]{2}/[^/]+\.(jpg|jpeg|png|webp|gif|avif)$" {
        root /srv/img/files;
        try_files $uri =404;
        limit_except GET HEAD { deny all; }
        add_header Cache-Control "public, max-age=31536000, immutable";
    }

    location / {
        try_files /index.html =404;
    }
}
