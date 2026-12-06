# Network troubleshooting: method and tools (study notes, draft)

Scope: how to reason through a network fault in an interview, and what each tool proves or does not prove.
Companion entries: `kb/entries/net-research-7.jsonl` (ids `nr7-*`). Existing entries already cover netstat vs ss,
ip vs ifconfig, traceroute vs mtr concepts, ethtool/ring buffers, MTU/PMTUD concept, conntrack exhaustion,
/proc/net/* counters, DNS config files, TIME_WAIT, accept-queue overflow and SYN cookies. These notes add the
method and the scenarios, and avoid repeating those definitions.

## 1. The method

Say the method out loud before touching a tool. Interviewers score the order of questions more than the commands.

1. **Clarify the symptom.** Which source, which destination, which protocol and port, since when, one user or all,
   one path or all. "Cannot reach the site" is three different faults: name resolution, route/firewall, or application.
2. **Reproduce and bound it.** Can you make it fail on demand? Narrow to one host, one path, one protocol, one
   direction. A working control (another host, another port, the IP instead of the name) splits the problem in half.
3. **Check recent change first.** Deploys, firewall/security group edits, route or DNS changes, certificate renewals,
   MTU or NIC changes, kernel updates. Most faults are a change; the baseline tells you what "normal" looked like.
4. **Pick the layer and the order.**
   - Bottom-up (physical/link, then IP, then transport, then application) when the symptom is "nothing works" or
     when you suspect a local NIC, cable, VLAN or ARP problem.
   - Top-down (application, then transport, then network) when one service fails and the host is otherwise healthy.
   - Divide and conquer: test the middle first (can I reach the default gateway? a host on the same subnet?), then
     halve the path. This is usually fastest on a multi-hop path.
5. **Test the cheap, local facts first.** Interface up and address present, default route present, ARP entry
   resolved, DNS answers the right IP, then the destination port.
6. **Read the failure mode, not just pass/fail.** The kind of failure says where to look:

| Observed behaviour | Usual meaning |
|---|---|
| Name does not resolve (NXDOMAIN, SERVFAIL, timeout in resolver) | DNS problem: resolver, zone, or cache |
| SYN sent, no reply at all (connect timeout) | Firewall or ACL silently dropping, or no route back, or host down |
| SYN sent, RST immediately (connection refused) | Host reachable, nothing listening, or an active reject |
| Connection established, then reset mid-stream | Middlebox idle timeout, application crash, or TLS/proxy rejection |
| Handshake completes, data stalls, large packets fail | MTU / PMTUD black hole, or window/buffer problem |
| Works for some destinations or some sizes only | MTU, asymmetric path, ECMP hashing, or a partial DNS answer set |
| Works from one host, fails from another, same destination | Source-side: route table, source IP, NAT, security group, rp_filter, proxy config |

7. **Decide and verify.** State the hypothesis, the one test that would disprove it, run it, and say what you will
   do next (roll back, escalate with evidence, change one thing).

Trade-off to name: a packet capture gives certainty but costs time and may hold sensitive data; flow logs and
counters are cheap but coarse. Start cheap, escalate to capture on one host with a tight filter.

## 2. What each tool proves and does not prove

### Reachability and path

- **ping**: ICMP echo request/reply. Proves that the destination answers ICMP and the path carries ICMP both ways.
  Does not prove TCP or UDP reachability, because many firewalls drop ICMP while allowing the service, and some
  hosts answer ICMP only from some sources. Loss in ping is a signal, not a verdict.
  - `ping -c 5 -i 0.2 <host>`: five probes, 200 ms apart.
  - `ping -c 3 -W 2 <host>`: wait up to 2 s per reply.
  - `ping -M do -s 1472 <host>`: set the Don't Fragment bit with a 1472-byte payload (1472 + 8 ICMP + 20 IP = 1500).
    `-M` takes `do`, `want`, `probe` or `dont` (per the ping(8) man page; `hint` is not a value). With `do`, a packet
    larger than the path MTU is refused locally or by a router. An explicit "Frag needed" answer means ICMP works;
    silence at large sizes while small sizes work points to a black hole.
  - `-O` reports outstanding replies; `-D` prints timestamps, useful when logging to a file.
- **traceroute / tracepath / mtr**: send probes with increasing TTL; each router that expires the packet returns
  ICMP Time Exceeded, and the destination returns a reply or Port Unreachable.
  - Loss shown at a middle hop with later hops clean is usually router-CPU ICMP rate limiting, not forwarding loss.
    Real loss is loss that persists from some hop onward to the final hop.
  - Loss only at the final hop can mean the destination limits its ICMP, or that it does not answer that probe
    type. Check the destination with the service's own protocol.
  - Probe type matters: UDP traceroute, ICMP, and TCP (`mtr -T -P 443`) can take different paths, and firewalls treat
    them differently. Match the probe to the traffic you care about.
  - `tracepath` discovers path MTU on the way and is useful when MTU is the suspect.
  - `mtr -r -w -c 100 <host>`: report mode, wide columns, 100 cycles; read Loss%, Avg, Wrst and StDev per hop.
- **ip route get <addr>**: the route the kernel would actually pick for a destination, with source address and
  device. Use it to prove which path is chosen; `ip route show table all` lists policy tables too. Exact output
  fields are not documented in the man page, so read them as "dev", "via", "src" by eye.
- **ip rule**: policy routing rules that choose a table before the main routing table. A second default route in
  another table explains "works from one interface, not the other".
- **ip neigh show**: ARP (IPv4) and NDP (IPv6) cache. States per ip-neighbour(8): REACHABLE (valid until timer),
  STALE (valid but unverified, used until next send), DELAY and PROBE (being verified), FAILED (probes went
  unanswered), INCOMPLETE (not yet resolved), PERMANENT (static), NOARP (no validation), NONE (pseudo-state).
  - `FAILED` or `INCOMPLETE` for a neighbour on the same subnet means no ARP reply: the host is down, the
    VLAN is wrong, or a firewall is in the way.
  - `ip neigh flush dev eth0` clears the cache; it does not flush PERMANENT or NOARP entries unless asked.
- **arping**: ARP-level reachability on the local segment, independent of ICMP filters.
  - `arping -I eth0 -c 3 192.0.2.10`: three ARP requests on eth0.
  - `arping -D -I eth0 -c 2 192.0.2.10`: duplicate address detection. Exit 0 means no reply (address is free);
    any reply means someone else has the address. `-U` sends unsolicited ARP (gratuitous announce).
- **hping3**: crafts TCP/UDP/ICMP packets. `hping3 -S -p 443 -c 3 <host>` sends SYN probes to port 443 (per the
  Kali page for hping3). `-T` (traceroute mode) implies `--ttl 1` with TTL walking. Useful to test a firewall rule
  with a chosen flag set, which ping and curl cannot do.

### Ports, sockets, and services

- **ss**: socket state. `ss -tan state established '( dport = :443 )'` filters established TCP to port 443.
  `ss -tni` adds per-connection TCP internals: rtt (average and mean deviation, ms), cwnd, and rcv_space; retransmit
  counts appear in the timer field of `ss -to` as `timer:(on,...,<retrans>)`.
- **nstat**: kernel SNMP counters as deltas since the last run. `nstat` shows changes since last call; `nstat -a`
  shows absolute values; `nstat -z` includes zero counters. Run it before and after a test to see retransmits,
  listen overflows and similar counters move. Counter names are in `/proc/net/snmp` and `/proc/net/netstat`.
- **nc / ncat / socat**: raw TCP/UDP endpoint. `nc -vz host 443` tests a TCP connect and reports success or refusal;
  `nc -vzu host 53` for UDP is unreliable (no reply can mean open or filtered). Use a server end to test both ends.
- **nmap**: port states, per nmap's documentation:
  - **open**: the application accepts connections (SYN answered with SYN/ACK).
  - **closed**: host responds, nothing listens (RST).
  - **filtered**: Nmap cannot tell; probes dropped (silence) or an ICMP admin-prohibited error was returned.
  - **unfiltered**: reachable but open or closed unknown (ACK scan only).
  - **open|filtered**: silence; ambiguous (UDP, FIN, NULL, Xmas scans).
  - `nmap -Pn -p 443 host` skips host discovery; use it when ping is filtered.
  - Only scan hosts you are allowed to scan.
- **telnet / openssl s_client**: `openssl s_client -connect host:443 -servername host` shows the TLS handshake,
  certificate chain, and any alert, which nc alone cannot.

### Packet capture

- **tcpdump** (flags verified against the tcpdump man page):
  - `-i any` captures on all interfaces (Linux pseudo-interface); `-i eth0` is more precise.
  - `-n` no hostname lookup; `-nn` also no port-name lookup (from the full tcpdump man page; the online page
    fetched lists only `-n`).
  - `-s 0` (or `-s 262144`, the default) captures full packets; a small snaplen truncates payloads.
  - `-w file.pcap` writes raw packets; `-r file.pcap` reads them back.
  - `-c 200` stops after 200 packets; `-v` reports counts with `-w`.
  - `-X` hex and ASCII, `-A` ASCII only, `-e` shows link-level (MAC) header, `-S` absolute sequence numbers,
    `-K` skip checksum verification (useful when offloads show bad checksums on local captures).
  - Capture filter = BPF expression, quoted in the shell: `'host 192.0.2.10 and tcp port 443'`.
  - `'tcp[tcpflags] & tcp-syn != 0 and tcp[tcpflags] & tcp-ack == 0'` matches only SYN without ACK
    (new connection attempts). Flag names listed by the man page: tcp-fin, tcp-syn, tcp-rst, tcp-push, tcp-ack,
    tcp-urg, tcp-ece, tcp-cwr. Octet 13 bit values: FIN 1, SYN 2, RST 4, PSH 8, ACK 16, URG 32, ECE 64, CWR 128.
  - `'icmp and icmp[0] == 3 and icmp[1] == 4'` matches "fragmentation needed" (type 3, code 4), as used in the
    Cloudflare PMTUD article.
  - Capture where the fault is: capture on both ends, or on the source and a middle hop, to find where packets vanish.
  - `-d` dumps compiled filter code; useful when a filter matches nothing.
- **Wireshark / tshark** TCP analysis flags (names as displayed):
  - **TCP Retransmission**: resend because the expected sequence number is past the segment.
  - **TCP Fast Retransmission**: resend after duplicate ACKs (three dup ACK rule).
  - **TCP Spurious Retransmission**: resend of data already acknowledged; the ACK was lost or late.
  - **TCP Dup ACK**: repeated zero-length ACK with unchanged window; means the receiver missed something.
  - **TCP ZeroWindow**: receiver advertises a zero window; the application or host is not reading fast enough.
  - **TCP Window Update**: window reopens after zero window.
  - **TCP Previous segment not captured**: the capture missed a segment (a capture problem, not a network one).
  - **TCP Out-Of-Order**: segment arrives behind the sequence expected.
  - RST has no separate flag in the analysis list; find it with `tcp.flags.reset == 1`.
  - Useful display filters: `tcp.analysis.retransmission`, `tcp.analysis.zero_window`, `tcp.flags.reset == 1`,
    `tls.alert_message`, `icmp.type == 3 && icmp.code == 4`.
  - Show-filter syntax in tshark: `tshark -r file.pcap -Y 'tcp.analysis.retransmission'`.

### Host, NIC and kernel

- **ip -s link show dev eth0**: RX/TX bytes, packets, errors, dropped, overrun counts. Rising `dropped` or `overrun`
  on RX is a host or ring problem; rising errors suggest physical or duplex issues.
- **ethtool**: link speed, duplex, autonegotiation (`ethtool eth0`), driver counters (`ethtool -S eth0`), offloads
  (`ethtool -k eth0`), and ring sizes (`ethtool -g eth0`). Covered in existing entries; use them for a link fault.
- **curl**: full application timing. From curl's manual:
  - `-w` write-out variables (in order of phases): time_namelookup (name resolution done), time_connect (TCP
    connected), time_appconnect (TLS/SSH handshake done), time_pretransfer (about to send), time_starttransfer
    (first byte received), time_total (whole operation). Each is cumulative from start.
  - Example: `curl -o /dev/null -s -w 'dns %{time_namelookup} tcp %{time_connect} tls %{time_appconnect} ttfb %{time_starttransfer} total %{time_total} ip %{remote_ip}\n' https://example.com/`.
  - Reading it: the difference between phases shows where the time goes. Large dns = resolver; large connect minus
    dns = path or SYN loss; large appconnect minus connect = TLS round trips or CPU; large starttransfer minus
    appconnect = server processing.
  - `--resolve host:443:203.0.113.5` pins a name to an IP without touching DNS. The `+` prefix makes the entry expire
    after one minute (curl's documented default). Use it to test one backend behind a name.
  - `--connect-to HOST1:PORT1:HOST2:PORT2` redirects the connection but keeps SNI and certificate checks on the
    original name. Good for testing a specific server behind a load balancer.
  - `--connect-timeout 5` limits only the connect phase (DNS, TCP, TLS handshake), not the whole transfer.
  - `-m 30` (`--max-time`) limits the total operation.
  - `--http2`, `--http3`: force protocol version (http3 needs a curl built with HTTP/3 support).
  - `-v` prints `>` sent headers, `<` received headers, `*` notes; `-vv` adds timestamps in curl 8.10 and later.
- **dig**: DNS query tool. `dig @1.1.1.1 example.com A +short` picks a resolver. `+trace` walks from the root.
  `+norecurse` asks the server for only what it has cached or hosts (useful to inspect a single resolver's cache).
  `+tcp` forces TCP. `+timeout=2 +tries=1` for fast failures. `dig -x 192.0.2.1` reverse lookup.
  The dig man page documents `+norecurse`, `+timeout=T` (default 5) and `+tries=T` (default 3); older guides
  write `+norec` and `+time=`, which are not what the current man page documents.
  - Check the `status:` field in the `;; ->>HEADER<<-` line: NOERROR (answer or NODATA), NXDOMAIN (name missing),
    SERVFAIL (upstream failure), REFUSED (server will not answer you). The man page confirms NXDOMAIN and SERVFAIL
    in its option text, and the header format is standard BIND output.
- **conntrack -L** and **iptables -L -v -n --line-numbers -x** / **nft list ruleset**: see existing entries on
  conntrack; use `-v` counters to see which rule is matching (packets and bytes). A rule with zero packets is not
  being reached.
- **nft monitor trace** (nftables): enable with `nft add rule ip filter trace_chain meta nftrace set 1` in a chain
  at a priority lower than the existing prerouting chain (the nftables wiki example uses priority -301 for a chain
  before prerouting at -300). Each event shows the trace id, table and chain, event type (`packet`, `rule`,
  `verdict`, `policy`) and verdict. Delete the chain when finished.
- **iperf3**: throughput test. Server `iperf3 -s` (one client at a time), client `iperf3 -c host -t 10`.
  `-P 4` parallel streams; `-R` reverse direction; `-u -b 1G` UDP at a target rate (reports jitter and lost/total
  datagrams); `-w` sets socket buffer or window size; `-C` picks congestion control on Linux; `-J` JSON. One test
  measures only that path, in that direction, with those streams.
- **nstat, /proc/net/snmp, /proc/net/netstat**: see section above.

### Cloud tools (what they prove)

- **AWS Reachability Analyzer**: configuration analysis between two resources in a VPC. When not reachable it
  reports the blocking component (security group, network ACL, route table, load balancer). It does not send
  live traffic, so a configuration "reachable" result does not prove the data plane works.
- **GCP Connectivity Tests**: configuration analysis of routes, firewall rules and forwarding. Its live data-plane
  analysis sends probes for one-time checks: Reachable at 95% or more probes delivered, Partially reachable between
  0 and 95%, Unreachable at 0%. The docs warn configuration analysis may not match the real data plane.
- **AWS VPC Flow Logs**: per-ENI records of accepted and rejected flows (`action` ACCEPT or REJECT). They show whether
  the VPC accepted or dropped a flow at the interface; they do not show the packet contents, and they are captured
  outside the traffic path, so they cannot prove the destination received it. Rejected flows in the log at the
  destination ENI mean a security group or network ACL dropped it. A flow log entry at the source only shows the
  packet left the source ENI.
- **NAT gateway**: connections idle for 350 seconds are reset with an RST (no FIN), per the AWS troubleshooting
  page. Cannot be used for IPsec (use NAT-T). Each new IPv4 address on a NAT gateway supports up to 55,000
  concurrent connections to one destination (per AWS). ErrorPortAllocation indicates port exhaustion.

### Kubernetes

- **kubectl debug**: `kubectl debug -it <pod> --image=nicolaka/netshoot --target=<container>` adds an ephemeral
  debug container that shares the pod's network namespace (the --target flag shares the process namespace of the
  named container). Ephemeral containers cannot be removed from the pod; they stop when the pod is deleted.
  `kubectl debug node/<node> -it --image=...` runs a debug pod on a node, with the host filesystem under `/host`.
- **netshoot**: a container image bundling tcpdump, tshark, mtr, nmap, dig (drill and bind-tools), iperf3,
  conntrack-tools, nftables, socat and more (list from the project README). Run it beside a workload rather than
  installing tools in the workload.

## 3. Patterns and the layered checklist

Write this down in order when a question is open-ended:

1. Name: `dig +short <name>` (resolver used? answer correct? TTL?). Check `/etc/resolv.conf` on the client.
2. Local: `ip -br addr`, `ip route get <dst>`, `ip neigh show <gw>`.
3. First hop: ping gateway; arping if ICMP is filtered.
4. Path: `mtr -r -w -c 100 -T -P <port> <dst>` or `tracepath` for MTU.
5. Port: `nc -vz <dst> <port>` or `curl -v --connect-timeout 5 telnet://...`. Read the result: timeout vs refused vs reset.
6. Application: `curl -w` timing; `openssl s_client` for TLS alerts.
7. Capture: tcpdump on client and server with a host+port filter; open in Wireshark; look for SYN with no SYN/ACK,
   retransmissions, zero window, RST, ICMP type 3 code 4.
8. Counters: `nstat`, `ip -s link`, cloud flow logs or firewall counters.

## 4. Scenario notes (short; full playbooks are in the entries)

- **Connect timeout** (SYN out, no answer): filtering or no return route. Compare SYN with a capture on both
  ends: SYN seen at destination but no SYN/ACK sent points at the destination host or its firewall. SYN never
  leaves the source points at the source route or NAT.
- **Connection refused** (RST right away): something answered on that IP and port with RST. Host is reachable;
  the service is down, bound to another address, or behind a reject rule (REJECT target sends RST or ICMP).
- **Reset after data** (established, then RST): idle timeout in a NAT or stateful firewall (350 s on AWS NAT gateway),
  application crash, TLS error. Capture and find who sends the RST and what came before it.
- **Hang after login** (SSH connects, output large command hangs): PMTUD black hole. A small command works;
  large output hangs. Test `ping -M do -s 1472`, reduce MTU or clamp MSS on the router.
- **Intermittent loss**: check `ip -s link` error counters, duplicate ACK and retransmit rates in a capture,
  and whether loss is periodic (microbursts or a flapping link) or random (congestion or bad optic).
- **Asymmetric routing**: outbound and return paths differ; a stateful firewall sees only one direction and drops
  replies. Test with `ip route get <src> from <dst>` and a capture on both sides; traceroute will show only the
  outbound leg.

## 5. Gotchas

- ICMP is not TCP. A "ping works" answer does not prove the service works, and "ping fails" does not prove the host is down.
- Loss at a middle traceroute hop is often ICMP rate limiting; loss that persists from a hop onward is real.
- `-M do` without enough room in the payload produces a local error before anything hits the wire; read the message.
- A capture on one host sees only what that host sees. Capture on both ends before concluding about the network.
- `tcpdump -i any` shows packets twice on some paths (loopback and bridged traffic); use `-i eth0` for precision.
- `nstat` deltas depend on the saved history; use `nstat -s` (noupdate) to read deltas without moving the baseline. `nstat -n` prints nothing and only updates history.
- `ss -t` filters match only the listed states; `state established` excludes SYN-SENT and TIME-WAIT.
- `dig` answers from a cache have a TTL; a name that "works from one resolver" may be a stale cache elsewhere.
- Cloud configuration analysis (Reachability Analyzer, Connectivity Tests) says what should happen, not what does.
- VPC flow logs record accept/reject at the ENI; they do not show the packet, and some AWS-managed traffic (for example
  to the Amazon DNS resolver) may not appear (AWS "Flow log limitations" page; not verified line by line in this session).
- Microbursts are invisible to 1-minute utilization averages; use per-queue drop counters or sub-second telemetry.
- Bufferbloat shows as latency rising under load, while throughput looks normal. Fix with AQM (fq_codel) on the
  bottleneck, not bigger buffers.

## 6. Sources (opened in this session unless marked)

- tcpdump man page (online): https://www.tcpdump.org/manpages/tcpdump.1.html (fetched; -nn only in full man page)
- Julia Evans, "tcpdump is amazing": https://jvns.ca/blog/2016/03/16/tcpdump-is-amazing/
- ping(8): https://man7.org/linux/man-pages/man8/ping.8.html
- ss(8): https://man7.org/linux/man-pages/man8/ss.8.html
- nstat(8): https://man7.org/linux/man-pages/man8/nstat.8.html
- ip-neighbour(8): https://man7.org/linux/man-pages/man8/ip-neighbour.8.html
- ip-route(8): https://man7.org/linux/man-pages/man8/ip-route.8.html
- arping(8): https://man7.org/linux/man-pages/man8/arping.8.html
- Cloudflare, Path MTU discovery in practice: https://blog.cloudflare.com/path-mtu-discovery-in-practice/
- Nmap book, port scanning basics: https://nmap.org/book/man-port-scanning-basics.html
- Wireshark User's Guide, TCP analysis: https://www.wireshark.org/docs/wsug_html_chunked/ChAdvTCPAnalysis.html
- nftables wiki, ruleset debug/tracing: https://wiki.nftables.org/wiki-nftables/index.php/Ruleset_debug/tracing
- Google Cloud Connectivity Tests overview: https://docs.cloud.google.com/network-intelligence-center/docs/connectivity-tests/concepts/overview
- AWS Reachability Analyzer: https://docs.aws.amazon.com/vpc/latest/reachability/what-is-reachability-analyzer.html
- AWS VPC Flow Logs: https://docs.aws.amazon.com/vpc/latest/userguide/flow-logs.html
- AWS NAT gateway troubleshooting: https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-troubleshooting.html
- Kubernetes, debug running pods: https://kubernetes.io/docs/tasks/debug/debug-application/debug-running-pod/ (fetched; the kubectl examples past the first part were not read, see doubts)
- netshoot README: https://github.com/nicolaka/netshoot
- mtr project page: https://www.bitwizard.nl/mtr/ (no option or column details there)
- BIND 9 man pages (dig): https://bind9.readthedocs.io/en/latest/manpages.html
- curl man page: https://curl.se/docs/manpage.html
- RFC 8446 (TLS 1.3), Appendix B.2 alert values: https://www.rfc-editor.org/rfc/rfc8446.html
- RFC 4987, TCP SYN flooding attacks and common mitigations: https://www.rfc-editor.org/rfc/rfc4987.html
- Bufferbloat project wiki: https://www.bufferbloat.net/projects/bloat/wiki/Introduction/
- iperf3 documentation (iperf.fr): https://iperf.fr/iperf-doc.php
- hping3 (Kali tool page): https://www.kali.org/tools/hping3/
- Search-only leads (summaries seen, page not opened): vendor blogs on traceroute ICMP rate limiting and on
  microbursts (netdata, Cisco, Kentik), and an oneuptime post on MSS clamping and MTU black holes.

## 7. Doubts and gaps

- The tcpdump `-nn` flag and `-s`/`-w` details come from the full man page knowledge; the online page fetched only
  lists `-n`. Confirm on a box with `man tcpdump`.
- The nftables trace output fields `return` and rule handles were not confirmed; the wiki page showed only
  packet, rule, verdict and policy events.
- The kubectl debug examples after the first section were not read. The `--target` and `--copy-to` syntax in the
  notes is from kubectl knowledge; check `kubectl debug --help`.
- The RFC 8446 alert list was taken from Appendix B.2 via the fetched excerpt; section 6.2 was not read directly.
- The traceroute ICMP rate-limit rule of thumb rests on vendor blog summaries from search results, not an RFC
  (RFC 1812 section 4.3.2.8 was not reachable in the fetched text).
- MSS clamping syntax (`--clamp-mss-to-pmtu`) came from a search summary of an oneuptime post, not checked against
  the iptables man page (the TCPMSS section of the extensions page was not reached).
- No primary source verified the microburst numbers (10 ms to 1 s durations); treat as vendor-stated.
- Still worth more research: ss `-ti` field reference with a real sample output; Wireshark's TLS alert display
  fields; a primary source on flow log limits for AWS DNS resolver traffic; GCP connectivity test result states
  (Ambiguous, Undetermined) beyond the overview; RFC 1812 or RFC 1122 text on ICMP rate limiting.
