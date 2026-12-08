#!/bin/bash
# UCG-Fiber runtime state that UniFi does not manage, restored by one watchdog loop:
#
# - LEOX management: host address, host route and SNAT towards the ONT (docs/wan-netia.md).
# - Static neighbours: permanent ARP entries for hosts that do not answer ARP while asleep, so
#   a routed Wake-on-LAN packet still reaches them (docs/ucg-runtime.md). The list is private,
#   in $NEIGHBOURS_FILE on the gateway: one "<ipv4> <mac>" per line, # for comments.
#
# Installed as /data/on_boot.d/20-ucg-runtime.sh and run by udm-boot.service ("UniFi Common").
# Logs: journalctl -t ucg-runtime

IFACE="eth6"
VLAN_IFACE="eth6.35"

LEOX_IP="192.168.100.1"
UCG_IP="192.168.100.2"

NEIGHBOURS_FILE="/data/ucg-runtime/static-neighbours"

CHECK_INTERVAL=60
PIDFILE="/run/ucg-runtime.pid"

# Prevent multiple watchdog instances.
if [ -f "$PIDFILE" ]; then
    OLD_PID="$(cat "$PIDFILE" 2>/dev/null)"

    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        exit 0
    fi

    rm -f "$PIDFILE"
fi

ensure_leox_management() {
    # Only operate when the expected WAN interfaces exist.
    ip link show "$IFACE" >/dev/null 2>&1 || return 0
    ip link show "$VLAN_IFACE" >/dev/null 2>&1 || return 0

    # Keep a host address so management does not add a /24 WAN route.
    if ip -4 addr show dev "$IFACE" | grep -q "${UCG_IP}/24"; then
        ip addr del "${UCG_IP}/24" dev "$IFACE"

        logger -t ucg-runtime \
            "Removed ${UCG_IP}/24 from ${IFACE}"
    fi

    if ! ip -4 addr show dev "$IFACE" | grep -q "${UCG_IP}/32"; then
        ip addr add "${UCG_IP}/32" dev "$IFACE"

        logger -t ucg-runtime \
            "Restored ${UCG_IP}/32 on ${IFACE}"
    fi

    # Explicit host route to the LEOX management interface.
    ip route replace "${LEOX_IP}/32" \
        dev "$IFACE" \
        scope link \
        src "$UCG_IP" \
        >/dev/null 2>&1

    # Restore SNAT if UniFi rebuilds the firewall.
    if ! iptables -t nat -C POSTROUTING \
        -o "$IFACE" \
        -d "${LEOX_IP}/32" \
        -j SNAT \
        --to-source "$UCG_IP" \
        >/dev/null 2>&1; then

        iptables -t nat -A POSTROUTING \
            -o "$IFACE" \
            -d "${LEOX_IP}/32" \
            -j SNAT \
            --to-source "$UCG_IP"

        logger -t ucg-runtime \
            "Restored SNAT for ${LEOX_IP}"
    fi
}

ensure_static_neighbours() {
    local ip mac dev current

    [ -r "$NEIGHBOURS_FILE" ] || return 0

    while read -r ip mac _; do
        case "$ip" in
            '' | '#'*) continue ;;
        esac
        mac="$(printf '%s' "$mac" | tr 'A-F-' 'a-f:')"

        # The bridge of the host's network, as the routing table has it now.
        dev="$(ip -4 route get "$ip" 2>/dev/null | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n 1)"
        [ -n "$dev" ] || continue

        current="$(ip neigh show "$ip" dev "$dev")"
        case "$current" in
            *"lladdr $mac PERMANENT"*) continue ;;
        esac

        if ip neigh replace "$ip" lladdr "$mac" dev "$dev" nud permanent; then
            logger -t ucg-runtime \
                "Pinned ${ip} to ${mac} on ${dev}"
        fi
    done < "$NEIGHBOURS_FILE"
}

(
    # TERM and INT end the loop; a trap that only cleaned up would let it run on.
    trap 'rm -f "$PIDFILE"' EXIT
    trap 'exit 0' INT TERM

    while true; do
        ensure_leox_management
        ensure_static_neighbours

        # In the background, so a signal ends the wait at once instead of after the sleep.
        sleep "$CHECK_INTERVAL" &
        wait "$!"
    done
) &

echo $! > "$PIDFILE"

exit 0
