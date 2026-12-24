#!/bin/bash
# Sets up the Help Agent server on an Ubuntu VM. Run from a clone of the repo:
#   sudo bash server/setup.sh               (address: <your-ip>.sslip.io)
#   sudo bash server/setup.sh help.example.com
# A second argument is where your SSH key is on YOUR computer, used in the console's shell commands.
# Run it again after "git pull" to update the server.
set -e
[ "$(id -u)" = 0 ] || { echo "Run with sudo."; exit 1; }
src="$(cd "$(dirname "$0")" && pwd)"

# Use nginx if it already runs here; otherwise install Caddy
web=caddy
if systemctl is-active --quiet nginx; then
  web=nginx
else
  busy="$(ss -ltnpH '( sport = :80 or sport = :443 )' | grep -v caddy || true)"
  if [ -n "$busy" ]; then
    echo "Something else is already serving port 80 or 443, so nothing was changed:"; echo "$busy"; exit 1
  fi
fi
# the address the internet reaches (Oracle forwards the public IP to this private one)
ip="$(ip -4 route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')"

host="$1"
[ -n "$host" ] || host="$(curl -fsS4 https://api.ipify.org | tr . -).sslip.io"
[[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "That is not a host name."; exit 1; }

export NEEDRESTART_MODE=l   # don't restart the VM's other services
if [ $web = nginx ]; then extra=certbot; else extra=caddy; fi
apt-get update -q || echo "Some package sources failed to refresh; continuing."
apt-get install -qy $extra python3 openssh-server openssh-client curl
id helpagent >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin helpagent
id hatunnel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin hatunnel
usermod -p '*' hatunnel   # no password, but keys are allowed

install -d -m 755 /opt/helpagent /etc/helpagent
install -d -m 700 -o helpagent -g helpagent /var/lib/helpagent
install -m 644 "$src/hub.py" "$src/index.html" "$src/app.js" "$src/sftp.py" "$src/auth.py" "$src/history.py" \
  "$src/schedule.py" "$src/login.html" "$src/login.js" "$src/app.css" /opt/helpagent/
install -m 755 "$src/backup.sh" /opt/helpagent/backup.sh

# the terminal library, served from here and checked against known contents
fetch() {
  curl -fsSL "https://cdn.jsdelivr.net/npm/$1" -o "/opt/helpagent/$2.new"
  echo "$3  /opt/helpagent/$2.new" | sha256sum -c --quiet
  mv "/opt/helpagent/$2.new" "/opt/helpagent/$2" && chmod 644 "/opt/helpagent/$2"
}
fetch @xterm/xterm@5.5.0/lib/xterm.js xterm.js 1f991ac3b4b283ebf96e60ae23a00a52765dd3a2e46fa6fdda9f1aab032f7495
fetch @xterm/xterm@5.5.0/css/xterm.css xterm.css ba8e6985669488981ccf40c0cefe3aba80722cb6c92de7ad628b0bd717faf2b6
fetch @xterm/addon-fit@0.10.0/lib/addon-fit.js addon-fit.js bdaefa370b1bfc42ee88d46fe6072400902a4d4b2d45cd93438dda9b23c97089

# the VNC viewer for live screen control, checked the same way
curl -fsSL https://github.com/novnc/noVNC/archive/refs/tags/v1.6.0.tar.gz -o /opt/helpagent/novnc.tgz
echo "dcc97e758bb13c4554830c6458e4471dc7b02b2f057b66e6a5352b4ce2251a0d4cdca064d7fcd7511c18e40bfd41a1d6d58c6a7ed6bf68eaa21d37f61f51f015  /opt/helpagent/novnc.tgz" | sha512sum -c --quiet
rm -rf /opt/helpagent/novnc && mkdir /opt/helpagent/novnc
tar -xzf /opt/helpagent/novnc.tgz -C /opt/helpagent/novnc --no-same-owner --strip-components=1 noVNC-1.6.0/core noVNC-1.6.0/vendor
chmod -R a+rX /opt/helpagent/novnc && rm /opt/helpagent/novnc.tgz

# the key the browser terminal uses; its passphrase is never stored here
key=/var/lib/helpagent/console_key
if [ ! -f $key ] && [ -t 0 ]; then
  echo; echo "Choose a passphrase for the browser terminal. You will type it each time you open a shell."
  until ssh-keygen -q -t ed25519 -C helpagent-console -f $key && ! ssh-keygen -y -P "" -f $key >/dev/null 2>&1; do
    rm -f $key $key.pub; echo "A passphrase is required."
  done
  chown helpagent:helpagent $key $key.pub
fi
echo "https://$host" > /etc/helpagent/url
awk '{print $1" "$2}' /etc/ssh/ssh_host_ed25519_key.pub > /etc/helpagent/host_key
chmod 644 /etc/helpagent/url /etc/helpagent/host_key
rm -f /etc/helpagent/authorized_keys /etc/helpagent/devices.json
# your own public keys (the ones that sign in to this server) will be able to sign in to her computers
login="${SUDO_USER:-ubuntu}"
echo "$login" > /etc/helpagent/login
grep -E '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-[a-z0-9-]+) ' "$(getent passwd "$login" | cut -d: -f6)/.ssh/authorized_keys" > /etc/helpagent/admin_keys ||
  { echo "No SSH public key found for $login."; exit 1; }
[ ! -f $key.pub ] || cat $key.pub >> /etc/helpagent/admin_keys
[ -z "$2" ] || echo "$2" > /etc/helpagent/key_path
chmod 644 /etc/helpagent/login /etc/helpagent/admin_keys
[ ! -f /etc/helpagent/key_path ] || chmod 644 /etc/helpagent/key_path
printf '#!/bin/sh\nexec python3 /opt/helpagent/hub.py "$@"\n' > /usr/local/bin/helpagent-server
chmod 755 /usr/local/bin/helpagent-server
[ -f /etc/helpagent/admin ] || helpagent-server password
[ -f /etc/helpagent/enroll ] || helpagent-server new-code >/dev/null
printf '#!/bin/sh\nexec /usr/bin/python3 /opt/helpagent/hub.py keys\n' > /usr/local/bin/helpagent-keys
chmod 755 /usr/local/bin/helpagent-keys

# The tunnel user can only open its own listening port: no shell, no connecting to anything
cat > /etc/ssh/sshd_config.d/helpagent.conf <<'CONF'
Match User hatunnel
    AuthorizedKeysFile none
    AuthorizedKeysCommand /usr/local/bin/helpagent-keys
    AuthorizedKeysCommandUser helpagent
    ForceCommand /bin/false
    PasswordAuthentication no
    AllowTcpForwarding remote
    AllowStreamLocalForwarding no
    AllowAgentForwarding no
    X11Forwarding no
    PermitTTY no
    GatewayPorts no
    ClientAliveInterval 30
    ClientAliveCountMax 3
CONF
sshd -t
systemctl reload ssh

cat > /etc/systemd/system/helpagent.service <<'UNIT'
[Unit]
Description=Help Agent server
After=network.target

[Service]
User=helpagent
ExecStart=/usr/bin/python3 /opt/helpagent/hub.py serve
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable helpagent && systemctl restart helpagent

# nightly backup of the server data (see backup.sh)
cat > /etc/systemd/system/helpagent-backup.service <<'UNIT'
[Unit]
Description=Help Agent nightly backup

[Service]
Type=oneshot
ExecStart=/opt/helpagent/backup.sh
UNIT
cat > /etc/systemd/system/helpagent-backup.timer <<'UNIT'
[Unit]
Description=Run the Help Agent backup every day

[Timer]
OnCalendar=daily
Persistent=true

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now helpagent-backup.timer

# Oracle's Ubuntu images block these ports by default
for p in 80 443; do
  rule="-p tcp -d $ip --dport $p -j ACCEPT"
  iptables -C INPUT $rule 2>/dev/null || iptables -I INPUT $rule
  # add to the saved rules by hand, so other programs' live rules are not saved with it
  f=/etc/iptables/rules.v4
  if [ -f $f ] && ! grep -qF -- "$rule" $f; then sed -i "0,/^-A INPUT/s//-A INPUT $rule\n&/" $f; fi
done

if [ $web = caddy ]; then
  if ! grep -q "reverse_proxy 127.0.0.1:8767" /etc/caddy/Caddyfile; then
    cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-helpagent
  fi
  printf '%s {\n    reverse_proxy 127.0.0.1:8767\n}\n' "$host" > /etc/caddy/Caddyfile
  systemctl enable caddy && systemctl restart caddy
else
  # Listening on $ip only means other sites on this server are not exposed by opening the ports
  echo "net.ipv4.ip_nonlocal_bind = 1" > /etc/sysctl.d/90-helpagent.conf && sysctl -q -p /etc/sysctl.d/90-helpagent.conf
  install -d /var/www/helpagent
  site=/etc/nginx/sites-enabled/helpagent
  cat > $site <<NGINX
server { listen $ip:80 default_server; return 444; }
server {
    listen $ip:80;
    server_name $host;
    location /.well-known/acme-challenge/ { root /var/www/helpagent; }
    location / { return 301 https://\$host\$request_uri; }
}
NGINX
  nginx -t || { rm $site; exit 1; }
  systemctl reload nginx
  certbot certonly --webroot -w /var/www/helpagent -d "$host" -n --agree-tos \
    --register-unsafely-without-email --deploy-hook "systemctl reload nginx" ||
    { echo "No certificate. Allow TCP 80 and 443 in the Oracle console, then run this again."; exit 1; }
  cat >> $site <<NGINX
server {
    listen $ip:443 ssl default_server;
    server_name $host;
    ssl_certificate /etc/letsencrypt/live/$host/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$host/privkey.pem;
    client_max_body_size 64k;
    proxy_set_header X-Real-IP \$remote_addr;
    location / { proxy_pass http://127.0.0.1:8767; }
    location = /api/vnc {
        proxy_pass http://127.0.0.1:8767;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection upgrade;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 1h;
    }
    location = /api/files/upload { client_max_body_size 200m; proxy_request_buffering off; proxy_pass http://127.0.0.1:8767; }
}
NGINX
  nginx -t || { rm $site; exit 1; }
  systemctl reload nginx
fi

echo
echo "Admin console: https://$host"
echo "Also allow TCP 80 and 443 in the Oracle console (VCN security list)."
echo "Add a computer with the command shown at the bottom of the console, or: sudo helpagent-server commands"
