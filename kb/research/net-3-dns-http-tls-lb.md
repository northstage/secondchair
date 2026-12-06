# Networking 3: DNS, HTTP, TLS, load balancing and edge traffic

Study notes for the interview KB (topic `networking`, and `security` for PKI/TLS items). Entries that
came from this batch use the id prefix `nr3-` in `kb/entries/net-research-3.jsonl`. Facts below were
checked against the sources at the end; anything not checked is marked **(unverified)**.

## 1. DNS

### 1.1 Resolution path (recap, depth here)

```
app -> libc (getaddrinfo) -> nsswitch.conf order (files, dns) -> /etc/hosts
    -> stub resolver (systemd-resolved 127.0.0.53, or nscd) -> recursive resolver (ISP, 1.1.1.1, VPC .2)
          cache hit? return (TTL counting down)
          miss: iterate  . -> .com (NS referral) -> example.com authoritative NS -> answer
    <- answer + TTL, cached by every layer that honours it
```

- **Recursive resolver**: does the walking, caches answers, serves many clients.
- **Authoritative server**: owns the zone, answers only for it, sets `AA` bit, does not recurse for others.
- Glibc defaults: `timeout:5`, `attempts:2` (man resolv.conf). A dead first nameserver costs up to 5 s per
  attempt before the next is tried. Total time is not bounded by `timeout` alone.

### 1.2 Negative caching (RFC 2308)

- NXDOMAIN (name does not exist): cached per `<QNAME, QCLASS>`, so every type of that name is covered.
- NODATA (name exists, no record of that type, RCODE NOERROR, empty answer): cached per `<QNAME, QTYPE, QCLASS>`.
- Negative TTL = min(SOA record TTL, SOA MINIMUM field). Resolvers must not use it once it reaches zero.
- Consequence: creating a record that you looked up a minute ago can still fail for the negative TTL
  (often the SOA minimum). Lower SOA minimum before a planned change if the zone is busy.
- RFC 2308 section 5 suggests a resolver-side cap of one to three hours as a sane default; values over a
  day have been problematic (as stated in the RFC).

### 1.3 Record types (short reference)

| Type | Meaning | Interview hook |
|---|---|---|
| A / AAAA | IPv4 / IPv6 address | Happy Eyeballs tries both families |
| CNAME | alias to another name | cannot coexist with other data at the same name, so not at the zone apex |
| NS | delegated name servers | glue records needed when the NS name is inside the zone |
| SOA | zone start of authority: serial, refresh, retry, expire, minimum | minimum drives negative caching |
| MX | mail exchangers with preference | |
| TXT | free text: SPF, DKIM, domain verification | |
| SRV | `_service._proto` with priority, weight, port, target | used by some service discovery and XMPP/SIP |
| ALIAS / ANAME | provider-side apex alias (not an RFC type) | resolves at the provider; check vendor semantics |

### 1.4 EDNS(0) and truncation (RFC 6891)

- Classic UDP DNS is limited to 512 octets. Bigger answers set the TC bit and the client retries over TCP.
- EDNS adds an OPT pseudo-record (type 41) that advertises the requestor's UDP payload size; only one OPT is allowed.
- RFC 6891 suggests choosing between 1280 and 1410 bytes over Ethernet as reasonable, and says a
  4096 starting point is a good compromise; large sizes risk fragmentation, and some devices drop fragments.
- A middlebox that forces 512 bytes breaks DNSSEC and large answers, which shows up as "only some answers fail".

### 1.5 Resolver configuration and ndots

`/etc/resolv.conf` (man 5 resolv.conf):

- `search` domains are appended to names; `ndots:n` (default 1) is the dot threshold. A name with fewer than
  n dots is tried against every search suffix first, then as absolute. Names with >= n dots go absolute first.
- `timeout:n` default 5 seconds, capped at 30; `attempts:n` default 2, capped at 5.
- `rotate` spreads queries across nameservers; `single-request` serialises A and AAAA (for broken appliances);
  `use-vc` forces TCP.
