# Networking 4: routing, datacenter fabrics, VPNs, firewalls, AWS networking

Study notes for the interview KB (private). Entries in `kb/entries/net-research-4.jsonl` (ids `nr4-*`).
Every claim below was checked against a source listed at the end, unless it is marked **[unverified]**.

## 1. Routing basics that interviewers assume

Routing tables and longest-prefix match (LPM):

```
dst 10.20.3.7
  10.20.0.0/16   via A   (matches)
  10.20.3.0/24   via B   (matches, longer)   <- chosen: LPM wins
  0.0.0.0/0      via C   (matches, shortest)
```

Between protocols, administrative distance (AD) decides which source wins for the same prefix (vendor values, e.g. connected 0, static 1, eBGP 20, OSPF 110 on Cisco-style defaults) **[unverified values, vendor-specific]**. LPM first, then AD, then metric inside one protocol.

## 2. BGP in depth

### 2.1 Session basics (RFC 4271)

- BGP runs over TCP port 179. Speakers exchange OPEN, KEEPALIVE, UPDATE, NOTIFICATION messages.
- Hold time: must be 0 or at least 3 seconds. Negotiated hold time is the smaller of the two configured values. KEEPALIVE interval should be at most one third of the hold time, and never more than once per second (RFC 4271 section 4.4 / timers text).
- Consequence: keepalive-only detection takes seconds. Fast fallover (tear down the eBGP session when the link goes down) and BFD (RFC 5880) are the usual fixes (RFC 7938 section 7.1).

### 2.2 eBGP vs iBGP

- eBGP: peers in different ASes. Next hop is changed to the peer's address by default on eBGP advertisement. TTL is 1 by default, so eBGP peers are usually directly connected (or multihop must be configured).
- iBGP: peers in the same AS. Routes learned via iBGP are not re-advertised to other iBGP peers (split horizon) unless the speaker is a route reflector (RFC 4456). Hence the full-mesh requirement.
- Next hop is not changed by default on iBGP, so the IGP must reach the next hop (the "next-hop-self" workaround).

### 2.3 Path attributes (what matters for selection)

| Attribute | Scope | Notes |
|---|---|---|
| NEXT_HOP | per update | must be reachable (IGP) for the route to be usable |
| AS_PATH | global | loop detection; shorter preferred |
| ORIGIN | global | IGP < EGP < incomplete (lower preferred) |
| MED | between two neighbouring ASes | lower preferred; not compared across different neighbour ASes by default |
| LOCAL_PREF | inside one AS (iBGP) | higher preferred; set on import, not sent to eBGP peers |
| COMMUNITY | tag | 32-bit values, no effect unless policy acts on them |
| ORIGINATOR_ID, CLUSTER_LIST | iBGP route reflection | loop prevention, RFC 4456 section 8 |

"Weight" exists on some vendors as a local, non-RFC attribute that is evaluated before LOCAL_PREF. **[unverified: vendor behaviour, not in RFC 4271]**.

### 2.4 Best-path selection (RFC 4271 section 9.1)

Phase 1 assigns a degree of preference from policy (LOCAL_PREF for iBGP-learned routes; policy for external routes). Phase 2 breaks ties in this order (RFC 4271 section 9.1.2.2, paraphrased from the fetched text):

1. Shortest AS_PATH (an AS_SET counts as one).
2. Lowest ORIGIN (IGP, then EGP, then incomplete).
3. Lowest MED, only among routes from the same neighbouring AS.
4. eBGP-learned preferred over iBGP-learned.
5. Lowest IGP metric to NEXT_HOP.
6. Lowest BGP Identifier (router ID). With route reflection (RFC 4456 section 9), ORIGINATOR_ID replaces the peer's ID here.
7. Shorter CLUSTER_LIST (RFC 4456 section 9, added between router-ID and peer-address steps).
8. Lowest peer address.

### 2.5 Worked example: a router picks between three paths to 10.20.0.0/16

Router R5 has three candidate paths, all LOCAL_PREF 100 (default):

