#!/bin/sh

# The grant is created by root during startup, after PUID is applied.
if [ "$(readlink "/etc/authbind/byuid/$(id -u)")" = /etc/authbind/talebook-nginx ]; then
  exec /usr/bin/authbind /run/talebook-nginx/nginx "$@"
fi

exec /usr/sbin/nginx "$@"
