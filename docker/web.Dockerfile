# Sayonyx tender console — static assets plus the same-origin proxy to the engine.
FROM nginx:1.27-alpine

ENV WEB_PORT=8080 \
    ENGINE_HOST=engine \
    ENGINE_PORT=8765 \
    SAYONYX_TENANT_ID=grasp-electricals \
    SAYONYX_AUTOCONNECT=true \
    NGINX_ENVSUBST_FILTER='^(WEB_PORT|ENGINE_HOST|ENGINE_PORT|SAYONYX_PARTNER_TOKEN)$'

# No build step: the console is hand-authored HTML, CSS and classic scripts.
COPY Sayonyx_Tender_UI/ /usr/share/nginx/html/

# nginx renders templates through envsubst, then runs /docker-entrypoint.d/*.sh, before starting.
COPY docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY docker/web-config.sh /docker-entrypoint.d/40-sayonyx-config.sh
RUN chmod +x /docker-entrypoint.d/40-sayonyx-config.sh

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO /dev/null "http://127.0.0.1:${WEB_PORT}/index.html" || exit 1
