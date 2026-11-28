#!/bin/sh
# Writes config.js at container start so the console attaches to this deployment's own origin.
# Runs from nginx's /docker-entrypoint.d/ before the server starts.
#
# The token written here is a placeholder. nginx replaces the Authorization header on /v1/,
# so the real partner token is never served to a browser.
set -eu

: "${SAYONYX_TENANT_ID:=grasp-electricals}"
: "${SAYONYX_AUTOCONNECT:=true}"
: "${SAYONYX_API_BASE:=}"

# Empty base means "this origin", which boot.js resolves from window.location.
if [ -n "$SAYONYX_API_BASE" ]; then
  base_js="\"${SAYONYX_API_BASE}\""
else
  base_js="null"
fi

cat > /usr/share/nginx/html/config.js <<EOF
'use strict';
// Generated at container start. Do not edit; restart the web container instead.
window.SAYONYX_CONFIG = {
  autoconnect: ${SAYONYX_AUTOCONNECT},
  base: ${base_js},
  tenant: "${SAYONYX_TENANT_ID}",
  token: "proxy-injected"
};
EOF

echo "web: config.js written (tenant=${SAYONYX_TENANT_ID}, autoconnect=${SAYONYX_AUTOCONNECT})"
