# Networking 2: transport layer (TCP, UDP, QUIC, MPTCP)

Study notes for the interview KB. Dense on purpose. Numbers come from the sources in the last section;
anything from memory and not checked against a source is marked **(unverified)**.

## 1. TCP on the wire

### 1.1 Three-way handshake and teardown

```
Client                           Server (listen)
  | ---- SYN  seq=x  (MSS, WS, SACK-permitted, TS) ----> |  SYN_RECV, entry in SYN queue
  | <--- SYN+ACK seq=y ack=x+1 (same options)  ---------- |  SYN-ACK retransmitted on timeout
  | ---- ACK  ack=y+1 ------------------------------->   |  moved to accept queue
  ESTABLISHED                                      ESTABLISHED (sits in accept queue until accept())
```

- SYN and FIN each consume one sequence number. Data bytes consume their length.
- Options negotiated only on SYN: window scale (RFC 7323: "sent only in a <SYN> segment", shift limited to 14,
  so max window 2^30 = 1 GiB). Ignored on non-SYN segments.
- Active close: FIN -> ACK -> FIN -> ACK. The side that closes first enters TIME_WAIT.
- Simultaneous close: both enter CLOSING briefly, then TIME_WAIT.

### 1.2 TIME_WAIT

- RFC 9293 says an active closer MUST linger in TIME-WAIT for 2 x MSL, with the MSL taken as 2 minutes in that spec
  (so 4 minutes on paper). Purpose: the peer must receive the final ACK, and delayed segments from the old
  connection must not hit a new one with the same 4-tuple.
- **Linux hardcodes TIME_WAIT to 60 seconds** (`TCP_TIMEWAIT_LEN`), per Vincent Bernat's article. Quote this
  gap if asked about the RFC value.
- A TIME_WAIT socket holds the 4-tuple (src ip, src port, dst ip, dst port). For outbound connections the
  holder is the client, so the limit is the ephemeral port range, not the server.
