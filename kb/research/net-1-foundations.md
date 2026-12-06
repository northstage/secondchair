# Networking foundations: study notes (net-1)

Scope: OSI vs TCP/IP, Ethernet, MAC/ARP/NDP, switching, VLANs, STP/RSTP, LACP, IPv4 addressing and subnetting,
IPv6, NAT/PAT/CGNAT, ICMP, ping and traceroute, routing basics, MTU, fragmentation, PMTUD, MSS clamping,
private ranges, multicast and broadcast. Facts are checked against the sources at the end. Items marked
(unverified) come from general knowledge and were not confirmed in a fetched source.

## 1. Models: OSI vs TCP/IP

- OSI has 7 layers: 1 physical, 2 data link, 3 network, 4 transport, 5 session, 6 presentation, 7 application.
- TCP/IP (the four-layer model usually cited from RFC 1122; not confirmed in a fetched source) has 4 layers: link, internet, transport, application. Session and presentation are folded into the application.
- Use the model as a shared vocabulary for troubleshooting, not as a literal description of the stack.
- Interview framing: L2 = frames and MACs, L3 = IP packets and routing, L4 = ports and TCP/UDP state, L7 = protocols like HTTP and DNS.
- Each layer wraps the one above in a header. Encapsulation: payload -> TCP segment -> IP packet -> Ethernet frame.

## 2. Ethernet frame (wire view)

Source: Wikipedia "Ethernet frame" (fetched).
- Preamble 7 octets (alternating 1/0 for clock sync) + SFD 1 octet. These are physical-layer, not counted in the frame.
- Destination MAC 6 B, source MAC 6 B, optional 802.1Q tag 4 B, EtherType 2 B (value >= 1536), payload, FCS (CRC-32) 4 B.
- Untagged payload 46 to 1500 bytes. Shorter payloads are padded to 46 bytes. Minimum frame = 64 bytes (dst MAC through FCS).
- Standard max frame without tag = 1518 bytes (6+6+2+1500+4, derived). With tag the page lists 1522.
- MTU 1500 is the IP payload limit on standard Ethernet. Jumbo frames (about 9000) need every hop to agree.
- Broadcast MAC ff:ff:ff:ff:ff:ff. Unicast MAC: lowest bit of first octet = 0. Multicast: that bit = 1.
- EtherType examples: 0x0800 IPv4, 0x0806 ARP, 0x86DD IPv6, 0x8100 802.1Q.

## 3. ARP (IPv4) and NDP (IPv6)

Sources: RFC 826 (fetched), RFC 4861 (fetched), man ip-neighbour (fetched).
- ARP request is broadcast: "who has IP X, tell IP Y". The owner replies unicast with its MAC.
- Receivers merge the sender's IP-to-MAC mapping into their own cache even if they are not the target.
- Opcode 1 = request, 2 = reply. Ethernet hardware type = 1.
- NDP (RFC 4861) replaces ARP and uses ICMPv6: 133 Router Solicitation, 134 Router Advertisement, 135 Neighbor Solicitation, 136 Neighbor Advertisement, 137 Redirect.
- NDP sends the NS to a solicited-node multicast address derived from the low 24 bits of the target IPv6 address. Only a few hosts wake up.
- Neighbor cache states (Linux, `ip neigh`): REACHABLE, STALE, DELAY, PROBE, FAILED, INCOMPLETE, plus PERMANENT and NOARP.
- INCOMPLETE or FAILED for an on-link neighbour means no ARP reply. Common causes: wrong VLAN, host down, port isolated, duplicate or wrong IP, firewall on the host.
- ARP spoofing: a host sends unsolicited replies to claim another IP. Mitigations: Dynamic ARP Inspection, static entries, port security.

## 4. Switching and MAC learning

- A switch learns source MAC to ingress port. It floods frames to unknown unicast, broadcast and multicast destinations.
- Aging timer removes stale MAC entries (commonly 300 s, unverified).
- A switch does not decrement TTL and does not read IP. A router does.
- Hub = repeater (one collision domain). Switch = one collision domain per port. Broadcast domain is still one per VLAN.