- Kubernetes pods get `ndots:5` and search domains `<ns>.svc.cluster.local svc.cluster.local cluster.local`
  (Kubernetes DNS docs). So `api.example.com` (2 dots) makes several NXDOMAIN lookups before the real one.
  Mitigations: trailing dot in the name, or lower `ndots` in pod `dnsConfig`, or NodeLocal DNSCache to absorb the load.

```
# Show what a pod sends for an external name (needs a pod with nslookup/dig)
kubectl exec -it <pod> -- cat /etc/resolv.conf
kubectl exec -it <pod> -- sh -c 'nslookup api.example.com'
```

### 1.6 Troubleshooting with dig

- `dig example.com A +noall +answer` shows the answer and TTL only.
- `dig +trace example.com` walks root -> TLD -> authoritative; shows exactly which hop is wrong or slow.
- `dig +norec @<authoritative-ns> example.com A` checks the authoritative answer without a cache in the way.
- `dig -x 192.0.2.10 +short` for a PTR (reverse) lookup.
- `dig +tcp` forces TCP to test whether large answers or a firewall on UDP 53 is the issue.
- `resolvectl query api.example.com` and `resolvectl statistics` on systemd hosts show the stub's view.
- `getent hosts api.example.com` tests the libc path (nsswitch, /etc/hosts) the application really uses.

Bisect order for "DNS is slow or failing": app libc path -> stub resolver -> recursive resolver (cache hit?) ->
authoritative (`dig +trace`). Also check the number of queries per request (ndots, AAAA on IPv4-only hosts).

### 1.7 DNS failover pitfalls

- A TTL is a maximum promise, not a guarantee. Clients that cache beyond it keep old IPs.
- **JVM**: `networkaddress.cache.ttl` in `java.security` is "forever" when a security manager is installed,
  and implementation-defined otherwise; `networkaddress.cache.negative.ttl` defaults to 10 s (Oracle net properties doc).
  The JDK does not re-resolve a connection that is already open.
- **Long-lived connections never re-resolve**: keep-alive pools, gRPC channels and WebSockets keep the old backend.
  Use max connection age or connection draining to force movement.
- **Health-checked DNS failover**: Route 53 failover uses health checks; with alias records and "evaluate
  target health" the failover is decided from target-group health. Known ALB behaviour: the DNS answer can
  stay in client caches for the record TTL (60 s on the ALB DNS failover page).
- Active-active vs active-passive: in active-passive, all healthy primaries must fail before secondaries are
  used. With weighted records, zero-weight records serve only when all non-zero records are unhealthy.

### 1.8 DNS over TLS and HTTPS

- DoT (RFC 7858): TCP port 853 by default; Opportunistic profile (privacy if possible) and Out-of-Band
  Key-Pinned profile (strict, SPKI pins; mismatch is fatal); clients should reuse one TCP connection and pipeline.
- DoH (RFC 8484): each query is an HTTP exchange; servers must support GET (base64url `dns` parameter, no padding)
  and POST; media type `application/dns-message`; clients SHOULD send DNS ID 0 so HTTP caches can cache the answer.
- Firewall impact: DoT is easy to block by port 853; DoH hides in port 443, which is harder to police.

### 1.9 DNS records for LB and global traffic

- Anycast DNS (root servers, big resolvers) answers from the nearest announcing site (BGP) with one IP.
- GeoDNS returns different A records by client location; caches blur the location, and TTL bounds how fast it changes.
- Global Accelerator and Google Global Anycast LB give one IP that routes at the edge, so DNS does not need to change on failover.

## 2. HTTP

### 2.1 Versions in one table

| | HTTP/1.1 | HTTP/2 (RFC 9113) | HTTP/3 (RFC 9114, over QUIC) |
|---|---|---|---|
| Transport | TCP | TCP + TLS (ALPN h2) | QUIC over UDP (ALPN h3) |
| Concurrency | one request per connection at a time, many connections | many streams per connection | many streams per connection |
| Head-of-line blocking | per connection | TCP loss stalls all streams | per stream; loss stalls only its stream |
| Headers | text | HPACK | QPACK |
| Flow control | none (TCP only) | per stream and per connection, 65,535 initial window | per stream and connection (QUIC) |
| Discovery | direct | ALPN or upgrade | `Alt-Svc: h3=":443"` then QUIC attempt; fall back to TCP if UDP blocked |

