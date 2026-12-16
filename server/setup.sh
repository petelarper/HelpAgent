#!/bin/bash
# Sets up the Help Agent server on an Ubuntu VM. Run from a clone of the repo:
#   sudo bash server/setup.sh               (address: <your-ip>.sslip.io)
#   sudo bash server/setup.sh help.example.com
# Run it again after "git pull" to update the server.
set -e
[ "$(id -u)" = 0 ] || { echo "Run with sudo."; exit 1; }
src="$(cd "$(dirname "$0")" && pwd)"

busy="$(ss -ltnpH '( sport = :80 or sport = :443 )' | grep -v caddy || true)"
if [ -n "$busy" ]; then
  echo "Something else is already serving port 80 or 443, so nothing was changed:"; echo "$busy"; exit 1
fi

host="$1"
[ -n "$host" ] || host="$(curl -fsS4 https://api.ipify.org | tr . -).sslip.io"
[[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "That is not a host name."; exit 1; }

apt-get update -q && apt-get install -qy caddy python3 openssh-server openssh-client curl
id helpagent >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin helpagent
id hatunnel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin hatunnel
usermod -p '*' hatunnel   # no password, but keys are allowed

install -d -m 755 /opt/helpagent /etc/helpagent
install -d -m 700 -o helpagent -g helpagent /var/lib/helpagent
install -m 644 "$src/hub.py" "$src/index.html" /opt/helpagent/
echo "https://$host" > /etc/helpagent/url
awk '{print $1" "$2}' /etc/ssh/ssh_host_ed25519_key.pub > /etc/helpagent/host_key
chmod 644 /etc/helpagent/url /etc/helpagent/host_key
[ -f /etc/helpagent/authorized_keys ] || install -m 644 /dev/null /etc/helpagent/authorized_keys
printf '#!/bin/sh\nexec python3 /opt/helpagent/hub.py "$@"\n' > /usr/local/bin/helpagent-server
chmod 755 /usr/local/bin/helpagent-server
[ -f /etc/helpagent/admin ] || helpagent-server password

# The tunnel user can only open its own listening port: no shell, no connecting to anything
cat > /etc/ssh/sshd_config.d/helpagent.conf <<'CONF'
Match User hatunnel
    AuthorizedKeysFile /etc/helpagent/authorized_keys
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

if ! grep -q "reverse_proxy 127.0.0.1:8767" /etc/caddy/Caddyfile; then
  cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-helpagent
fi
printf '%s {\n    reverse_proxy 127.0.0.1:8767\n}\n' "$host" > /etc/caddy/Caddyfile
systemctl enable caddy && systemctl restart caddy

# Oracle's Ubuntu images block these ports by default
for p in 80 443; do
  iptables -C INPUT -p tcp --dport $p -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport $p -j ACCEPT
done
command -v netfilter-persistent >/dev/null && netfilter-persistent save

echo
echo "Admin console: https://$host"
echo "Also allow TCP 80 and 443 in the Oracle console (VCN security list)."
echo "Add a computer:  sudo helpagent-server add \"Grandma PC\""