## 5. VLANs and 802.1Q trunking

Source: Cisco 802.1Q doc (fetched).
- 802.1Q inserts a 4-byte tag between the source MAC and EtherType. Trunking device recomputes the FCS.
- VID is 12 bits: 0 to 4095. VLAN 0 and 4095 are reserved (unverified, common knowledge). Usable VLAN IDs are 1 to 4094.
- Access port: untagged frames in one VLAN. Trunk port: tagged frames for many VLANs.
- Native VLAN: frames on it cross the trunk untagged. Both ends must match. A mismatch lets traffic leak between VLANs and throws CDP/STP warnings (unverified on the specific warning text).
- Inter-VLAN routing needs a router or L3 switch SVI. Hosts in different VLANs/subnets cannot talk at L2.
- Linux: `ip link add link eth0 name eth0.100 type vlan id 100`.

## 6. Spanning Tree (STP 802.1D), RSTP (802.1w)

Source: Wikipedia "Spanning Tree Protocol" (fetched).
- Purpose: break L2 loops. Redundant links are blocked; BPDUs carry root ID and path cost.
- Root bridge = lowest bridge ID = priority (default 32768, steps of 4096) + MAC. Priority compared first.
- Port roles: root port (best path to root), designated port (forwards for a segment), blocked/alternate.
- STP states: Blocking, Listening, Learning, Forwarding, Disabled. Forward delay default 15 s each for listening and learning. Convergence roughly 30 to 50 s.
- BPDUs sent every 2 s (hello) to a multicast address.
- RSTP: roles and states simplified to 3 states (discarding, learning, forwarding). Recovery in about 3 hello times (about 6 s) or ms on link down. Uses proposal/agreement on point-to-point links. Edge ports go straight to forwarding.
- PortFast (Cisco, fetched): skip listening and learning on ports to a single end station. Wrong on switch-facing ports because it can create loops.
- BPDU Guard (Cisco, fetched): a BPDU on a PortFast port puts the port in err-disable. Stops rogue switches taking root.
- Gotchas: a loop can kill the network (broadcast storm). Check `show spanning-tree` for unexpected root. Change the root with priority, not MAC.

## 7. Link aggregation: LACP and Linux bonding

Source: kernel.org bonding.rst (fetched). Cross-check with IEEE 802.1AX (unverified text).
- LACP = IEEE 802.3ad / 802.1AX. Mode 4 in Linux bonding. Both sides must be configured. Ports in one aggregate must share speed and duplex.
- Hash policies: layer2 (MAC, default), layer2+3 (MAC + IP), layer3+4 (IP + TCP/UDP ports; not fully 802.3ad compliant, can reorder fragments).
- One flow (one 5-tuple) uses one link. Aggregation spreads flows, not single streams. Real gotcha: one big transfer cannot exceed one link speed in mode 4.
- Mode 0 (balance-rr) round-robins packets; can stripe one flow but reorders; needs switch EtherChannel config.
- Mode 1 (active-backup): no switch config, failover only.
- Check: `cat /proc/net/bonding/bond0` shows mode, LACP partner MAC and aggregator IDs.

## 8. IPv4 addressing and subnetting

Verify each number with `python3 -c "import ipaddress"` when you need certainty. Worked examples are below.

Formulas:
- Block size for a /n = 2^(32-n). Hosts = block - 2 (network and broadcast reserved), except /31 (RFC 3021, unverified) and /32.
- Network address = IP AND mask. Broadcast = network + block - 1.
- Wildcard = inverse mask (ACLs, OSPF).

Worked example A: 10.0.1.200/26
1. /26 mask = 255.255.255.192. Block size = 256 - 192 = 64.
2. Network is the multiple of 64 at or below 200: 192. Network = 10.0.1.192/26.
3. Broadcast = 192 + 63 = 255. Broadcast = 10.0.1.255.
4. Usable = 10.0.1.193 to 10.0.1.254. 62 hosts.