- HTTP/2 flow control: only DATA frames consume the window; a receiver that stops reading or sends too little
  WINDOW_UPDATE stalls a stream. A GOAWAY carries Last-Stream-ID: streams above it were not processed and can be retried.
- HTTP/2 behind ALB: the ALB sends GOAWAY and closes a connection after 10,000 requests on it, and allows at most
  128 streams per client HTTP/2 connection (ALB troubleshooting and target-group docs).

### 2.2 Keep-alive and the 502 mismatch

```
client --(keep-alive 60s)--> ALB --(idle timeout 60s)--> target app (keepalive 5s)
                                        ^ app closes idle socket at 5 s; ALB still reuses it
                                        -> ALB sends request on a closed socket -> 502
```

- AWS: a 502 happens when the target closes the connection with RST or FIN while the LB has a request out,
  and the doc says to check that the target keep-alive is shorter than the LB idle timeout. The fix is to make
  the app keep-alive longer than the LB idle timeout.
- Node.js: `server.keepAliveTimeout` controls idle sockets on the server side; the default and load balancer
  note were not retrieved **(unverified)**; set it explicitly above the LB idle timeout.
- Nginx upstream keepalive needs `proxy_http_version 1.1` and an empty `Connection` header, else upstream connections close each time.

### 2.3 Status codes from a load balancer (AWS ALB troubleshooting)

- **502 Bad Gateway**: target sent TCP RST/FIN mid-request, unexpected response or malformed headers, SSL handshake
  error to target, response header over 32 KB, deregistration delay expired while a request was in flight, Lambda error.
- **503 Service Unavailable**: no registered targets, or all in unused state; with target optimizer, rejected for no ready capacity.
- **504 Gateway Timeout**: no connection to target within 10 s; target did not respond before the idle timeout;
  NACL blocks return ports 1024-65535; Content-Length larger than body sent; SSL handshake timeout (10 s).
- **460**: client closed before the LB idle timeout; client timeout is probably shorter than the LB idle timeout.
- **463**: X-Forwarded-For has more than 30 addresses.
- Nginx: a 502 or 504 from upstream is counted as a failure only if listed in `proxy_next_upstream`.

### 2.4 Retries and timeouts (nginx and AWS)

- nginx `proxy_next_upstream` default: `error timeout`. POST, PATCH, LOCK are not retried after the request was
  sent unless `non_idempotent` is set. `proxy_read_timeout` default 60 s, applied between reads, not to the whole response.
- Retry amplification: five layers each retrying three times gives 3^5 = 243 times the load at the bottom
  (AWS Builders Library). Retry at one layer for cheap operations; use a retry budget (token bucket) across the fleet.
- Set a timeout on every remote call. Pick the timeout from the downstream p99.9 for a 0.1% false-timeout rate (AWS example).
- Retry only transient failures, not client errors. Retries need idempotency; add idempotency keys for creates.
- Exponential backoff with jitter spreads retries in time; a cap alone keeps clients synchronised.

### 2.5 Caching headers (RFC 9111)

- Freshness: `s-maxage` (shared caches) > `max-age` > `Expires - Date`. `max-age` overrides `Expires`.
- `no-store`: do not store at all. `no-cache`: store, but revalidate every time (ETag or Last-Modified).
- `must-revalidate`: never serve stale without origin validation; when disconnected respond with 504.
- Cache key is at least method + target URI. `Vary: Accept-Encoding` adds request headers to the key. `Vary: *` never matches.
- Heuristic freshness applies only when no explicit expiry is present; the RFC suggests a fraction of the time
  since Last-Modified (10 % typical).
- `stale-while-revalidate` is not in RFC 9111; it comes from the separate RFC 5861 extension **(RFC 5861 not opened)**.

### 2.6 Forwarded client identity

- `X-Forwarded-For` (de facto) and `Forwarded` (RFC 7239: `for=`, `proto=`, `host=`, `by=`) carry the client
  address through proxies.
- RFC 7239 section 8.1: the header cannot be relied on; any node on the path can change it. Trust only the
  hop you control, by appending or overwriting at the edge and ignoring what clients sent.
