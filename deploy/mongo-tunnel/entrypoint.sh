#!/bin/sh
set -eu

: "${SSH_HOST:?}"

SSH_PORT="${SSH_PORT:-22}"
SSH_USER="${SSH_USER:-root}"
LOCAL_PORT="${LOCAL_PORT:-27017}"
REMOTE_PORT="${REMOTE_PORT:-27017}"

install -d -m 700 /root/.ssh

forward="-N -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/root/.ssh/known_hosts"
forward="$forward -o ServerAliveInterval=15 -o ServerAliveCountMax=3"
forward="$forward -o ExitOnForwardFailure=yes -o ConnectTimeout=15"
forward="$forward -L 0.0.0.0:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT} -p ${SSH_PORT}"

if [ -n "${SSH_KEY_FILE:-}" ]; then
    key="/run/secrets/ssh/${SSH_KEY_FILE}"
    [ -f "$key" ] || { echo "missing SSH key: $key" >&2; exit 1; }
    cp "$key" /root/.ssh/id_ed25519
    chmod 600 /root/.ssh/id_ed25519
    exec ssh $forward -i /root/.ssh/id_ed25519 -o IdentitiesOnly=yes "${SSH_USER}@${SSH_HOST}"
fi

: "${SSH_PASSWORD:?set SSH_PASSWORD or SSH_KEY_FILE}"
export SSHPASS="$SSH_PASSWORD"
exec sshpass -e ssh $forward "${SSH_USER}@${SSH_HOST}"
