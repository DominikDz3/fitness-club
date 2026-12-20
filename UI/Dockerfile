FROM nginx:1.27-alpine

# konfiguracja serwera i jedna statyczna strona - bez budowania frontendu
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html

EXPOSE 80