#!/bin/sh
# Set up a machine to answer for the base layer with `stated serve`: Ubuntu 24.04, run as root. It can be run
# again at any time; each step leaves what is already in place.
#
#   STATED_REF=<commit>  the Stated commit to install (default: main). It must write the base's database format.
#   STATED_BASE_URL=...  the base file to serve, a .sqlite.zst; left out, no base is fetched and nothing is started.
#   STATED_DOMAIN=...    the name the service answers at; with it, Caddy takes HTTPS for that name and passes
#                        requests on. The name must already point at this machine.
#
# What it leaves: SQLite in /opt/sqlite (Ubuntu's is older than Stated needs), Stated in /srv/stated/venv, the
# base at /srv/stated/base.sqlite, searches logged to /srv/stated/queries.jsonl, the service `stated` listening on
# this machine only (port 8766), a timer that brings the base to its latest version within minutes of its publication, and a firewall
# open for SSH and the web. Searches need a key to embed the question: put OPENAI_API_KEY in /etc/stated.env,
# then `systemctl restart stated`. A search that names no company needs the index over every passage, kept in
# /srv/stated/base.vectors. This script downloads the one published with the base when there is one and never
# builds one, which a machine this size is too small to do well; the service reads it without a restart.
set -eu
ref=${STATED_REF:-main}
base=${STATED_BASE_URL:-}
domain=${STATED_DOMAIN:-}
home=/srv/stated
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq build-essential curl git zstd python3-venv ufw > /dev/null

if [ ! -x /opt/sqlite/bin/sqlite3 ]; then
    # A release named here, checked against the SHA3-256 sqlite.org publishes for it.
    version=3540100
    sum=b6ced585c750916b1052667239a12c25a7ff34e7f06e1e6e01ecb0427657d9c4
    file=sqlite-autoconf-$version.tar.gz
    curl -fsSL -o "/tmp/$file" "https://www.sqlite.org/2026/$file"
    found=$(python3 -c "import hashlib, sys; print(hashlib.sha3_256(open(sys.argv[1], 'rb').read()).hexdigest())" "/tmp/$file")
    [ "$found" = "$sum" ] || { echo "the SQLite download does not match its published checksum" >&2; exit 1; }
    tar -xzf "/tmp/$file" -C /tmp
    (cd "/tmp/sqlite-autoconf-$version" && CFLAGS="-O2 -DSQLITE_ENABLE_FTS5" ./configure --prefix=/opt/sqlite > /dev/null \
        && make -j"$(nproc)" > /dev/null 2>&1 && make install > /dev/null 2>&1)
    rm -rf "/tmp/$file" "/tmp/sqlite-autoconf-$version"
fi

id stated > /dev/null 2>&1 || useradd --system --home-dir "$home" --create-home --shell /usr/sbin/nologin stated
[ -x "$home/venv/bin/python" ] || python3 -m venv "$home/venv"
# Reinstalled each time: every commit has the same version number, so pip would otherwise keep the one it has.
"$home/venv/bin/pip" install --quiet --force-reinstall "stated-ai[index] @ git+https://github.com/Implied-Capital/Stated@$ref"
if [ ! -f /etc/stated.env ]; then
    printf 'LD_LIBRARY_PATH=/opt/sqlite/lib\n# OPENAI_API_KEY=\n' > /etc/stated.env
    chmod 600 /etc/stated.env
fi
LD_LIBRARY_PATH=/opt/sqlite/lib "$home/venv/bin/python" -c "import sqlite3, stated; print('Stated installed; Python uses SQLite', sqlite3.sqlite_version)"

cat > /etc/systemd/system/stated.service <<UNIT
[Unit]
Description=Stated: reads of the base layer over HTTP
After=network-online.target
Wants=network-online.target
ConditionPathExists=$home/base.sqlite

[Service]
User=stated
WorkingDirectory=$home
EnvironmentFile=/etc/stated.env
ExecStart=$home/venv/bin/stated --db $home/base.sqlite serve --host 127.0.0.1 --port 8766 --log $home/queries.jsonl
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/stated-pull.service <<UNIT
[Unit]
Description=Stated: bring the base to its latest version
ConditionPathExists=$home/base.sqlite

[Service]
Type=oneshot
User=stated
WorkingDirectory=$home
EnvironmentFile=/etc/stated.env
ExecStart=$home/venv/bin/stated --db $home/base.sqlite pull
# The index over every passage, when there is one, takes the new passages. It is never first built here.
ExecStartPost=/bin/sh -c 'test ! -d $home/base.vectors || $home/venv/bin/stated --db $home/base.sqlite index-vectors'
UNIT
cat > /etc/systemd/system/stated-pull.timer <<UNIT
[Unit]
Description=Stated: bring the base to its latest version soon after it is published

[Timer]
# Every ten minutes: a research folder takes a new version's catalog as soon as it is published, and its
# sessions read the text from here. A run that finds nothing new costs one small request.
OnCalendar=*:0/10
Persistent=true

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload

if [ -n "$base" ] && [ ! -f "$home/base.sqlite" ]; then
    echo "fetching $base"
    curl -fsSL "$base" | zstd -d -q -o "$home/base.part"  # zstd checks the file as it unpacks it.
    mv "$home/base.part" "$home/base.sqlite"
    chown stated:stated "$home/base.sqlite"
    # A layer of its own, which stays empty: `pull` adds to the base of a database that has one.
    runuser -u stated -- env LD_LIBRARY_PATH=/opt/sqlite/lib "$home/venv/bin/stated" --db "$home/base.sqlite" init --layer service
fi
chown -R stated:stated "$home"
if [ -f "$home/base.sqlite" ] && [ ! -d "$home/base.vectors" ]; then
    # The index over every passage, if the base's list of versions names one. Without it a search must name a company.
    (cd "$home" && runuser -u stated -- env LD_LIBRARY_PATH=/opt/sqlite/lib "$home/venv/bin/stated" --db "$home/base.sqlite" index-vectors --fetch) \
        || echo "no index over every passage was fetched: a search must name a company"
fi
if [ -f "$home/base.sqlite" ]; then
    systemctl enable --now stated.service stated-pull.timer
    systemctl restart stated.service
fi

ufw allow OpenSSH > /dev/null
ufw allow 80,443/tcp > /dev/null
ufw --force enable > /dev/null

if [ -n "$domain" ]; then
    apt-get install -y -qq caddy > /dev/null
    printf '%s {\n    reverse_proxy 127.0.0.1:8766\n}\n' "$domain" > /etc/caddy/Caddyfile
    systemctl enable --now caddy > /dev/null 2>&1
    systemctl reload caddy
fi
echo "done: $(systemctl is-active stated.service 2>/dev/null || true) service, firewall $(ufw status | head -1)"
