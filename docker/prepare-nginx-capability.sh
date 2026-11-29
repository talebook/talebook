#!/bin/sh
set -eu

nginx=${1:-/usr/sbin/nginx}
authbind=${2:-/etc/authbind}
runtime=${3:-/run/talebook-nginx}
unprivileged_port_start=${4:-/proc/sys/net/ipv4/ip_unprivileged_port_start}
policy=$authbind/talebook-nginx

# Remove our previous grant when startup reuses the writable layer or changes PUID.
for grant in "$authbind"/byuid/*; do
  if [ -L "$grant" ] && [ "$(readlink "$grant")" = "$policy" ]; then
    rm -f "$grant"
  fi
done

# Some container storage drivers lose the file capability while unpacking
# image layers. Restore it before nginx or its self-check runs as talebook.
if [ "$(getcap -n "$nginx")" = "$nginx cap_net_bind_service=ep" ] ||
   setcap cap_net_bind_service=+ep "$nginx"; then
  exit 0
fi

uid=$(id -u talebook)
if [ "$uid" = 0 ] ||
   { [ -r "$unprivileged_port_start" ] && [ "$(cat "$unprivileged_port_start")" -le 80 ]; }; then
  exit 0
fi

# On filesystems such as AUFS the xattr write may be unsupported. Authbind's
# helper permits the two listeners for this UID without nginx gaining capabilities.
echo "nginx: using authbind for ports 80 and 443"
umask 022
install -d -m 0755 "$runtime"
# GNU install copies file contents without preserving file capabilities, which
# would make the dynamic loader ignore authbind's LD_PRELOAD.
install -m 0755 "$nginx" "$runtime/nginx"
printf '%s\n' '0.0.0.0/0,80' '0.0.0.0/0,443' '::/0,80' '::/0,443' > "$policy"
ln -s "$policy" "$authbind/byuid/$uid"
