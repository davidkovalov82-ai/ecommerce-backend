FROM nginx:1.27.5-alpine

ARG NGINX_CONF=nginx.conf

COPY conf /etc/nginx/gateway
COPY docker-entrypoint.d/25-cors-map.sh /docker-entrypoint.d/25-cors-map.sh
COPY ${NGINX_CONF} /etc/nginx/nginx.conf

RUN chmod +x /docker-entrypoint.d/25-cors-map.sh