```
P1  eBGP from peer A   AS_PATH 65010 65020   ORIGIN IGP  MED 0  IGP cost to NH 10
P2  eBGP from peer B   AS_PATH 65030         ORIGIN IGP  MED 0  IGP cost to NH 5
P3  iBGP from R7       AS_PATH 65040 65050   ORIGIN IGP  MED 0  IGP cost to NH 2
```

Walk-through:

1. Phase 1: all LOCAL_PREF = 100, tie. All three remain.
2. Step 1 (AS_PATH length): P1 = 2, P2 = 1, P3 = 2. Keep P2. P1 and P3 are removed.
3. Only P2 remains, so the decision ends. Result: traffic leaves via peer B.

Change one thing and the walk changes. If P1 gets LOCAL_PREF 200 on import, phase 1 keeps only P1 and the AS_PATH step never runs. If P2 also had AS_PATH 65030 65040 65050 (three hops), step 1 keeps P1 and P3, then step 2 (ORIGIN) and step 3 (MED) pass, then step 4 (eBGP over iBGP) removes P3, and P1 wins.

### 2.6 Communities

- 32-bit tag, usually written as `ASN:value` (e.g. `65000:120`). Well-known: `NO_EXPORT` (do not advertise outside the confederation or AS), `NO_ADVERTISE`, `NO_EXPORT_SUBCONFED` **[unverified: RFC 1997 not opened in this pass]**.
- Used by transit and cloud providers to let customers trigger actions (set local-pref, prepend, blackhole) without changing the ISP's config.

### 2.7 Route reflection (RFC 4456)

- Full iBGP mesh needs n(n-1)/2 sessions. A route reflector (RR) relaxes the no-re-advertise rule.
- Roles: clients (in the cluster) and non-clients. Non-clients must be fully meshed with each other and the RR; clients need not be meshed with each other.
- Reflection rules (section 6): best path from a non-client goes to all clients. Best path from a client goes to all non-clients and all other clients.
- Loop prevention: ORIGINATOR_ID (set once by the first RR, ignored if it equals own router ID) and CLUSTER_LIST (RR prepends its cluster ID, drop if already present).
- Redundant RRs in one cluster share a CLUSTER_ID (section 7).
- Deployment gotcha (section 11): RR may pick a different best path from a full mesh because MED and IGP metric are evaluated from the RR's point of view. Mitigations listed in section 11.
- Text diagram:

```
      RR1 ----- RR2          (non-clients, meshed with each other)
     /  \      /  \
   L1    L2  L3    L4        (clients of the cluster, not meshed)
```

### 2.8 BGP in the datacenter (RFC 7938)

- eBGP only, no IGP. Argued reasons: simpler, less flooding, easier to troubleshoot (section 1 and 5).
- Folded Clos (leaf-spine). Tier 1 = spine, Tier 2 = leaf (fabric), Tier 3 = ToR.
- ASN scheme (section 5.2.1): all spines share one private ASN; each leaf cluster gets its own ASN; each ToR gets its own ASN. Private range 64512-65534 gives only 1023 ASNs, so ToR ASNs are reused across clusters, requiring allowas-in on some sessions (section 5.2.2). Four-byte ASNs avoid this, if the platform supports them.
- Do not summarize server subnets on tier 2 or tier 1 devices, because one failed link then black-holes traffic (section 5.2.3).
- ECMP: path count equals the number of spine devices. Multipath across different ASNs with equal AS_PATH length works (section 6.2).
- Fast failure detection: fast fallover, or BFD (section 7.1). Static discard routes for summaries reduce micro-loops (section 7.5).

### 2.9 BFD (RFC 5880)

- Asynchronous mode: both ends send Control packets. Detection time = negotiated interval x remote Detect Mult (computed locally, not in packets) (section 6.8.4).
- States: Down, Init, Up, AdminDown. Going up needs a three-way handshake (sections 6.1-6.2).
- Packets are jittered by up to 25 percent (section 6.8.7), so the actual interval is a bit lower than the configured one.
- Single-hop BFD runs over a direct link (section 2).
- Example: interval 300 ms, detect multiplier 3 gives about 900 ms detection time.

### 2.10 Route leaks and hijacks (RFC 7908)