Worked example B: 192.168.10.77/29
1. /29 mask = 255.255.255.248. Block = 256 - 248 = 8.
2. Network = 72 (multiple of 8 at or below 77). Network 192.168.10.72/29.
3. Broadcast = 79. Usable 192.168.10.73 to 192.168.10.78. 6 hosts.

Worked example C: 172.16.5.130/27
1. Mask 255.255.255.224, block 32. Network = 128. Broadcast = 159.
2. Usable .129 to .158, 30 hosts.

Supernet / aggregation: 10.0.0.0/22 covers 10.0.0.0 to 10.0.3.255, 1024 addresses, 1022 usable. Contains 10.0.1.0/24 (verified).

Quick check on whether an IP is in a subnet: compare the first n bits. 192.168.1.50 is in 192.168.1.0/26 (verified by python), 192.168.2.10 is not in 192.168.0.0/23 (verified: 192.168.0.0/23 spans .0.0 to .1.255).

Interview framing: "How do you size a subnet?" Count hosts needed + growth + reserved, round up to the next power of 2, subtract 2, pick the prefix. Keep ranges aligned to block boundaries.

## 9. VLSM worked example (verified in Python)

Requirement: one 192.168.0.0/24 split into LAN-A 100 hosts, LAN-B 50, LAN-C 20, P2P link 2 hosts.
Method: largest first, each block aligned to its own size, no overlap.
1. LAN-A 100 hosts: need 2^7-2=126, so /25. Range 192.168.0.0/25, usable .1 to .126, broadcast .127.
2. LAN-B 50 hosts: need /26 (62 usable). Next free boundary is .128. Range 192.168.0.128/26, usable .129 to .190, broadcast .191.
3. LAN-C 20 hosts: need /27 (30 usable). Next free is .192. Range 192.168.0.192/27, usable .193 to .222, broadcast .223.
4. P2P 2 hosts: /30 (2 usable). Next free is .224. Range 192.168.0.224/30, usable .225 and .226, broadcast .227.
5. Remaining space .228 to .255 is free for growth.

Common mistakes: starting smaller subnets first and fragmenting the space; forgetting the two reserved addresses; off-by-one at the start of the block.

## 10. Private and special IPv4 ranges

Sources: RFC 1918 (fetched), RFC 6598 (fetched), RFC 5771 (partly fetched).
- RFC 1918: 10.0.0.0/8, 172.16.0.0/12 (172.16 to 172.31), 192.168.0.0/16. ISP routers should filter these.
- RFC 6598 Shared Address Space: 100.64.0.0/10 (size 4,194,304 verified). For CGN links between CPE and carrier NAT, not for LANs.
- Loopback 127.0.0.0/8. Link-local 169.254.0.0/16 (APIPA/no DHCP). Documentation ranges 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24 (RFC 5737, unverified in this session).
- Multicast 224.0.0.0/4 (verified as 268,435,456 addresses). Local control 224.0.0.0/24 (verified: 224.0.0.0/24 "not forwarded off link", e.g. OSPF 224.0.0.5).
- Limited broadcast 255.255.255.255 (not in fetched sources; general knowledge).

## 11. NAT, PAT, CGNAT

Sources: RFC 3022 (fetched), RFC 6147 (fetched), RFC 6052 (fetched), RFC 6598 (fetched).
- Basic NAT: maps private IP to public IP one-to-one.
- NAPT/PAT (RFC 3022): many private hosts share one public IP. Binding is (private addr, private port) to (public addr, assigned port). Inbound lookup is by the assigned port.
- NAT rewrites IP/TCP/UDP headers and fixes checksums. Breaks end-to-end addressing and some protocols that embed IPs (FTP active, SIP, IPsec without NAT-T).
- Unsolicited inbound is dropped unless port forwarding (static mapping) exists.
- CGNAT: ISP does NAT44 for many customers, using 100.64.0.0/10 on the CPE-to-CGN link.
- NAT64 (RFC 6052): well-known prefix 64:ff9b::/96. IPv4 embedded in the low 32 bits. 192.0.2.1 becomes 64:ff9b::c000:201 (verified in python).
- DNS64 (RFC 6147): synthesizes AAAA from A using the NAT64 prefix when no real AAAA exists. Client, DNS64 resolver and NAT64 box must agree on the prefix.
- Gotcha: NAT state table fills up (conntrack on Linux). See the existing ktn-conntrack entry.

