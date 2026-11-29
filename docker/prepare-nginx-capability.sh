#!/bin/sh
set -eu

nginx=${1:-/usr/sbin/nginx}

# Some container storage drivers lose the file capability while unpacking
# image layers. Restore it before nginx or its self-check runs as talebook.
if [ "$(getcap -n "$nginx")" != "$nginx cap_net_bind_service=ep" ]; then
  setcap cap_net_bind_service=+ep "$nginx"
fi