- Route leak (RFC 7908 section 2): announcement propagated beyond its intended scope, violating policy of sender, receiver or an AS on the path. Usually a misconfiguration.
- Six leak types (section 3): 1 hairpin with full prefix; 2 lateral ISP-ISP-ISP; 3 transit-provider prefixes leaked to a peer; 4 peer prefixes leaked to a transit provider; 5 prefix re-origination; 6 internal or more-specific prefixes leaking out.
- The RFC does not define "hijack" formally. Type 5 (re-origination) is the nearest. Hijacks: an AS announces a prefix it does not own.
- Defences: prefix filters on customer sessions, max-prefix limits, RPKI origin validation (RFC 6811), and monitoring.

### 2.11 RPKI origin validation (RFC 6811)

- Route Origin ASN = rightmost AS of the last AS_SEQUENCE in AS_PATH.
- Validation states: NotFound (no VRP covers the prefix), Valid (a VRP matches: covers prefix, length <= maxLength, same ASN), Invalid (covered but not matched).
- maxLength example: VRP 10.0.0.0/16 maxLength 24 matches 10.0.1.0/24 from the right AS, but not 10.0.1.0/25 (Invalid).
- Limits (section 6): does not validate the full AS_PATH. An attacker can prepend the legitimate origin and bypass the check (path-end forgery). Dropping Invalid routes can be a DoS vector if the VRP database is attacked. RFC calls it protection against misconfiguration more than strong security.

### 2.12 OSPF areas (RFC 2328)

- Area 0 is the backbone. All non-backbone areas attach to it (star topology, RFC 2328 section 3.2). Virtual links fix a partitioned backbone.
- ABR: attaches to several areas, runs one link-state instance per area, and summarizes into the backbone. ASBR: exchanges routes with other ASes. Backbone router: has an interface in area 0.
- Inter-area routes come from summary LSAs (section 12.4.3). Path from one area to another: intra-area to ABR, backbone, intra-area to destination (section 3.2).

### 2.13 ECMP, hashing and polarization

- ECMP: equal-cost next hops. A switch hashes flow fields (usually 5-tuple) and picks a path. Same flow stays on one path (no reordering).
- Elephant flows can dominate a single path. Uneven hashing or few flows give hot links.
- Polarization: all devices in each tier use the same hash function and the same inputs. A flow that picked path k at one tier is steered to a predictable subset at the next tier, so some links idle while others saturate. Fixes: per-device hash seed or offset, different field sets per tier, or vendor "hash shift" knobs. **[unverified: search results from Dell and Ruijie pages and an IETF draft (draft-li-rtgwg-hash-polarization-mitigation); not opened, so these are not cited.]**
- RFC 7938 section 6.3-6.4 covers weighted ECMP and consistent hashing as options.

## 3. Datacenter fabrics

### 3.1 Clos / leaf-spine

```
        [S1]   [S2]   [S3]   [S4]        spine (tier 1)
         |  \ /  |  \ /  |      |
         |   X   |   X   |      |        every leaf to every spine
         |  / \  |  / \  |      |
        [L1]    [L2]    [L3]    ...      leaf (tier 2), ToR links to servers
         |        |       |
      servers  servers  servers
```

- Any two leaves are 2 hops apart (leaf-spine-leaf), so latency is uniform.
- Capacity grows by adding spines (more ECMP paths) or leaves (more ports).
- Oversubscription = downlink capacity / uplink capacity at a leaf. Example: 48 x 25G down, 6 x 100G up = 1200 Gb/s down, 600 Gb/s up = 2:1.

### 3.2 VXLAN and EVPN (RFC 7348, RFC 7432)

- VXLAN: 24-bit VNI (16 million segments), 8-byte header, carried in UDP destination port 4789. VTEP encapsulates and decapsulates (RFC 7348 sections 4-5).
- Outer UDP source port is hashed from inner headers, which gives underlay ECMP entropy (RFC 7348 section 5).
- BUM traffic (broadcast, unknown unicast, multicast): either IP multicast per VNI or head-end (ingress) replication. RFC 7348 section 4.2-4.3 describes the multicast mode.
- VTEPs must not fragment. Path MTU must cover the encapsulation overhead (RFC 7348 section 4.3). Concrete overhead numbers are in other entries of this KB.
- EVPN (BGP control plane, RFC 7432): route type 1 Ethernet auto-discovery (fast convergence, aliasing), type 2 MAC/IP advertisement (MAC plus optional IP, with VNI labels), type 3 inclusive multicast (BUM), type 4 Ethernet segment (designated forwarder election). Type 5 IP prefix route is defined later **[unverified here]**.
- ESI: 10-octet identifier for a multihomed Ethernet segment (ESI 0 = single-homed). All-active multihoming: each PE advertises an ESI label; split horizon stops BUM loops; DF per ESI and VLAN handles flooding (RFC 7432 sections 5, 8.3, 8.5).