## 12. IPv6 essentials

Sources: RFC 4291 (fetched), RFC 4862 (fetched), RFC 8200 (fetched), RFC 4861 (fetched).
- Address types: unicast (global 2000::/3 in practice, unverified), link-local fe80::/10, unique local fc00::/7, multicast ff00::/8, loopback ::1/128, unspecified ::/128. No broadcast.
- Anycast drawn from unicast space.
- Interface ID is 64 bits in Modified EUI-64 for unicast addresses. Standard LAN subnets are /64.
- SLAAC (RFC 4862): host builds address = advertised /64 prefix + interface ID. Only prefixes with the A flag set are used. Preferred lifetime then deprecated. Valid lifetime then invalid. DAD via NS to the solicited-node address (default one transmit).
- DHCPv6 is optional; the M and O flags in RA select stateful or stateless (unverified detail, common knowledge).
- Routers do not fragment in IPv6 (RFC 8200 section 4.5). Only the source fragments. Minimum link MTU 1280. Hosts must accept reassembly up to 1500 octets.
- IPv6 header has no checksum (RFC 8200 section 3). Upper layers include the pseudo-header.
- Dual stack: both IPv4 and IPv6 on the host. Happy Eyeballs (RFC 8305, unverified in this session) races them.
- ICMPv6 must not be filtered entirely. NDP and PMTUD depend on it.

## 13. ICMP, ping, traceroute

Sources: RFC 792 (fetched), man ping (fetched), Wikipedia Traceroute (fetched).
- ICMP type 0 Echo Reply, 8 Echo Request.
- Type 3 Destination Unreachable: code 0 net, 1 host, 2 protocol, 3 port, 4 fragmentation needed and DF set, 5 source route failed.
- Type 11 Time Exceeded: code 0 TTL exceeded in transit, code 1 fragment reassembly timed out.
- ping: ICMP echo. `-s` sets payload size (default 56, +8 ICMP, +20 IP = 84 bytes on the wire). `-M do` sets DF; `-M want` fragments locally; `-M dont` clears DF. `-c` count, `-i` interval, `-W` wait timeout, `-t` TTL.
- Path MTU test: `ping -M do -s 1472 host` (1472 + 28 = 1500). Fails with "message too long" locally, or "frag needed" from a router.
- traceroute (Unix default): UDP probes to ports 33434 and up, TTL 1, 2, 3... Each router returns Time Exceeded. Destination returns Port Unreachable (UDP) or Echo Reply (ICMP). Windows tracert uses ICMP. Some hops show `*` when ICMP is filtered or rate-limited.
- Gotcha: a trace that stops early may just be a filtered router. Ping success does not prove TCP works.
- ICMP is not optional. Blocking all of it breaks PMTUD (RFC 2923, fetched).

## 14. Routing basics