- Arithmetic (Bernat's example): ~30,000 usable ports / 60 s = about 500 new connections per second to ONE
  destination ip:port before `connect()` fails with EADDRNOTAVAIL. This box's range is 32768-60999
  (28,232 ports), so the ceiling is about 470/s to one destination.
- `net.ipv4.tcp_tw_reuse`: kernel docs values are 0 off, 1 global, **2 loopback only** (the default; this box is 2).
  Reuse needs TCP timestamps. Only applies to outgoing connections. Bernat calls it "almost-safe" on clients and
  useless for incoming connections.
- `net.ipv4.tcp_tw_recycle`: removed in Linux 4.12. It relied on timestamps, which breaks behind NAT (hosts
  sharing one apparent timestamp clock get silently dropped). Linux 4.10 randomized timestamp offsets per
  connection, which broke it. Do not recommend it.
- `net.ipv4.tcp_max_tw_buckets`: system-wide cap. Excess TIME_WAIT sockets are destroyed immediately and a
  warning is logged. This is a damage limit, not a fix: the early close drops the TIME_WAIT protection.
- Fixes in order of value: keep connections alive (pooling, HTTP keep-alive, long-lived sessions); more
  quadruplets (more source IPs, wider `ip_local_port_range`, more server ports); make the server not be the
  one closing first (protocol design); `tcp_tw_reuse` on clients only.
- `SO_LINGER` with zero timeout sends RST and skips TIME_WAIT, discarding unsent data. Bernat says it suits
  some proxies (HAProxy, Nginx) when the protocol allows it. Do not use it blindly.

### 1.3 Sequence numbers, ACKs, window

- `seq` = first byte of this segment. `ack` = next byte expected (cumulative). `ack` acknowledges everything
  below it, nothing more.
- Receive window (`rwnd`) advertised in every ACK. Flow control: sender keeps `bytes in flight <= min(rwnd, cwnd)`.
- Zero window: receiver advertises rwnd=0 because the app is not reading. Sender sends zero-window probes
  (persist timer). Wireshark marks `tcp.analysis.zero_window` and `zero_window_probe`. A `window_update` segment
  reopens it. A stuck app, not the network, usually causes this.
- Silly window syndrome is avoided by the receiver not advertising tiny windows, and the sender not sending
  tiny segments (Nagle).

### 1.4 Bandwidth-delay product and window math

Rule: to fill a link, bytes in flight must be at least BDP = bandwidth x RTT.

Worked examples:

- 1 Gbit/s x 100 ms = 1e9 bit/s x 0.1 s = 1e8 bit = **12.5 MB** in flight needed.
- 10 Gbit/s x 50 ms = 62.5 MB.
- Without window scaling, max window is 65,535 bytes. Throughput = window / RTT.
  65,535 B / 0.1 s = 655 KB/s = **about 5.2 Mbit/s** on a 100 ms path, however fast the link is.
- Window scale needed for a 12.5 MB window: 12.5e6 / 65,535 = 190.7, so shift >= 8 (2^8 = 256, 65,535 x 256 = 16.8 MB).
- Socket buffers must hold at least BDP. Linux autotunes `tcp_rmem` / `tcp_wmem` up to their max.
  Box values on this host: `tcp_rmem` 4096 131072 6291456, `tcp_wmem` 4096 16384 4194304.
  A 4 MB send max caps throughput at 4 MB / 0.1 s = 40 MB/s (320 Mbit/s) at 100 ms RTT.

### 1.5 Slow start, congestion avoidance, loss

- RFC 5681: slow start grows cwnd by about 1 SMSS per ACK of new data, so cwnd roughly doubles per RTT.
  Congestion avoidance grows about 1 SMSS per RTT.
- Initial window (RFC 5681): 4 x SMSS (small MSS), 3 x, or 2 x as MSS grows. Modern kernels use IW10 (RFC 6928,
  **unverified here**).
- Reaching 1000 segments from IW10: about log2(100) = 7 RTTs of slow start. At 100 ms RTT that is ~0.7 s, so
  short transfers never reach full speed. This is why small HTTP responses on high-RTT links are slow.
- Loss signal, two kinds:
  - 3 dup ACKs: fast retransmit and fast recovery. ssthresh = max(FlightSize/2, 2 SMSS); cwnd = ssthresh + 3 SMSS,
    then inflate per dup ACK and deflate to ssthresh on new ACK (RFC 5681).
  - RTO timeout: ssthresh = max(FlightSize/2, 2 SMSS); cwnd = 1 SMSS (loss window); slow start again. Much
    harsher than fast recovery.
- `tcp_slow_start_after_idle` = 1 (box default is on per kernel docs): cwnd resets after idle longer than RTO.
  Bad for bursty long-lived connections. A common tuning target.

### 1.6 RTO and RTT estimation (RFC 6298)

- First sample R: SRTT = R, RTTVAR = R/2. Then RTO = SRTT + max(G, 4 x RTTVAR).
- Later samples: RTTVAR = 0.75 RTTVAR + 0.25 |SRTT - R'|; SRTT = 0.875 SRTT + 0.125 R'. (Update RTTVAR first.)
- RFC 6298 initial RTO 1 s; RTO below 1 s rounded up to 1 s (RFC "SHOULD"). Max RTO at least 60 s if capped.
- Backoff: double RTO on each timeout (mandatory).
- Karn's rule: no RTT samples from retransmitted segments unless timestamps identify which copy was acked.
  RFC 7323 RTTM rule: TSecr may update RTT only when the segment advances; overestimate RTT after loss rather
  than underestimate (RFC 7323 section 4.3 case B).
- Linux uses a 200 ms minimum RTO (TCP_RTO_MIN) rather than RFC 6298's 1 s **(unverified, from memory)**.
  Read `rto:` in `ss -ti` as the live value.

### 1.7 SACK and loss recovery

- SACK (`tcp_sack` = 1 on this box) lets the receiver report out-of-order blocks. Sender only resends holes.
- RFC 6675 IsLost(): a segment is lost when DupThresh (3) SACKed segments sit above it, or more than
  2 x SMSS bytes above it are SACKed.
- Pipe estimate counts un-SACKed, not-yet-lost bytes plus retransmitted bytes. Retransmitted bytes are counted
  once in pipe and once more if still considered lost, so the estimate is conservative.
- D-SACK reports duplicate receipts, letting the sender detect spurious retransmits.
- RFC 9002 (QUIC) uses the same packet threshold of 3 (kPacketThreshold) and time threshold of 9/8 RTT.

### 1.8 Delayed ACK and Nagle

- Delayed ACK: receiver may delay an ACK up to 500 ms (RFC 1122 MUST not exceed 0.5 s). Typical implementations
  use shorter timers. Rule: ACK at least every second full-sized segment in a bulk stream.
- Nagle (RFC 9293 section 3.7.4): if unacknowledged data exists, buffer small writes until a full segment or
  the outstanding data is ACKed. Application can disable on a connection (TCP_NODELAY).
- **Write-write-read stall:** sender writes two small pieces (Nagle holds the second), receiver waits to ACK
  (delayed ACK). Both wait until the delayed-ACK timer fires. Wikipedia describes this; the number of ms
  varies by OS and was not confirmed here.
- Fixes: TCP_NODELAY on the sender; or write in one syscall; TCP_QUICKACK on Linux disables delayed ACK but is
  not permanent (kernel behaviour resets it).
- Linux `TCP_CORK` / `tcp_autocorking` (1 on this box): coalesces small writes. Do not combine casually with NODELAY.

### 1.9 Connection setup under load: SYN queue, accept queue, SYN cookies

- Two queues per listener (Cloudflare article):
  - SYN queue (half-open, SYN_RECV): stores SYN+SYN-ACK state.
  - Accept queue: fully established, waiting for `accept()`.
- `listen(backlog)`: on Linux, backlog limits the accept queue (listen(2): "now it specifies the queue length
  for completely established sockets waiting to be accepted, instead of the number of incomplete connection
  requests"). Capped silently by `net.core.somaxconn` (4096 default on 5.4+ per kernel docs; this box 4096).
- Accept queue full: kernel drops incoming SYN and ACK packets aimed at the SYN queue, increments ListenOverflows
  and ListenDrops (Cloudflare). The client retransmits. `tcp_abort_on_overflow` = 0 (default) keeps this
  "push back"; = 1 sends RST, which clients see as connection reset.
- SYN cookies (`tcp_syncookies` = 1, box default): when SYN queue overflows, server replies SYN-ACK statelessly.
  The 32-bit sequence number encodes: 6 bits of time, 2 bits MSS index (4 values), 24 bits hash of
  (ip, port, t). Only a valid returning ACK creates state.
- Cookies lose TCP options: window scale, SACK, ECN are not recoverable from the cookie. Except via timestamps
  (26-bit timestamp, bits for ECN, SACK, window scale) if TCP timestamps are on. Cloudflare disables timestamps.
- With cookies on, TCP_SAVED_SYN, TCP_DEFER_ACCEPT and TCP_FASTOPEN do not work (Cloudflare).
- `tcp_max_syn_backlog`: kernel docs say it caps SYN_RECV per listener and is **ignored when syncookies are on**.
  Cloudflare says it "no longer" controls the SYN-queue cap. The two sources disagree on the detail; do not
  quote a precise rule without checking the current kernel source. (Doubt noted.)
- `tcp_synack_retries` (default 5, about 63 s final timeout): SYN-ACK retransmits for half-open connections.
  Lower it to free SYN_RECV state faster, at the cost of dropping slow clients.

### 1.10 Keepalive, RST, half-open

- TCP keepalive is off unless the app sets SO_KEEPALIVE. Defaults: idle 2 hours, probe interval 75 s,
  9 probes (kernel docs). Tune per socket with TCP_KEEPIDLE/TCP_KEEPINTVL/TCP_KEEPCNT.
- Half-open (RFC 9293 section 3.5.1): one peer has closed or aborted without the other knowing (crash, reboot,
  NAT timeout). Keepalive or an app heartbeat is the only way to detect it when idle.
- RST rules (RFC 9293 section 3.5.3): in SYN-SENT, RST acceptable if ACK acknowledges our SYN; in other states
  an RST with an in-window sequence number aborts the connection and moves to CLOSED.
- Common RST causes: connection to a closed port (SYN answered with RST); app closed socket with unread data
  (receiver sends RST); accept-queue overflow with tcp_abort_on_overflow=1; firewall or conntrack state loss
  (asymmetric routing, timeouts) sending RST on mid-stream packets; SO_LINGER zero.

### 1.11 Ports and source port exhaustion

- Client ephemeral range (`ip_local_port_range`): 32768-60999 default, 28,232 ports on this box.
- Vanilla `connect()` reserves a 4-tuple; the same source port can serve different destinations. Limit bites
  only per destination (Cloudflare).
- Bind-before-connect with `bind(ip, 0)` reserves a port for every connection and causes EADDRINUSE on
  exhaustion. IP_BIND_ADDRESS_NO_PORT (Linux 4.2+) delays the choice to connect() (Cloudflare recommends).
- Diagnostics: `ss -s` (counts), `ss -tan state time-wait | wc -l`, `ss -tan 'dst <ip>'` to see one target.

### 1.12 Head-of-line blocking

- TCP delivers a byte stream in order. One lost segment blocks delivery of all later bytes, even on other
  logical streams (for example HTTP/2 multiplexed over one TCP connection). This is transport HOL blocking.
- QUIC (RFC 9000): each stream delivers independently, with "no guarantees about order of delivery with regard to
  bytes on other streams" (RFC 9114 section 6). A lost packet only stalls its own stream(s).
- HTTP/2 over TCP: "a lost or reordered packet causes all active transactions to experience a stall"
  (RFC 9114 section 1.1, describing HTTP/2).

## 2. Congestion control

| Algorithm | Signal | Behaviour | Where it fits |
|---|---|---|---|
| Reno (RFC 5681) | loss | AIMD: +1 MSS/RTT, halve on loss | baseline, slow to fill high BDP |
| CUBIC (RFC 9438) | loss | cubic function of time since last loss, beta 0.7 | Linux default (`cubic` on this box), RFC states it is default in Linux, Windows, Apple |
| BBR (IETF draft, v1/v2) | bottleneck bandwidth and min RTT model | pacing + estimate of BDP, loss only tuned | long fat pipes, bufferbloat, lossy paths; v2 reacts to loss |

- CUBIC: W_cubic(t) = C (t - K)^3 + W_max, C = 0.4, beta = 0.7, K = cube root of ((W_max - cwnd)/C).
  Concave region approaching W_max, then convex probing. TCP-friendly region keeps it at least Reno-like.
- Fast convergence: lower W_max when cwnd is below previous max so new flows get bandwidth sooner. RFC says
  disable with a single flow.
- BBR: estimates max delivery rate (windowed max over ~2 probe cycles) and min RTT (10 s window). Sets pacing rate
  and cwnd from BDP. States STARTUP, DRAIN, PROBE_BW, PROBE_RTT (lowers in-flight to ~half BDP, about 200 ms
  every ~5 s per draft). Not loss-agnostic in v2: uses loss-threshold 2 percent and beta 0.7 for bounds.
- Startup pacing gain: draft text gives 4 ln 2 ~ 2.77 (v2); v1 materials quote 2/ln 2 ~ 2.89 **(version-dependent,
  do not quote the exact figure)**.
- Choose: default CUBIC for general servers; BBR for long-RTT or lossy paths (WAN, satellite, CDN egress),
  check fairness with CUBIC neighbours and test on the real path. Per-socket: `ss -ti` shows `cong_alg`.
  Switch with `sysctl net.ipv4.tcp_congestion_control=bbr` (needs `tcp_bbr` module). Affects new connections.
- Bufferbloat: deep queues inflate RTT without loss. CUBIC fills buffers; BBR limits queue. Fix queue with
  fq/fq_codel or pacing.

## 3. Reading the wire: tcpdump, Wireshark, ss

### 3.1 Commands

```
tcpdump -ni eth0 'tcp and host 10.0.0.5 and port 443' -w cap.pcap
tcpdump -nni any 'tcp[tcpflags] & (tcp-rst) != 0'          # all RST
tcpdump -nni any 'tcp[tcpflags] & tcp-syn != 0 and tcp[tcpflags] & tcp-ack == 0'  # SYNs only
ss -tan state time-wait | wc -l
ss -ti state established '( dport = :443 )'
ss -s
nstat -az TcpExtListenOverflows TcpExtListenDrops TcpExtTCPSynRetrans TcpRetransSegs
netstat -s | grep -i -E 'retrans|listen|overflow'     # older equivalent
sysctl net.ipv4.tcp_congestion_control
```

- `nstat` reads /proc/net/netstat and snmp; these counters tell you if the kernel dropped at the accept queue
  (ListenOverflows, ListenDrops) or retransmitted (TcpRetransSegs).

### 3.2 Wireshark analysis flags

- `tcp.analysis.retransmission`: resent after timer expiry. `fast_retransmission`: resent after dup ACKs.
- `tcp.analysis.duplicate_ack`: same ACK number repeated.
- `tcp.analysis.zero_window`, `zero_window_probe`, `window_update`: receiver buffer full.
- `tcp.analysis.out_of_order` and "previous segment lost": gap in sequence.
- `tcp.analysis.keep_alive`: keepalive probe.
- Caveat: analysis is inferred from one capture point. Retransmission flags can be false if the capture is
  on the sender side and loss happened downstream (you see the retransmission but not the drop). Capture on
  both ends when you can.

### 3.3 ss -ti fields (observed on this box)

Sample from this host (established connection, trimmed):
`cubic wscale:13,7 rto:224 rtt:22.075/20.423 ato:40 mss:1388 pmtu:1500 cwnd:10 bytes_sent:11668 bytes_acked:11669 ... segs_out:343 ... send 5.03Mbps lastsnd:13760 ... pacing_rate 10.1Mbps delivery_rate 4Mbps delivered:40 app_limited busy:788ms rcv_rtt:7.413 rcv_space:108600 minrtt:5.519 snd_wnd:131072 rcv_wnd:751104`

- `rto` ms, `rtt:srtt/rttvar` ms, `cwnd` in segments, `ssthresh` (absent when not set).
- `bytes_sent` / `bytes_acked` / `bytes_received`, `segs_out` / `data_segs_out`.
- `pacing_rate` vs `delivery_rate`: pacing_rate is what the CC intends; delivery_rate is measured.
- `app_limited`: sender had nothing to send, so estimates are not meaningful.
- `busy:` time the socket had data outstanding.
- `retrans:x/y`, `lost:`, `unacked`, `sacked`, `reordering`, `minrtt` also appear on recent iproute2 output;
  the man page version checked here does not document them, so verify on the target host.
- Man page documents: rto, rtt, cwnd, ssthresh, bytes_acked, bytes_received, segs_out, rcv_space, send,
  pacing_rate, plus `ts`, `sack`, `ecn`, `fastopen`, `cong_alg`, `wscale`, `backoff`, `ato`, `mss`, `pmtu`.

### 3.4 Sysctl quick reference (kernel docs; this box value in brackets)

- `tcp_syncookies` 1 [1]; `tcp_max_syn_backlog`: SYN_RECV cap; `somaxconn` 4096 on 5.4+ [4096].
- `tcp_tw_reuse` 2 [2 loopback only]; `tcp_fin_timeout` 60 s [60]; `ip_local_port_range` 32768 60999 [same].
- `tcp_keepalive_time` 7200 s; `tcp_keepalive_intvl` 75 s; `tcp_keepalive_probes` 9.
- `tcp_rmem` min/default/max; `tcp_wmem` min/default/max; `tcp_moderate_rcvbuf` 1.
- `tcp_window_scaling` 1; `tcp_sack` 1 [1]; `tcp_timestamps` 1 [1].
- `tcp_retries1` 3; `tcp_retries2` 15 (about 924 s lower bound before killing a live connection).
- `tcp_syn_retries` 6 (about 131 s); `tcp_synack_retries` 5 (about 63 s).
- `tcp_slow_start_after_idle` 1; `tcp_notsent_lowat` UINT_MAX (limits unsent bytes in write queue).
- `tcp_abort_on_overflow` 0 [0]; `tcp_autocorking` 1; `tcp_early_retrans` 3 (tail loss probe on).
- `tcp_congestion_control`: default "cubic" here; available "reno cubic" [reno cubic].

## 4. UDP

- Connectionless, 8-byte header (src port, dst port, length, checksum). No retransmit, no order, no congestion
  control (the app must add it). Datagram boundaries preserved.
- Use cases: DNS, DHCP, VoIP/video, games, QUIC (inside UDP), VXLAN/Geneve.
- Gotchas: fragmentation of large UDP datagrams drops everything if a fragment is lost; PMTUD black holes
  (ICMP filtered) break UDP silently; conntrack timeouts for UDP are short, so long-lived UDP flows need
  keepalive; `SO_RCVBUF` drops show in `/proc/net/snmp` as `RcvbufErrors`.

## 5. QUIC and HTTP/3

- QUIC runs over UDP, with TLS 1.3 integrated in the transport handshake. New connection: 1 RTT (TLS 1.3 handshake
  in the same flight); resumption can send 0-RTT data (replayable, only for idempotent requests).
- Packet numbers never repeat within a packet number space (RFC 9002). A retransmitted frame goes in a new
  packet, so ACKs are unambiguous, which removes the Karn ambiguity TCP has to work around.
- Streams are independent: loss on one stream does not stall others (RFC 9000; RFC 9114 section 2).
- Connection IDs decouple the connection from the 4-tuple: connection migration when a client moves Wi-Fi to
  cellular (RFC 9000). Only clients migrate in v1 (RFC 9000).
- Loss detection: packet threshold 3, time threshold 9/8 RTT, PTO (probe timeout) that does not reduce cwnd
  (RFC 9002 section 6.2 and 4.7). Reference congestion control similar to NewReno; implementations often use CUBIC
  or BBR.
- HTTP/3 (RFC 9114): GOAWAY starts graceful shutdown, stops new requests. QPACK replaces HPACK because HPACK
  assumes in-order delivery, which QUIC does not guarantee.
- Costs: UDP is often rate-limited or blocked in corporate networks; middleboxes cannot see into it so
  troubleshooting needs qlog or TLS keylog; userspace implementation costs more CPU than the kernel TCP stack
  (UDP GSO and sendmmsg mitigate this).
- Fallback: browsers try HTTP/3, fall back to HTTP/2 over TCP.

## 6. MPTCP (RFC 8684)

- Multiple subflows (TCP connections) over different paths, presented to the app as one bytestream.
- MP_CAPABLE on first SYN exchanges 64-bit keys; token = truncated SHA-256 of the key identifies the connection.
  Missing MP_CAPABLE in SYN/ACK or third ACK -> plain TCP.
- MP_JOIN adds subflows with an HMAC-SHA256 handshake, plus Address IDs (survive NAT rewrite).
- DSS option maps subflow sequence ranges to a 64-bit data sequence number; Data ACK is connection-level.
- Falls back to TCP when middleboxes strip options or checksum/mapping fails.
- Use cases: phones moving between networks, bonded paths, datacenter multipath. Linux has MPTCP upstream
  (`ip mptcp` for endpoints; check `sysctl net.mptcp.enabled` on your kernel **(unverified on this box)**).

## 7. Worked troubleshooting paths

### 7.1 Many connections in TIME_WAIT on a client
1. `ss -tan state time-wait | awk '{print $5}' | sort | uniq -c | sort -rn | head`: which destination?
2. Count vs ports: 28k ports / 60 s = ~470 new connections per second to one destination.
3. Is the app opening a new connection per request? Fix pooling/keep-alive first.
4. Only then: widen the port range, add source IPs, and set `tcp_tw_reuse` to 1 on the client (default 2 is loopback only; needs timestamps).
5. Not `tcp_tw_recycle`.

### 7.2 Throughput low on a high-latency link
1. Compute BDP. Compare with socket buffer max (`tcp_rmem`/`tcp_wmem`, `ss -ti` rcv_space/snd_wnd).
2. Check for window limit (`rwnd_limited` in newer ss) or sndbuf_limited.
3. Check loss/retrans counters (`nstat TcpRetransSegs`), SACK on, timestamps on.
4. Check cwnd after idle (`tcp_slow_start_after_idle`), and small-object slow start.
5. Consider BBR on a lossy WAN path, or parallel connections, after measurement.

### 7.3 Connection resets under load
1. Who sends the RST? tcpdump on both ends; check source IP and TTL.
2. Accept-queue overflow with tcp_abort_on_overflow=1, or backend closed with unread data.
3. Firewall/NAT/conntrack timeouts on idle flows (RST mid-stream after idle): compare idle timeout to keepalive.
4. Proxy idle timeout shorter than backend keep-alive timeout (classic 502/RST).

### 7.4 Accept queue overflows
1. `nstat -az TcpExtListenOverflows TcpExtListenDrops` rising?
2. `ss -lnt` Recv-Q on the LISTEN row shows accept-queue length; Send-Q shows backlog.
3. App not calling accept fast enough, or event loop blocked. Increase backlog (and somaxconn) as a buffer,
   but the real fix is app capacity.

## 8. Interview answers in brief

- Why is TCP flow control and congestion control separate? Flow control protects the receiver (rwnd); congestion
  control protects the network (cwnd). Sender uses min of both.
- Why does a second connection fail faster than the first on a busy host? Ports, accept queue, file descriptors.
- Why use QUIC? Independent streams, 1 RTT handshake, migration, user-space evolution. Trade-offs: CPU, UDP blocking.

## Sources

Opened and used:

- https://docs.kernel.org/networking/ip-sysctl.html (tcp_* sysctl defaults and wording)
- https://www.rfc-editor.org/rfc/rfc9293.txt (TIME-WAIT, Nagle, RST, half-open; partial read, first 100k chars)
- https://www.rfc-editor.org/rfc/rfc6298.txt (RTO algorithm)
- https://www.rfc-editor.org/rfc/rfc5681.txt (slow start, congestion avoidance, fast retransmit/recovery, RTO response)
- https://www.rfc-editor.org/rfc/rfc6675.txt (SACK loss recovery, IsLost, pipe)
- https://www.rfc-editor.org/rfc/rfc9438.txt (CUBIC)
- https://datatracker.ietf.org/doc/html/draft-cardwell-iccrg-bbr-congestion-control (BBR; fetched text is the BBRv2 draft)
- https://www.rfc-editor.org/rfc/rfc7323.txt (window scale, timestamps, RTTM, PAWS)
- https://www.rfc-editor.org/rfc/rfc9000.txt (QUIC; partial read)
- https://www.rfc-editor.org/rfc/rfc9002.txt (QUIC loss detection, PTO)
- https://www.rfc-editor.org/rfc/rfc9114.txt (HTTP/3 HOL, GOAWAY, QPACK; partial read)
- https://www.rfc-editor.org/rfc/rfc8684.txt (MPTCP handshake, DSS; partial read)
- https://man7.org/linux/man-pages/man2/listen.2.html (backlog semantics on Linux)
- https://man7.org/linux/man-pages/man8/ss.8.html (ss -ti fields, filters)
- https://wiki.wireshark.org/TCP_Analyze_Sequence_Numbers (analysis flags)
- https://blog.cloudflare.com/syn-packet-handling-in-the-wild/ (SYN/accept queue, SYN cookies, ListenDrops)
- https://blog.cloudflare.com/how-to-stop-running-out-of-ephemeral-ports-and-start-to-love-long-lived-connections/ (ephemeral port limits, IP_BIND_ADDRESS_NO_PORT)
- https://vincent.bernat.ch/en/blog/2014-tcp-time-wait-state-linux (TIME_WAIT 60 s, tcp_tw_reuse, tcp_tw_recycle removal)
- https://en.wikipedia.org/wiki/TCP_delayed_acknowledgment (delayed ACK, Nagle interaction, TCP_QUICKACK)

Seen in search results only (not opened): RFC 1122 4.2.3.2 wording via secondary copies (delay under 0.5 s,
ACK every second full-sized segment).

Local checks on this host (read-only): `uname -r` 6.12.107, sysctl values listed above, `ss -s`, `ss -ti`.

## Doubts and gaps

- BBR startup gain: version-dependent figures, avoid exact claims.
- tcp_max_syn_backlog semantics conflict between kernel doc and Cloudflare. Check kernel source before asserting.
- Nagle/delayed-ACK stall duration (commonly quoted as ~40 ms): not verified.
- Linux RTO minimum 200 ms and IW10 (RFC 6928): from memory, not opened.
- Mathis formula (throughput ~ MSS/RTT x 1.22/sqrt(p)): from memory, not opened. Worth verifying in
  Mathis et al. 1997 before quoting.
- ss -ti `retrans`, `lost`, `unacked`, `sacked`: seen in output on this box's iproute2, not in the man page
  checked. Verify with `man ss` on target hosts.
- Gap: Linux TCP stack internals (tcp_v4_rcv path, SKB, pacing via fq), TCP Fast Open RFC 7413, ECN RFC 3168,
  PRR (RFC 6937), TLP details, zero-copy receive, MPTCP sysctl names, and actual BBR/CUBIC benchmarks on
  lossy links. Consider a second round after the KB entries are reviewed.