### 3.3 Overlay vs underlay

- Underlay: the IP fabric that carries packets between VTEPs/switches (usually eBGP or OSPF/IS-IS, ECMP).
- Overlay: the logical L2/L3 networks (VXLAN VNIs, EVPN, tenant VRFs) carried inside the underlay.
- Interview framing: underlay gives reachability and ECMP; overlay gives tenant isolation and mobility. Mismatched MTU, or underlay ECMP hashing that ignores the entropy port, are the usual overlay problems.

### 3.4 MLAG vs ESI multihoming

- MLAG: two switches present as one logical switch to a downstream server using LACP. Vendor-specific peer link and control protocol.
- ESI multihoming (EVPN-based): standards-based (RFC 7432) all-active or single-active multihoming, works across vendors. Uses BGP, not a vendor peer link.

## 4. VPNs

### 4.1 IPsec and IKE phases

- IKEv1: Phase 1 (IKE SA, main or aggressive mode) then Phase 2 (IPsec SA, quick mode). RFCs 2407-2409 (replaced).
- IKEv2 (RFC 7296): IKE_SA_INIT (algorithms, nonces, Diffie-Hellman), IKE_AUTH (identities, authentication, first CHILD_SA), then CREATE_CHILD_SA for more child SAs or rekeys, and INFORMATIONAL for notifications and liveness (sections 1.2-1.4). Default case is 4 messages.
- ESP carries the data. Traffic selectors decide which packets enter which child SA. Mismatched selectors are a common cause of "tunnel up, traffic dropped".

### 4.2 WireGuard

- Single UDP transport. Noise_IK handshake (optional pre-shared key). Fixed primitives: Curve25519, ChaCha20-Poly1305, BLAKE2s (no negotiation). Silent to unauthenticated packets, cookie reply under load (wireguard.com protocol page).
- Operational facts: `wg show` lists peers, endpoint, allowed IPs, and latest handshake. No handshake in about 2 minutes with traffic means the path or keys are wrong. **[unverified: "allowed IPs as routing/ACL" is from the WireGuard paper, not opened here.]**

### 4.3 Site-to-site vs client VPN

- Site-to-site: network-to-network. Tunnel endpoints are gateways, routes point subnets at the tunnel. Static or BGP.
- Client VPN: user device to a network. Per-user identity, split or full tunnel, DNS push.

### 4.4 AWS Site-to-Site VPN facts (AWS docs)

- Each VPN connection has two tunnels, meant for high availability, in different locations (VPN concepts page).
- IKEv2, NAT traversal, CloudWatch metrics. Routing: static routes or BGP. Custom private ASN for the Amazon side.
- Does not support Path MTU Discovery (limitations list). Recommends non-overlapping CIDRs.
- Charged per connection hour, plus data transfer out (pricing section).
- Terminates on a virtual private gateway (one VPC) or a transit gateway (many VPCs).

## 5. Firewalls and NAT

### 5.1 Stateful vs stateless

- Stateless: per-packet match, no memory. Return traffic needs its own rule. (AWS NACL is stateless.)
- Stateful: connection tracking table (conntrack). Return traffic of an allowed connection is matched by its state entry. (AWS security groups are stateful; RFC-level conntrack in Linux.)
- Stateful devices need both directions of a flow to pass through the same device.

### 5.2 nftables (wiki quick reference)

```
table ip filter {
  chain input {
    type filter hook input priority 0; policy drop;
    ct state established,related accept
    ct state invalid drop
    tcp dport 22 ct state new accept
  }
}
```