Sources: RFC 1812 (fetched in part; section 2.2.5.2 quoted), man ip-route (fetched).
- Longest prefix match: a router must use the most specific matching route (RFC 1812 section 2.2.5.2). /24 beats /16 beats /0.
- Default route = 0.0.0.0/0 (IPv4) or ::/0 (IPv6). Matches everything not more specific.
- Linux main table is ID 254. Policy routing adds rules and other tables.
- Route types: unicast, local, broadcast, unreachable (ICMP host unreachable), blackhole (silent), prohibit (ICMP admin prohibited), throw, nat (removed since 2.6). Per man ip-route.
- Route preference: lower wins when prefixes are equal. Protocol field: boot, static, kernel, redirect, ra, or custom.
- Static routes: manual, predictable, no failover. Dynamic routing (OSPF, BGP, IS-IS) learns and reconverges. BGP is in the existing ns1-bgp entry.
- Router forwards only if ip_forward is on. Routers decrement TTL and drop at zero, sending ICMP Time Exceeded (RFC 1812 section 2.3, fetched).
- Gateway in the host route table: packet goes to MAC of gateway IP (via ARP). The host still needs its own ARP for the gateway.
- Asymmetric routing: return path differs from forward path. Breaks stateful firewalls. Check with `ip route get <dst>` and the reverse path.

## 15. MTU, fragmentation, PMTUD, MSS

Sources: RFC 791 (fetched), RFC 1191 (fetched), RFC 2923 (fetched), RFC 8200 (fetched), iptables-extensions TCPMSS (fetched in part).
- IPv4 fragmentation: Identification (16 b) groups fragments. DF flag: do not fragment. MF flag: more fragments. Fragment offset in 8-byte units. Minimum MTU 68.
- Routers may fragment IPv4 if DF is clear. IPv6 routers never fragment.
- PMTUD (RFC 1191): host sets DF, router with a smaller MTU drops and returns ICMP type 3 code 4 with next-hop MTU. Host lowers its estimate. Cache ages out after about 10 minutes (RFC 1191 section 6.3).
- PMTUD black hole (RFC 2923): ICMP type 3/4 is filtered. Small packets (SYN, ping, small replies) work. Large segments stall and then time out. Symptom: "connection hangs after the first big response". Classic "works for small, hangs for large".
- MSS = MTU - IP header - TCP header. Typical: 1500 - 20 - 20 = 1460 for IPv4, 1500 - 40 - 20 = 1440 for IPv6 (derived). Unverified: exact values for IPv6 header size 40 bytes (standard).
- MSS clamping (Linux): iptables `-t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu` (fetched text: clamp to path MTU minus 40 for IPv4, minus 60 for IPv6). Also `--set-mss N`. Clamping only lowers MSS, never raises (Linux 2.6.25+). Defaults not confirmed in fetched text.
- Fixes in order: find the MTU mismatch (tunnel, VPN, PPPoE 1492, VXLAN 1450 typical, unverified), allow ICMP frag-needed, clamp MSS on the tunnel, or lower MTU on the host.

Worked example: VPN tunnel with MTU 1400 behind a host with MTU 1500. Host sets DF on 1460-byte TCP payload. The tunnel router drops. If ICMP is blocked, TCP hangs after handshake. Clamp MSS to 1360 (1400 - 40) on the tunnel-facing side.

## 16. Multicast and broadcast

Sources: RFC 4291 (fetched), RFC 5771 (partly fetched), RFC 8200 (no multicast statement fetched).
- IPv4 multicast 224.0.0.0/4. Group membership via IGMP (IGMPv2/v3, unverified RFC number here).
- Multicast MAC: 01:00:5e + low 23 bits of group IP (common knowledge, unverified).
- IPv6 multicast ff00::/8. Replaces broadcast. Solicited-node used by NDP.
- Broadcast in IPv4 is directed (subnet broadcast) or limited (255.255.255.255). Switches flood broadcast within the VLAN. Routers do not forward it.

## 17. Interview questions and gotchas (summary)

- Two hosts on the same subnet cannot ping. Check IP and mask, then ARP (`ip neigh`), VLAN on switch port, host firewall, and duplicate IP.
- Works for small, hangs for large. PMTUD black hole or MSS mismatch. Test with `ping -M do -s`.
- Ping works, HTTP does not. TCP port blocked, MSS problem, or DNS issue. Test with `curl -v` and `nc -vz`.
- Two switches, network down. STP loop or storm. Check root bridge and blocked ports.
- Bond gives less than expected. Mode 4 single flow stays on one link. Hash policy.
- Default route missing but LAN fine. Check `ip route`, gateway ARP, and return path.
- NAT: why does inbound fail. No port forward or wrong return route.

