#!/bin/bash
# macOS / Docker Desktop; the Windows game remains under the player's control.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.docker/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"
umask 077
state="$HOME/Library/Caches/VoiceBlocks"
mkdir -p "$state"
socket="$state/windows.sock"
route_file="$state/voice-route"
voice_ip=${VOICE_IP:-}
if [[ -z $voice_ip && -f config/voice-ip.local ]]; then
    voice_ip=$(<config/voice-ip.local)
fi

route_change() {
    local ipv4='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
    [[ $2 =~ $ipv4 && $3 =~ $ipv4 ]] || { echo 'Invalid voice IP or Wi-Fi gateway.' >&2; return 1; }
    osascript -e "do shell script \"/sbin/route -n $1 -host $2 $3\" with prompt \"VoiceBlocks: $1 temporary Discord voice route for $2 via Wi-Fi\" with administrator privileges"
}

remove_route() {
    local ip gateway
    [[ -f $route_file ]] || return 0
    read -r ip gateway < "$route_file"
    if route -n get "$ip" 2>/dev/null | awk -v ip="$ip" -v gw="$gateway" '
        $1 == "destination:" {host = $2 == ip} $1 == "gateway:" {via = $2 == gw}
        END {exit !(host && via)}'; then
        route_change delete "$ip" "$gateway" || return 1
    fi
    rm -f "$route_file"
}

has_tunnel() { ssh -S "$socket" -O check winbox >/dev/null 2>&1; }
close_tunnel() {
    if has_tunnel; then ssh -S "$socket" -O exit winbox; fi
}

case ${1:-} in
    stop)
        close_tunnel
        if docker info >/dev/null 2>&1; then docker compose stop voicebot; fi
        remove_route
        echo 'VoiceBlocks stopped.'
        exit 0 ;;
    start) ;;
    *) echo "Usage: $0 start|stop" >&2; exit 2 ;;
esac

docker info >/dev/null 2>&1 || docker desktop start --timeout 120
started_bot=no
started_tunnel=no
added_route=no
rollback() {
    set +e
    if [[ $started_bot == yes ]]; then docker compose stop voicebot; fi
    if [[ $started_tunnel == yes ]]; then close_tunnel; fi
    if [[ $added_route == yes ]]; then remove_route; fi
}
trap rollback EXIT
if ! has_tunnel; then
    echo 'Connecting to winbox. Make sure the Windows PC is awake.'
    # Docker Desktop can reach the LAN even if Terminal lacks local network access.
    ssh -fNT -M -S "$socket" -o BatchMode=yes -o StrictHostKeyChecking=yes \
        -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
        -o ExitOnForwardFailure=yes -o 'ProxyCommand=docker run --rm -i alpine:3.23 nc %h %p' \
        -R 127.0.0.1:8765:127.0.0.1:8765 winbox
    started_tunnel=yes
fi

if [[ -n $voice_ip ]] && route -n get "$voice_ip" | grep -q 'interface: utun'; then
    remove_route
    gateway=$(ipconfig getoption en0 router)
    route_change add "$voice_ip" "$gateway"
    printf '%s %s\n' "$voice_ip" "$gateway" > "$route_file"
    added_route=yes
fi

if [[ -z $(docker compose ps -q --status running voicebot) ]]; then
    started_bot=yes
    docker compose up -d --build voicebot
fi
container=$(docker compose ps -q voicebot)
since=$(docker inspect -f '{{.State.StartedAt}}' "$container")
echo 'Waiting for Russian speech model and Discord login…'
for ((i=0; i<60; i++)); do
    if docker logs --since "$since" "$container" 2>&1 | grep -F 'Bot connected.' >/dev/null; then
        has_tunnel || { echo 'Windows tunnel disconnected.' >&2; exit 1; }
        trap - EXIT
        echo 'Ready. Open Fabulously Optimized, load a world, then type /start in Main.'
        exit 0
    fi
    sleep 1
done
echo 'Discord did not connect in 60 seconds. Last bot logs:' >&2
docker compose logs --tail 15 voicebot >&2
exit 1