- `ct state established,related accept` is the standard return-traffic rule.
- NAT in nftables: `dnat to`, `snat to`, `masquerade` (for dynamic source address).
- Tables use `ip`, `ip6`, `inet` families. Base chains need type, hook and priority.

### 5.3 NAT types

- SNAT: rewrite source (outbound). Masquerade is SNAT with the interface address.
- DNAT: rewrite destination (inbound port forward).
- PAT (NAPT): many private addresses share one public address by port.
- NAT gateway (AWS) and Cloud NAT (GCP) are SNAT only for outbound; return traffic is allowed only for connections it initiated (AWS NAT gateway docs, Cloud NAT overview, Azure NAT Gateway overview).

### 5.4 Asymmetric routing and stateful devices

- Forward path through firewall A, return path through firewall B (or through another interface that has no conntrack entry). B sees a packet with no state, drops it (or invalid state).
- Diagnose: trace both directions, `conntrack -L` on each firewall, look for SYN-ACK arriving on an interface the flow did not leave.
- Fixes: symmetric routing (same device for both directions), or cluster sync of conntrack, or make the appliance mode / ingress-egress pinning explicit (AWS TGW appliance mode addresses the same problem across AZs).

## 6. AWS networking

### 6.1 VPC building blocks

- Subnets are AZ-scoped. Route table per subnet. `local` route covers the VPC CIDR.
- Internet gateway: needs a public IPv4 or IPv6 address on the instance and a route 0.0.0.0/0 to the IGW.
- NAT gateway: public (in public subnet, with Elastic IP, route to IGW) or private (routes to TGW/VGW; no EIP; not reachable from outside).
- Egress-only internet gateway: IPv6 outbound only (AWS NAT doc).

### 6.2 Security groups vs NACLs

- SG: allow rules only, stateful, attached to ENI/instance, no deny. Default outbound is allow-all on creation. Can reference another SG (same VPC, peered VPC, TGW) for inbound rules. Stale references get marked when the peer SG or peering is deleted (SG docs).
- NACL: stateless, numbered rules 1-32766, evaluated lowest first, first match wins, attached to subnet. Default NACL allows all. Custom NACL denies all until rules are added. Must allow ephemeral return ports explicitly (NACL docs: AWS suggests 1024-65535).
- NACLs do not filter DNS to AmazonProvidedDNS (VPC+2), DHCP, instance metadata, or Time Sync traffic (NACL docs). Security groups also do not filter DNS to the Route 53 Resolver (SG docs).

Commands:
```
aws ec2 describe-network-acls --network-acl-ids acl-xxxx
aws ec2 describe-security-groups --group-ids sg-xxxx
aws ec2 describe-route-tables --route-table-ids rtb-xxxx
```

### 6.3 VPC peering

- One-to-one, non-transitive. A-B and A-C do not give B-C (VPC peering docs).
- No overlapping IPv4 or IPv6 CIDRs, even if only non-overlapping blocks are used (invalid peering doc).
- Both sides need route table entries; SG rules must allow it. Peer SG referencing works in the same Region.
- Edge-to-edge is not supported: peer cannot use this VPC's IGW, NAT, VPN, Direct Connect, or S3 gateway endpoint.
- DNS: peer's public hostname resolves to public IP unless DNS resolution across the peering is enabled. Cannot query the peer's Amazon DNS server directly (peering docs).
- Quotas on active and pending peerings per VPC. Peering request expires after 7 days in pending-acceptance.

### 6.4 Transit Gateway

- Hub: each VPC attaches with one subnet per AZ. Traffic only enters/exits through attachment subnets in that AZ. An AZ without an attachment cannot reach the TGW (TGW VPC attachment docs).
- Route tables on the TGW (associations and propagations): not verified in this pass, check TGW route table docs before quoting detail.
- Does not route between VPCs with identical or overlapping CIDRs; the new VPC's routes are not propagated in that case.
- Does not support DNS resolution for private hosted zone names across attachments (use Resolver).
- Appliance mode: keeps one AZ for a flow through a stateful inspection VPC. Needs route propagation to determine AZ (TGW docs appliance mode section).
- Security group referencing works across TGW attachments if enabled on both the TGW and the attachment. Inbound rules only. Not across TGW peering, not for PrivateLink endpoints.