- Preferred when the client IP must not be spoofable at L4: PROXY protocol v2 with a trust list (HAProxy spec).
  PROXY protocol: v1 is a text line `PROXY TCP4 src dst sport dport` terminated by CRLF; v2 has a 12-byte binary
  signature, command LOCAL (health checks, use real endpoints) or PROXY (relayed client).
- The receiver must accept PROXY headers only from configured senders, or an attacker spoofs the address.

## 3. TLS

### 3.1 Handshake and versions

- TLS 1.3 (RFC 8446): one round trip for a full handshake; 0-RTT resumption sends early data in the first flight.
  RFC 8446 section 2.3: 0-RTT has no replay protection across connections, so it must carry only safe requests.
- TLS 1.2: two round trips for a full handshake (general knowledge, not in the fetched pages) **(unverified against RFC 5246 text)**.
- SNI (RFC 6066 section 3): client sends a host_name; server may choose the certificate from it; SNI must be an FQDN,
  not an IP. A server must not resume a session under a different name.
- ALPN (RFC 7301, referenced by RFC 9114): client offers `h2`, `http/1.1`, or `h3` (QUIC); server picks one.

```
openssl s_client -connect example.com:443 -servername example.com -alpn h2,http/1.1 </dev/null
openssl s_client -connect example.com:443 -servername example.com -tls1_2 </dev/null
```

### 3.2 Chains, expiry and rotation

- Server sends its leaf and the intermediate(s); the root is in the client trust store. A missing intermediate
  breaks clients that do not fetch it (some mobile and Java stacks) while browsers may still work.
- CA/Browser Forum Baseline Requirements (SC-081): maximum subscriber certificate validity is 200 days from
  15 March 2026, 100 days from 15 March 2027, 47 days from 15 March 2029. Rotation must be automated.
- Expiry incidents: the leaf expires, or an intermediate expires, or a cert on an internal mTLS path is never
  probed by the external monitor.

### 3.3 OCSP and stapling

- Revocation check: OCSP is an online query for one certificate's status. Stapling (RFC 6066 section 8,
  `status_request`) lets the server attach a fresh signed OCSP response in the handshake, so the client does not query the CA.
- Client that requested OCSP must abort on a bad response (`bad_certificate_status_response`, fatal).
- Let's Encrypt announced the end of OCSP: CRL URLs added before 7 May 2025, OCSP URLs dropped on 7 May 2025,
  OCSP responders turned off 6 August 2025 (letsencrypt.org blog, 5 December 2024). Stapling of LE certs
  therefore no longer works; CRLs and short lifetimes replace it.
- Check: `openssl s_client -connect host:443 -servername host -status </dev/null` prints "OCSP response" lines when stapled.

### 3.4 mTLS

- Server sends a CertificateRequest; the client sends a certificate and proves possession of the key.
- Operational problems: trust bundle rotation (overlap old and new CA), short-lived client certs issued by a
  mesh or SPIFFE-style identity, and clients that cannot present certs at all (health checks, browsers).

## 4. Load balancing and proxies

### 4.1 L4 vs L7 and what gRPC breaks

- L4 balances TCP connections. One HTTP/2 or gRPC connection carries many RPCs, so all of them land on one
  backend (gRPC blog). Fix: L7 proxy that balances streams, or client-side balancing with a resolver.
- Client-side balancing: client knows backends and picks per RPC; no extra hop; the client must be trusted.
- ALB gRPC support: target group protocol version GRPC requires HTTPS listener and specific paths.

### 4.2 Algorithms

- Round robin: CPU can differ 2x between least and most loaded tasks (Google SRE "Load Balancing in the Datacenter").
- Least-loaded: can sinkhole to a fast-failing task unless recent errors count as active requests.
- Weighted round robin with reported utilisation: the SRE book reports a sharp drop in CPU spread after switching.
- Least request with power of two choices: Envoy samples N = 2 hosts by default and picks the one with fewer active requests.
- nginx: `least_conn`, `ip_hash` (first three IPv4 octets as key; `down` keeps the mapping), `hash $key consistent` (ketama).
- Envoy ring hash and Maglev: consistent hashing; Maglev uses table size 65537, faster lookups, more key moves on membership change.
- Subsetting: each client keeps 20-100 backends; random 30 % subsets left backends 63 %-121 % of average load;
  deterministic subsetting gives near-equal connection counts.

