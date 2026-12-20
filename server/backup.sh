#!/bin/bash
# Nightly copy of Help Agent server data: /var/lib/helpagent and /etc/helpagent.
# Writes /var/backups/helpagent/helpagent-YYYYMMDD.tar.gz (root only) and keeps 14 days.
# Run by helpagent-backup.timer, installed by setup.sh.
set -e
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }

dir=/var/backups/helpagent
install -d -m 700 -o root -g root "$dir"
umask 077   # archives are readable by root only

out="$dir/helpagent-$(date +%Y%m%d).tar.gz"
tmp="$out.tmp"
# cm_* are SSH control sockets, not data
tar -czf "$tmp" --exclude='cm_*' -C / var/lib/helpagent etc/helpagent
chmod 600 "$tmp"
mv -f "$tmp" "$out"

# keep two weeks of archives
find "$dir" -maxdepth 1 -name 'helpagent-*.tar.gz' -mtime +14 -delete
echo "Backed up to $out"