### 6.5 NAT gateway cost and placement

- Charged per hour per gateway, plus per GB processed (the pricing example in us-east-2 lists $0.045/hour and $0.045/GB) **[verify current pricing]**.
- Data processed through NAT is charged in addition to standard data transfer out to the internet ($0.09/GB in the same example).
- A common cost trap: S3 or DynamoDB traffic routed through a NAT gateway. Gateway endpoints for S3 and DynamoDB avoid the NAT data charge **[unverified here, general AWS knowledge, verify before using as fact]**.
- One NAT gateway per AZ avoids cross-AZ charges and AZ dependency (design practice, NAT docs).
- Connections must start from inside the VPC (NAT doc considerations).
- Regional NAT gateways exist for automatic multi-AZ expansion (NAT doc topic list, not read in detail).

### 6.6 PrivateLink and endpoints

- PrivateLink: private connectivity to a service via interface VPC endpoint (ENIs with private IPs in your subnets). No IGW, NAT, VPN, DX, or public IP needed.
- Gateway endpoints (S3, DynamoDB) are route table entries, not ENIs **[unverified here]**.
- Endpoints can be reached from peered VPCs and TGW-attached VPCs since they are private IPs (general routing; verify for your case).

### 6.7 Route 53 Resolver (VPC Resolver)

- Each VPC has a resolver at VPC+2 (e.g. 10.0.0.2 for a 10.0.0.0/16 VPC). Answers private hosted zones and EC2 names.
- Inbound endpoints: on-premises queries into AWS over VPN or DX.
- Outbound endpoints + forwarding rules: VPC queries to on-premises resolvers.
- Resolver rules can be shared across accounts (Resolver overview).

### 6.8 Flow logs

- Capture per network interface (ENI), per 5-tuple flow, within an aggregation interval. Default maximum 10 minutes, optional 1 minute (more records, higher cost). Nitro instances are 1 minute or less.
- Delivery: about 5 minutes to CloudWatch Logs, about 10 minutes to S3, best effort.
- Fields: `action` ACCEPT or REJECT (REJECT by SG, NACL, or closed connection), `log-status` OK / NODATA / SKIPDATA, `flow-direction`, `tcp-flags`, `pkt-srcaddr`/`pkt-dstaddr` (original addresses through NAT), `traffic-path` values, `interface-type`.
- Flow logs are not real-time and not a packet capture.

### 6.9 Placement groups

- Cluster: packs instances in one AZ for low latency (HPC, tight node-to-node). Partition: logical partitions on separate hardware (Kafka, Cassandra, Hadoop style). Spread: small group on distinct hardware to limit correlated failure. Precision time: hardware with direct time source access (placement groups doc).
- No charge for the group. Cannot merge groups. Instance is in one group at a time.

### 6.10 Cross-AZ data transfer

- Cross-AZ traffic is charged per GB in each direction. The AWS VPC pricing page example lists $0.01/GB in both directions for cross-AZ VPC peering **[verify the EC2 cross-AZ rate on the EC2 pricing page]**.
- Same-AZ private traffic is free; design for AZ-local paths where latency and cost matter.

### 6.11 IPv6 on AWS

- IPv6 VPC CIDR is assigned by AWS (a /56) **[unverified here]**.
- Site-to-Site VPN: IPv6 on tunnels supported on TGW/Cloud WAN, not on virtual private gateway (VPN docs).
- Outbound-only IPv6: egress-only internet gateway (NAT doc). DNS64 + NAT64 let IPv6-only workloads reach IPv4 destinations; NAT gateway docs describe the mechanism.

## 7. Cloud equivalents

- GCP Cloud NAT: regional, software-defined (no gateway VMs), serves VMs with no external IPv4, auto or manual NAT IP allocation, outbound and response only (Cloud NAT overview).
- Azure NAT Gateway: attach to subnets, no route table changes; Standard is zonal, StandardV2 zone-redundant; up to 16 public IPs per gateway; TCP idle timeout default 4 minutes, up to 120; takes precedence over load balancer outbound rules and instance public IPs (Azure NAT overview). StandardV2 requires StandardV2 public IPs.

## 8. Network observability