### 4.3 Health checks and outliers

- AWS target health: the health check host header is the target IP (plus port if not 80/443); the check user agent
  is ELB-HealthChecker/2.0; a target page must return the success code (default 200).
- Unhealthy reasons to remember: HTTP response mismatch, request timed out (SG/NACL, CPU), FailedHealthChecks.
- Lame duck (SRE book): a task keeps serving but tells clients to stop sending new requests; shutdown waits
  10 to 150 seconds for active work to finish.
- Envoy outlier detection (passive): ejection after consecutive 5xx or consecutive 502/503/504; ejection limited
  by `max_ejection_percent`; ejection time grows with each consecutive ejection up to `max_ejection_time`.
  Active health checks ask; outlier detection watches real traffic.
- Panic threshold (Envoy): when many hosts are unhealthy, route to all hosts. Default not verified **(unverified)**.

### 4.4 Draining, sticky sessions, fail-open

- AWS deregistration delay: default 300 s, range 0-3600; target is `draining` while in-flight requests finish.
- Slow start: 30-900 s ramp for new targets (default off).
- Stickiness: `lb_cookie` default duration 1 day; `app_cookie` must not use `AWSALB*` names.
- Unhealthy-state routing: when healthy targets fall below a threshold, send traffic to all targets, including unhealthy ones
  (fail open). DNS failover removes a zone from DNS when healthy targets fall below a threshold.

### 4.5 Reverse proxies and gateways

- Terminate TLS at the edge, re-encrypt to backends if the backend is untrusted (ALB re-encryption, nginx `proxy_ssl`).
- API gateway vs reverse proxy: gateway adds auth, quotas, transformation and developer portal concerns;
  reverse proxy adds routing and TLS. A gateway is often the rate limiter.

### 4.6 WebSockets

- RFC 6455 handshake: GET with `Upgrade: websocket`, `Connection: Upgrade`, `Sec-WebSocket-Key` (16-byte nonce,
  base64), `Sec-WebSocket-Version: 13`; server answers 101 and `Sec-WebSocket-Accept` =
  base64(SHA-1(key + GUID `258EAFA5-E914-47DA-95CA-C5AB0DC85B11`)). Example from the RFC: key
  `dGhlIHNhbXBsZSBub25jZQ==` gives `s3pPLMBiTxaQ9kYGzzhZRbK+xOo=`.
- Clients must mask frames; servers must not. Proxies that do not forward Upgrade break the handshake.
- Behind a load balancer: idle timeout closes quiet sockets, so send ping frames; sticky routing may be needed for
  stateful sockets; draining closes them, so reconnect logic must exist.

## 5. Edge: CDN, anycast, rate limits, DDoS

- Anycast: one IP announced from many sites via BGP; traffic goes to the nearest site by routing. TCP sessions
  can move if routing changes, so long-lived flows need care.
- Google Global external ALB: global anycast IP, Premium tier only (docs.cloud.google.com).
- Cloudflare rate limiting: periods 10, 60, 120, 300, 600, 3600 s (plan dependent); mitigation timeout 0 means
  throttle only the excess; characteristics `ip.src` or a header value; `Header` counting separates missing and
  empty headers. The counting algorithm was not found in the fetched text **(unverified: fixed vs sliding window)**.
- Rate limit key choice: per IP punishes NAT users; per API key is fairer; use both tiers.
- Edge DDoS: absorb volumetric attacks at the anycast edge, filter by rate and rule, then protect origins
  with allow-lists so the origin never sees the rest.

## 6. Interview design templates

Global load balancing for a web API:
1. Clarify: traffic split, RPO/RTO, session state, latency targets, which regions must survive.
2. Entry: anycast edge (global LB or CDN) terminates TLS; DNS only for names and a fallback.
3. Regional: L7 LB per region, health-checked targets, draining, slow start, outlier ejection.
4. Failover: region health from edge, drain then shift; keep DNS TTL low but expect client caches to ignore it.
5. Trade-offs: sticky vs stateless, cost of cross-region egress, cert and key distribution per region.

## 7. Troubleshooting order (general)