## 18. Linux commands (verify on your distro)

```
ip addr show                       # addresses, masks
ip route get 10.0.1.5              # which route and source address the kernel uses
ip neigh show                      # ARP/NDP cache and states
ip neigh flush dev eth0           # clear neighbour cache (careful on production)
ping -M do -s 1472 10.0.0.1        # DF set, 1500-byte IP packet test
tracepath 8.8.8.8                  # path MTU and hops (uses UDP)
traceroute -n -I host              # ICMP probes, no DNS
ss -tin                            # TCP info: MSS, cwnd per socket
cat /proc/net/bonding/bond0        # bonding mode, LACP partner state
bridge vlan show                   # VLAN membership on bridge ports
python3 -c "import ipaddress as i; print(i.ip_network('10.0.0.0/22').num_addresses)"
```

Note: `ip neigh flush` changes live state. Use it only when asked.

## 19. Open gaps (more research needed)

- Exact STP/RSTP timer names and defaults beyond what Wikipedia said: fetch IEEE 802.1D/802.1w or a vendor doc.
- LACP protocol details (LACPDU timers, slow vs fast rate): fetch IEEE 802.1AX or Cisco/Juniper docs.
- IPv6 SLAAC vs DHCPv6 M/O flags: fetch RFC 4861 section 4.2 and RFC 8415.
- TCPMSS default behaviour and full man text: finish reading iptables-extensions beyond offset 100000.
- Cloudflare MTU and PMTUD learning pages returned 403 this session. Retry later.
- ARP and NDP timers and cache defaults (Linux gc_stale_time, base_reachable_time): check kernel docs (ip-sysctl.txt).
- Cisco community results for PortFast and BPDU guard conflicted on edge-port terms; use vendor docs when writing terminology.
- Happy Eyeballs (RFC 8305), IGMP RFCs, RFC 5737 documentation ranges, RFC 3021 /31: not fetched.

## Sources (URLs opened in this session)

- https://www.rfc-editor.org/rfc/rfc1918
- https://www.rfc-editor.org/rfc/rfc6598
- https://www.rfc-editor.org/rfc/rfc1191
- https://www.rfc-editor.org/rfc/rfc6052
- https://www.rfc-editor.org/rfc/rfc4862
- https://www.rfc-editor.org/rfc/rfc4861
- https://www.rfc-editor.org/rfc/rfc4291
- https://www.rfc-editor.org/rfc/rfc8200
- https://www.rfc-editor.org/rfc/rfc826
- https://www.rfc-editor.org/rfc/rfc791
- https://www.rfc-editor.org/rfc/rfc1812
- https://www.rfc-editor.org/rfc/rfc3022
- https://www.rfc-editor.org/rfc/rfc6147
- https://www.rfc-editor.org/rfc/rfc2923
- https://www.rfc-editor.org/rfc/rfc5771
- https://datatracker.ietf.org/doc/html/rfc792
- https://en.wikipedia.org/wiki/Spanning_Tree_Protocol
- https://en.wikipedia.org/wiki/Ethernet_frame
- https://en.wikipedia.org/wiki/Traceroute
- https://www.kernel.org/doc/Documentation/networking/bonding.rst
- https://www.cisco.com/c/en/us/support/docs/lan-switching/8021q/17056-741-4.html
- https://www.cisco.com/c/en/us/support/docs/lan-switching/spanning-tree-protocol/10586-65.html
- https://man7.org/linux/man-pages/man8/ip-route.8.html
- https://man7.org/linux/man-pages/man8/ping.8.html
- https://man7.org/linux/man-pages/man8/ip-neighbour.8.html
- https://man7.org/linux/man-pages/man8/iptables-extensions.8.html

Not used although searched: Cisco community threads on PortFast (conflicting terms, not cited as facts).
Blocked/404: Cloudflare MTU learning page (403), Wikipedia PortFast (404).