- NetFlow v9 (RFC 3954): template-based export of flow records over UDP. Collector must have the template before data records decode. Flow concept is generic, the exporter chooses the key.
- sFlow (RFC 3176): packet sampling (1 in N) plus counter sampling, sent by the agent in the switch or router over UDP to a collector (port 6343). Sampled, not complete. Estimate totals with the sampling rate.
- Rule of thumb: NetFlow/IPFIX is flow records (exact per flow, costlier to export); sFlow is samples (cheap, statistical, good for heavy links and DDoS top-talkers).
- Cloud equivalent: VPC flow logs (per ENI, aggregated, delayed).

## 9. Troubleshooting playbooks (interview scripts)

### 9.1 BGP session flaps
1. Check `show bgp summary` for state and uptime; check last reset reason (hold timer expired, notification code, peer closed).
2. Hold timer expiry: loss or delay on the link, or CPU starvation. Look at interface errors and drops.
3. Check MTU or ICMP issues if the flap follows large UPDATE messages (BGP messages can be larger than path MTU).
4. Enable BFD or fast fallover so link failures are detected in less than hold time. Do not just raise hold time.
5. Look for a route flood (max-prefix limit hit) or a flapping prefix causing UPDATE churn.

Commands (FRR-style, where available):
```
vtysh -c 'show bgp summary'
vtysh -c 'show bfd peers'
journalctl -u frr --since '1 hour ago'
tcpdump -ni eth0 'tcp port 179'
```

### 9.2 Asymmetric routing breaks a stateful firewall
1. Confirm which device sees SYN but not the SYN-ACK (or the reverse).
2. Trace both directions (`traceroute` both ways, route tables both sides).
3. On each firewall: `conntrack -L` for the flow; state `INVALID` or missing entry.
4. Fix routing so one device carries both directions, or use appliance mode / symmetric hashing.

### 9.3 VPC peering works one way
1. Check route tables on both sides (peering needs entries on both VPCs).
2. Check SGs and NACLs on both sides; NACL ephemeral ports are the usual one-way failure.
3. Check for overlapping CIDRs (peering would not exist) and for a second route in the path (e.g., a more specific route to a TGW or NAT).
4. Check the reverse direction with flow logs: REJECT on the return path.

### 9.4 Traffic through the NAT gateway is expensive
1. Look at NAT gateway CloudWatch BytesOutToDestination and the cost breakdown.
2. Identify the destinations: S3, DynamoDB, container registries, package mirrors.
3. Add gateway endpoints (S3, DynamoDB) and interface endpoints where it fits, or move chatty traffic to a same-AZ path.
4. Check cross-AZ traffic: one NAT per AZ removes cross-AZ NAT traffic.

## 10. Interview questions (for the KB)

- Walk me through BGP best-path selection. Which attribute do you check first and why?
- Why does eBGP in a Clos use private ASNs per ToR, and what breaks when you summarize server subnets?
- What does BFD fix that BGP keepalives do not?
- What is a route leak, and how does RPKI help? What does RPKI not stop?
- How do you choose between a transit gateway and VPC peering?
- A VPC peering works in one direction only. What do you check?
- Your NAT gateway bill is high. What do you do?
- Stateful vs stateless firewall: when does asymmetric routing break one?
- Design a multi-account AWS network with shared egress and inspection.
- What is VXLAN doing in a leaf-spine fabric, and where does the entropy for ECMP come from?

## 11. Gotchas

- BGP timer: hold time minimum 3 seconds, keepalive one third. Lowering timers too far causes flaps under load.
- LOCAL_PREF is not sent to eBGP peers (it stays inside the AS); MED is not compared across different neighbour ASes by default.
- Route reflectors can pick different best paths than full mesh (RFC 4456 section 11).
- AWS NACL denies return traffic on ephemeral ports unless you add them.
- AWS SG referencing does not work across PrivateLink endpoints or TGW peering.
- AWS TGW does not route overlapping CIDRs; attachments of overlapping VPCs silently miss propagation.
- Flow logs are delayed (minutes), not packet captures.
- Site-to-site VPN has no PMTUD; large packets can disappear.
- Stateful firewall plus asymmetric routing: looks like random resets.