1. Scope: which users, which region, which path, since when (deploy? cert? DNS change?).
2. Name: `dig` / `getent`; compare resolvers and TTL.
3. Connect: `curl -w` timings (`time_namelookup`, `time_connect`, `time_appconnect`, `time_starttransfer`).
4. TLS: `openssl s_client` chain, expiry, SNI, ALPN.
5. Proxy: LB access logs and status codes; target health; keep-alive vs idle timeout.
6. Backend: app logs, resource limits, connection counts (`ss -s`, `ss -tan state established`).

Commands:

```
curl -s -o /dev/null -w 'dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}\n' https://example.com/
ss -s
ss -tan state established '( dport = :443 )' | wc -l
tcpdump -nn -i any port 53
aws elbv2 describe-target-health --target-group-arn <arn>
aws elbv2 describe-target-group-attributes --target-group-arn <arn>
haproxy -c -f /etc/haproxy/haproxy.cfg
nginx -t && nginx -s reload
```

## 8. Doubts and gaps

- Nginx upstream `keepalive` default: the page text is contradictory between the default line and the
  "enabled by default" note, so no default is stated in entries.
- Java DNS cache when no security manager is installed: the default is implementation-specific (not quantified).
- Node.js keep-alive defaults and the load balancer note were not retrieved (page truncated).
- GCP connection draining default and session affinity options: not in the fetched portion.
- Envoy panic threshold default (50 % is commonly quoted): not verified.
- Cloudflare counting algorithm (fixed vs sliding window): not verified.
- AWS ALB default idle timeout (60 s): not in the fetched text; entries avoid quoting it.
- TLS 1.2 round-trip count and RFC 8446 section 4.4.2 chain rules: only partially read.
- Gaps worth more research: QUIC connection migration and 0-RTT retry rules in RFC 9114 section 4.1.1
  (partly read); RFC 8470 (early data); RFC 5861 (stale-while-revalidate); RFC 6585 (429) not opened;
  Google SRE "Addressing Cascading Failures" and "Handling Overload"; Envoy circuit breaking page; Kubernetes
  `dnsConfig` section (truncated in fetch); ALB and NLB draining and idle timeout pages; Let's Encrypt
  OCSP retirement page (search result only, not opened).

## Sources (opened in this session)

- https://www.rfc-editor.org/rfc/rfc2308
- https://man7.org/linux/man-pages/man5/resolv.conf.5.html
- https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/ (partial)
- https://www.rfc-editor.org/rfc/rfc6891
- https://www.rfc-editor.org/rfc/rfc7858
- https://www.rfc-editor.org/rfc/rfc8484
- https://bind9.readthedocs.io/en/latest/manpages.html (dig options)
- https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/net/doc-files/net-properties.html
- https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/dns-failover-types.html
- https://www.rfc-editor.org/rfc/rfc9113
- https://www.rfc-editor.org/rfc/rfc9114
- https://www.rfc-editor.org/rfc/rfc9111
- https://www.rfc-editor.org/rfc/rfc6455
- https://www.rfc-editor.org/rfc/rfc7239
- https://www.rfc-editor.org/rfc/rfc8446 (partial)
- https://www.rfc-editor.org/rfc/rfc6066
- https://www.haproxy.org/download/2.8/doc/proxy-protocol.txt
- https://nginx.org/en/docs/http/ngx_http_upstream_module.html
- https://nginx.org/en/docs/http/ngx_http_proxy_module.html
- https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-troubleshooting.html
- https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html
- https://builder.aws.com/content/3EumjoZascWd1oZiEgL8ORlv3qE/timeouts-retries-and-backoff-with-jitter (AWS Builders Library, reached via redirect from the aws.amazon.com URL)
- https://sre.google/sre-book/load-balancing-datacenter/
- https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier
- https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/load_balancers
- https://grpc.io/blog/grpc-load-balancing/
- https://docs.cloud.google.com/load-balancing/docs/https (partial)
- https://letsencrypt.org/2024/12/05/ending-ocsp/
- https://cabforum.org/working-groups/server/baseline-requirements/requirements/
- https://developers.cloudflare.com/waf/rate-limiting-rules/parameters/
- https://nodejs.org/api/http.html (partial, no values used)