## 12. Sources opened

- https://www.rfc-editor.org/rfc/rfc7938 (BGP in the datacenter; sections 1, 3.2, 5, 6, 7)
- https://www.rfc-editor.org/rfc/rfc4271 (BGP-4; section 4.4 timers, section 9.1 decision process)
- https://www.rfc-editor.org/rfc/rfc4456 (route reflection)
- https://www.rfc-editor.org/rfc/rfc5880 (BFD)
- https://www.rfc-editor.org/rfc/rfc7908 (route leak types)
- https://www.rfc-editor.org/rfc/rfc6811 (BGP prefix origin validation)
- https://www.rfc-editor.org/rfc/rfc2328 (OSPF)
- https://www.rfc-editor.org/rfc/rfc7348 (VXLAN)
- https://www.rfc-editor.org/rfc/rfc7432 (BGP EVPN, types 1-4, ESI, DF)
- https://www.rfc-editor.org/rfc/rfc7296 (IKEv2)
- https://www.rfc-editor.org/rfc/rfc3176 (sFlow)
- https://www.rfc-editor.org/rfc/rfc3954 (NetFlow v9)
- https://www.wireguard.com/protocol/ (WireGuard protocol page)
- https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html
- https://docs.aws.amazon.com/vpc/latest/userguide/vpc-network-acls.html
- https://docs.aws.amazon.com/vpc/latest/peering/invalid-peering-configurations.html
- https://docs.aws.amazon.com/vpc/latest/tgw/tgw-vpc-attachments.html
- https://docs.aws.amazon.com/vpc/latest/userguide/vpc-nat-gateway.html
- https://docs.aws.amazon.com/vpc/latest/userguide/flow-logs.html
- https://docs.aws.amazon.com/vpc/latest/userguide/flow-log-records.html
- https://docs.aws.amazon.com/vpn/latest/s2svpn/VPC_VPN.html
- https://docs.aws.amazon.com/vpc/latest/privatelink/what-is-privatelink.html
- https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/resolver.html
- https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/placement-groups.html
- https://aws.amazon.com/vpc/pricing/ (NAT gateway and cross-AZ examples; verify current rates)
- https://docs.cloud.google.com/nat/docs/overview (Cloud NAT; redirected from cloud.google.com)
- https://learn.microsoft.com/en-us/azure/nat-gateway/nat-overview
- https://wiki.nftables.org/wiki-nftables/index.php/Quick_reference-nftables_in_10_minutes

Not opened, do not cite as sources: vendor pages for ECMP polarization (Dell, Ruijie), the IETF polarization draft (404 on mirror), nftables stateful-modules page (404).

## 13. Doubts

- Vendor-specific defaults (BGP admin distance, weight, default hold time 90s on many platforms, ECMP hashing details) are not from the RFCs. Treat as "check your platform".
- Communities well-known values (NO_EXPORT etc.) from RFC 1997, not opened.
- Gateway endpoints for S3/DynamoDB free of NAT data charges: general AWS knowledge, not opened in this pass.
- EC2 cross-AZ rate ($0.01/GB each way): seen only as a VPC peering example on the pricing page.
- NAT gateway port allocation limits and bandwidth figures: not confirmed (I left them out).
- Placement group spread limits (7 per AZ): not confirmed in the fetched text; left out.
- TGW route table association and propagation semantics: not read in detail.
- The AWS NACL page was read, but the "first match" rule was checked only on the fetched page text (it is in the doc).

## 14. Gaps worth more research

- AWS Direct Connect (virtual interfaces, LAG, BGP community tagging, MACsec), not researched.
- AWS Network Firewall and Gateway Load Balancer inspection patterns.
- GCP VPC peering / Shared VPC / Cloud Router, Azure Virtual WAN and Hub-spoke; only NAT was covered.
- ECMP polarization with a vendor doc that loads (the search leads are listed above).
- SNMP vs gRPC/gNMI streaming telemetry, with a source.
- BGP graceful restart, add-path, and max-prefix defaults.
- IS-IS vs OSPF tradeoffs in DC underlays (not covered).
- AWS ENI/ENA limits and placement of ENIs for NAT and firewall appliances.
