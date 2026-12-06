# Net-5: Kubernetes and container networking (study notes)

Private interview KB research. Status of claims: items marked [verified] were read in a fetched primary
source during this session; [secondary] came from a search snippet or blog; [memory] is standard
background that was NOT re-checked this session and should be verified before it is said in an interview.

## 1. Linux building blocks (what everything else is made of)

- **Network namespace (netns):** isolated copy of network stack (interfaces, routes, iptables tables, conntrack
  view is per netns). A pod is a netns shared by its containers, which is why containers in one pod talk over
  localhost. [verified: k8s services-networking page says "A pod has its own private network namespace which is
  shared by all of the containers within the pod"]
- **veth pair:** virtual cable with two ends, one in pod netns (eth0), one in host netns (vethXXXX) attached to a
  bridge or routed. [memory]
- **Bridge (cni0, docker0, Linux bridge):** L2 switch in the host; pods on one node share an L2 segment. [memory]
- **Routing:** per-node routes to other nodes' pod CIDRs (routed CNIs, BGP) or an overlay device (flannel.1,
  vxlan.calico, cilium_vxlan). `ip route`, `ip rule` for policy routing. [memory]
- **netfilter hooks:** PREROUTING -> (routing decision) -> INPUT | FORWARD -> POSTROUTING; locally generated
  packets go through OUTPUT. nat table does DNAT in PREROUTING/OUTPUT and SNAT/MASQUERADE in POSTROUTING.
  [memory]
- **iptables vs nftables:** same netfilter hooks; iptables is the legacy rule language, nftables is the newer
  replacement with sets/maps. [memory]
- **conntrack:** per-flow state table used by NAT and stateful filtering. Every NAT'd flow has an entry; the
  reply path is reversed by conntrack, not by routing. Limit `nf_conntrack_max`; buckets default to memory/16384
  bounded to [1024, 262144]; established TCP timeout default 432000 s (5 days). Entries are stored once per
  direction. [verified: kernel.org nf_conntrack-sysctl page]
- **IPVS:** kernel L4 load balancer (ip_vs) with hash tables and multiple schedulers (rr, lc, sh, ...); kube-proxy
  ipvs mode uses it, with iptables still used for some masquerade/filter work. [memory]
- **eBPF / XDP / tc:** eBPF programs run at hooks: XDP (earliest, at the NIC driver, fastest drop/redirect),
  tc (traffic control ingress/egress, after skb allocation), cgroup/socket hooks (connect(), sendmsg; used by
  Cilium socket-LB to do service translation before packets exist). [memory; Cilium doc confirms socket LB uses
  eBPF cgroup hooks and XDP acceleration for NodePort]

## 2. Docker networking modes

- **bridge (default):** docker0 created at daemon start; containers get IPs on it; NAT for outbound via
  MASQUERADE; published ports via DNAT in the DOCKER chain. On the default bridge, containers reach each other
  by IP only. [verified: docs.docker.com/engine/network]
- **user-defined bridge:** adds name resolution. Containers use Docker's embedded DNS at 127.0.0.11, which
  forwards external names to the host's resolvers. [verified: docs.docker.com/engine/network]
- **host:** no netns isolation; container uses host stack. [verified]
- **none:** only loopback. [verified]
- **overlay:** multi-host, for Swarm. [verified: "Swarm Overlay networks"]
- **macvlan / ipvlan:** containers appear as devices on the physical LAN (macvlan) or share the host MAC
  (ipvlan). [verified]
- `-p 8080:80` publishes via DNAT; it is reachable from outside the host only with published ports. [verified]

## 3. Kubernetes network model (the contract)

- Every pod gets its own cluster-wide IP. All pods can reach all pods, on the same node or not, without NAT.
  Agents on a node (kubelet, system daemons) can reach all pods on that node. [verified: k8s services-networking
  page quote "Pods can communicate with each other directly, without the use of proxies or address translation"]
- Four problems the model covers: container-to-container (localhost), pod-to-pod (pod network), pod-to-service
  (Service API + kube-proxy or replacement), external-to-service (Gateway API / Ingress / LoadBalancer).
  [verified]
- NetworkPolicy is implemented by the CNI. A NetworkPolicy object with no enforcing CNI has no effect. [verified]
- hostNetwork pods use the node IP and node netns. [memory]

## 4. Service data path: the packet walk, iptables mode

Scenario: pod A (10.244.1.5, node1) calls `payments:80`, ClusterIP 10.96.40.12, backends on node1 and node2.

1. Lookup. CoreDNS returns 10.96.40.12 (A record). Pod sends TCP SYN to 10.96.40.12:80.
2. Pod netns to host. Packet leaves pod eth0, enters host via veth. Hook: PREROUTING (nat table).
3. KUBE-SERVICES chain (nat). Rule matches `-d 10.96.40.12/32 -p tcp --dport 80` and jumps to KUBE-SVC-<hash>.
   The suffix is a hash of the service and port, so it stays stable across restarts. [secondary: lucaberton.com]
4. KUBE-SVC-<hash>. Random selection with statistic rules: for 3 endpoints, rule 1 `--probability 0.33333`,
   rule 2 `--probability 0.5` on the rest, last rule unconditional. Each jumps to a KUBE-SEP-<hash>.
   [secondary: lucaberton.com worked example]
5. KUBE-SEP-<hash> (one per endpoint): `-j DNAT --to-destination 10.244.2.9:8080`. If the source is the
   endpoint itself (hairpin: pod reaches its own Service), a KUBE-MARK-MASQ rule first sets mark 0x4000 so
   POSTROUTING masquerades it. [secondary for chain names; mark 0x4000 from the k8s IPVS proxier mirror]
6. conntrack records the original tuple and the DNAT'd tuple. Routing: destination 10.244.2.9 is on node2,
   so it goes out via the overlay or the routed next hop.
7. FORWARD chain (filter) accepts it (kube-forward rules; default policy may be DROP on some hosts, which
   breaks Service traffic; check it).
8. Reply: node2 sends reply to pod A's IP. Conntrack on node1 rewrites source back to 10.96.40.12:80.
   Pod A never sees the endpoint IP.

Key point: the translation is per connection, decided at SYN time, and remembered by conntrack. Changing rules
does not reroute established flows.

### NodePort and LoadBalancer path (Cluster policy)

- Client hits node1-IP:30080. PREROUTING -> KUBE-SERVICES -> KUBE-NODEPORTS match on the port.
- KUBE-MARK-MASQ then KUBE-SVC chain as above. Packet is SNATed in POSTROUTING to the node IP. Reason: the
  endpoint on node2 must reply to node1 (not directly to the client), or conntrack on node1 cannot reverse it.
- Result: the client source IP is lost; the backend sees the node IP. [memory for the mechanism, verified as
  the documented consequence in the k8s service doc topic]

### externalTrafficPolicy: Local

- Traffic goes only to endpoints on the node that received it, and the source IP is preserved (no masquerade
  for that path). [memory; the Service doc page was truncated before this section, so verify on the page]
- Nodes with no local endpoint drop traffic, so the load balancer must health check: kube-proxy serves a
  health check port (healthCheckNodePort) that returns non-200 on nodes with no local endpoints. [memory]
- The IPVS doc mentions a KUBE-NODE-PORT-LOCAL chain for this case. [verified snippet from pkg.go.dev search,
  secondary]
- Uneven spread: the LB spreads per node, not per pod, so pods on busy nodes get more traffic. [memory]

### internalTrafficPolicy

- Same idea for ClusterIP traffic: `Local` means only same-node endpoints; with no local endpoint the request
  fails. [memory]

## 5. kube-proxy modes and scaling

- **Default on Linux:** iptables. The virtual-ips page says the default in Kubernetes 1.37 is iptables, and
  a future version will change the default to nftables. [verified]
- **iptables:** one rule chain per Service and per endpoint. The page says: "In clusters with tens of thousands
  of Pods and Services, this means tens of thousands of iptables rules, and kube-proxy may take a long time to
  update the rules in the kernel when Services (or their EndpointSlices) change." Sync tuning:
  `iptables.minSyncPeriod`, `syncPeriod`. [verified]
- **Scale problem in one line:** rule updates are O(rules) and linear list walks per packet; sync latency grows
  with Services and endpoints.
- **IPVS:** kernel hash table, O(1) lookup, scheduler algorithms (rr, lc, ...), needs ipvs modules. Still uses
  iptables for some masquerade and filter rules. [memory]
- **nftables:** uses sets and maps, so lookups do not scale linearly with rule count. The k8s blog says it
  "fixes long-standing performance problems with the iptables mode" and it was alpha in 1.29; the post says it
  was expected to reach GA in 1.33. The post is more than a year old, so treat the status as dated. [verified
  from the blog excerpt, date caveat]
- **kernelspace on Windows:** the only mode there. [verified]
- **Replacement:** Cilium kube-proxy replacement (eBPF socket LB, XDP for NodePort) removes kube-proxy for
  ClusterIP, NodePort, LoadBalancer, externalIPs, hostPort. The Cilium page documents `kubeProxyReplacement=true`
  (full) and `false` (only per-packet ClusterIP load balancing in cluster); it bails out when kernel support is
  missing. [verified: docs.cilium.io kubeproxy-free]

## 6. Services: types and EndpointSlices

- **ClusterIP (default):** virtual IP allocated from --service-cluster-ip-range. Not routable from outside.
  [verified: default type; allocation from cluster IP range is general knowledge]
- **NodePort:** exposes node IP:port (default range 30000-32767). [memory]
- **LoadBalancer:** cloud LB created by a controller, which also creates NodePort/ClusterIP. [memory]
- **ExternalName:** DNS CNAME, no proxying, no ports. [memory]
- **Headless (clusterIP: None):** DNS returns pod IPs, no virtual IP. [memory]
- **Port mapping:** `port` is the Service port, `targetPort` the container port, default equal to `port`.
  [verified]
- **EndpointSlices:** default max 100 endpoints per slice (kube-controller-manager flag up to 1000); slices are
  grouped by IP family, protocol, port and Service name. EndpointSlices are the source of truth for kube-proxy
  routing. [verified]
- **Endpoint conditions:** `serving` maps to Ready (for pods); `terminating` is set when the pod is first
  deleted; `ready` is serving and not terminating. Proxies normally ignore terminating endpoints, and may use
  terminating+serving endpoints when nothing else is available. [verified]
- **Zone and node in slices:** each endpoint has `nodeName` and `zone`, used for topology-aware routing.
  [verified]
- **Scaling:** a Service with 5000 pods means 50 slices, so one pod change rewrites one slice, not the whole
  list. [derived from verified 100 per slice]

## 7. Ingress, Gateway API, ingress controllers

- Ingress is an API object, and does nothing without an Ingress controller. Only HTTP(S) routing. [verified]
- Ingress is frozen: the k8s docs say "The Ingress API is no longer being developed, and will have no further
  changes or updates made to it." The project recommends Gateway API. [verified]
- ingress-nginx retirement: SIG Network and the Security Response Committee announced it. Best-effort maintenance
  ran until March 2026; after that no releases, bugfixes or security updates. Today is 2026-10-26, so this is
  already past. [verified: kubernetes.io blog 2025/11/11 excerpt]
- Gateway API: GatewayClass (infra provider), Gateway (cluster operator, listeners), HTTPRoute (app team).
  Role split is the main reason to use it. [memory; the Gateway API concept page returned 404 this session]
- `ingressClassName` selects the controller. Default IngressClass applies when omitted. [verified]
- pathType: Exact, Prefix, ImplementationSpecific. [memory; the path types section was cut off]

## 8. NetworkPolicy semantics (pitfalls)

- Default: pods are non-isolated for ingress and egress until a policy selects them with that policyType.
  [verified]
- Isolation is per direction. Once selected, only the union of allowed rules applies. Policies are additive, not
  ordered. [verified]
- A connection needs both sides to allow it: source egress and destination ingress. [verified]
- Traffic to and from the pod's own node is always allowed, whatever the policy. [verified]
- Pitfall: a from/to item with both namespaceSelector and podSelector in one entry is an AND; two separate items
  are an OR. The excerpt did not state this, so verify on the page before quoting it. [memory]
- Pitfall: policies may not apply to Service IP traffic the way people expect, because kube-proxy rewrites
  destination before the policy point, depending on CNI. [memory; the page excerpt did not cover it]
- Pitfall: policies with no enforcing CNI do nothing and no error shows. [verified]

## 9. CoreDNS, ndots and DNS timeouts

- Pod resolv.conf in the k8s example: `search default.svc.cluster.local svc.cluster.local cluster.local ...`,
  `nameserver 10.0.0.10`, `options ndots:5`. [verified]
- ndots:5 means any name with fewer than 5 dots is tried with every search suffix first. `api.example.com` from
  a pod causes several NXDOMAIN queries before the absolute lookup. Fix: fully qualified names with a trailing
  dot, or lower `dnsConfig.options ndots`. [verified for the value; the query-count consequence is standard]
- DNS debug commands from the k8s page: `kubectl exec -i -t dnsutils -- nslookup kubernetes.default`, and check
  `kubectl get endpointslice -l kubernetes.io/service-name=kube-dns -n kube-system`. CoreDNS logs and the
  `log` plugin. [verified]
- Intermittent 5-second DNS timeouts: the classic cause is a race in the conntrack insert path for UDP DNS
  (parallel A and AAAA over one socket; one insert is dropped and the resolver waits its 5 s timeout). Sources
  name this with conntrack insert_failed counters (`conntrack -S`). Mitigations seen in sources: NodeLocal
  DNSCache (avoids DNAT to the cluster DNS Service for UDP), resolver `single-request-reopen`, forcing TCP
  (`use-vc`). [secondary: vendor and blog sources; no k8s-project write-up was found this session; the
  mechanism is widely reported, verify before quoting numbers]
- Hairpin and DNS: pods querying via the CoreDNS ClusterIP go through DNAT, so conntrack load on DNS is per query.
  [memory]

## 10. MTU with overlays

- Overlay encapsulation adds headers: VXLAN ~50 bytes, Geneve similar, IP-in-IP 20 bytes, WireGuard ~60 bytes.
  If the pod MTU equals the NIC MTU, large packets are dropped or fragmented. [memory for header sizes]
- Symptom: small requests work, large responses or TLS handshakes hang. Check `ping -M do -s` between pods.
  [memory]
- Fix: set the CNI MTU lower (for example 1450 on a 1500 underlay with VXLAN), or enable jumbo frames on the
  underlay. [memory]
- Cilium docs mention MTU reduction for DSR and cloud source/destination checks. [verified: Cilium kubeproxy-free
  page]

## 11. CNI choice and models

- **Overlay (VXLAN / Geneve / IP-in-IP):** works over any L3 network; MTU overhead; route-free. Flannel (VXLAN),
  Canal, Weave. [verified: Tigera overview lists Canal, Flannel, Weave as overlay; VXLAN and IPsec as encaps]
- **Routed (BGP, no encap):** Calico non-overlay mode with BGP; nodes exchange routes; needs the network to
  accept pod routes. Romana is an older example. [verified: Tigera overview]
- **Native VPC IPs:** AWS VPC CNI gives pods VPC subnet addresses; no overlay; limited by subnet and ENI
  capacity. Azure CNI does the same with VNet subnets. GKE uses alias IPs. [verified: Tigera overview]
- **Calico components:** Felix (data plane programming), BIRD (BGP), CNI plugin uses a veth pair; IPAM hands out
  small per-node blocks. [verified: Tigera overview lists CNI plugin and IPAM plugin]
- **Cilium:** eBPF data path, can replace kube-proxy, provides Hubble for flow visibility. [verified via
  Cilium page]
- **AWS VPC CNI IP math:** max pods is roughly ENIs x (IPs per ENI - 1) + 2. Prefix delegation (/28 per ENI
  slot) raises pod density. Warm IP targets (WARM_IP_TARGET, WARM_ENI_TARGET) pre-allocate and can exhaust a
  small subnet. [memory: the AWS page fetched this session returned only its title, so these numbers are
  unverified]

## 12. Service mesh data plane

- **Sidecar:** Envoy in each pod, all L4-L7 features, per-pod resource cost, injection and restarts.
- **Ambient (Istio):** ztunnel per node (L4 mTLS over HBONE, HTTP CONNECT tunnelling), waypoint Envoy per
  namespace or service for L7 (VirtualService routing, L7 authz). Sidecar and ambient can coexist. [verified:
  istio.io ambient overview]
- mTLS gives identity (SPIFFE) and encryption; it does not replace NetworkPolicy. [memory]

## 13. Conntrack table exhaustion

- Symptom: new connections fail or time out, existing ones keep working. Kernel log "nf_conntrack: table full,
  dropping packet". [secondary: the kernel sysctl page does not contain that message; it is widely reported]
- Check: `nf_conntrack_count` vs `nf_conntrack_max`; `conntrack -S` for insert_failed and drop.
- Causes: many short-lived flows (DNS, outbound HTTP without keepalive), UDP timeouts too long, NAT gateways.
- Fix: raise nf_conntrack_max (memory cost ~ few hundred bytes per entry), lower timeouts (for example
  nf_conntrack_udp_timeout), keepalive and connection reuse, NodeLocal DNSCache. [verified: sysctl names and
  defaults; advice is memory]

## 14. Hairpin NAT

- A pod (or host) reaches a Service that resolves to one of its own backends. The packet's source and
  destination are both the same pod. Without masquerade, the reply returns to the pod's own socket with a
  mismatched tuple and fails.
- Kubernetes handles this via KUBE-MARK-MASQ for `-s podIP` in KUBE-SEP. [secondary: chain names]
- Symptom: a pod that calls its own Service through the ClusterIP times out, but other pods work.

## 15. Debugging flows

- `kubectl debug -it <pod> --image=nicolaka/netshoot --target=<container>` attaches an ephemeral container that
  shares the pod netns and (with --target) the process namespace. [memory; kubectl debug page 404 this session]
- From the node: `nsenter -t <pid> -n ip addr` enters a container's netns using its host PID. [memory]
- `tcpdump -i any -nn host <ip>` inside the pod netns, or on the veth on the host. [memory]
- `iptables-save | grep <svc-hash>` or `nft list ruleset` on the node to see rules. [memory]
- Cilium: `cilium monitor`, `hubble observe`. Calico: `calicoctl node status`, `calicoctl get workloadendpoint`.
  [memory]
- Kube-proxy health: `curl localhost:10249/healthz` or `/metrics` on the node. [memory]

## 16. Multi-cluster

- Options: flat network (routed pod CIDRs across clusters, unique CIDRs needed), gateway-based (Submariner,
  Cilium Cluster Mesh, Istio multicluster), DNS-based (ExternalDNS, global LB). [memory]
- Non-overlapping pod CIDRs are a hard prerequisite for any routed multi-cluster design. [memory]

## 17. Pod CIDR and IPAM exhaustion

- Node pod CIDR is a /24 by default in many setups (254 pods). kube-controller-manager's `--node-cidr-mask-size`
  sets it. [memory]
- Cluster-wide: cluster CIDR size / node mask size = max nodes. [memory]
- Cloud: VPC subnet exhaustion (AWS VPC CNI), or per-node IP limits. [memory plus section 11]

## Commands bank

```
kubectl get svc,endpointslices -n <ns> -l kubernetes.io/service-name=<svc>
kubectl get endpointslice -l kubernetes.io/service-name=kube-dns -n kube-system
kubectl exec -i -t dnsutils -- nslookup kubernetes.default
kubectl exec <pod> -- cat /etc/resolv.conf
kubectl debug -it <pod> --image=nicolaka/netshoot --target=<ctr>
iptables -t nat -L KUBE-SERVICES -n | grep <clusterip>
iptables -t nat -L KUBE-SVC-<hash> -n
nft list ruleset | grep -A5 KUBE-SERVICES
cat /proc/sys/net/netfilter/nf_conntrack_count /proc/sys/net/netfilter/nf_conntrack_max
conntrack -S
conntrack -L -p udp --dport 53 | wc -l
ip route; ip -d link show type vxlan
ping -M do -s 1472 <pod-ip>
cilium status; cilium monitor --type drop
hubble observe --verdict DROPPED
calicoctl node status
```

## Sources

Opened and read this session:
- https://kubernetes.io/docs/reference/networking/virtual-ips/ (kube-proxy modes, default iptables, scaling quote)
- https://kubernetes.io/docs/concepts/services-networking/service/ (partially; truncated before traffic policies)
- https://kubernetes.io/docs/concepts/services-networking/network-policies/ (isolation, additive, both-sides rule)
- https://kubernetes.io/docs/tasks/administer-cluster/dns-debugging-resolution/ (resolv.conf, ndots:5, debug
  commands; known-issues section truncated)
- https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/ (100 per slice, conditions, zone, nodeName)
- https://kubernetes.io/docs/concepts/services-networking/ (network model quotes)
- https://kubernetes.io/docs/concepts/services-networking/ingress/ (controller required, feature freeze, class)
- https://kubernetes.io/blog/2025/02/28/nftables-kube-proxy/ (alpha 1.29; excerpt truncated)
- https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/ (March 2026 end of maintenance)
- https://docs.cilium.io/en/stable/network/kubernetes/kubeproxy-free/ (kube-proxy replacement, socket LB, XDP)
- https://www.tigera.io/learn/guides/kubernetes-networking/kubernetes-cni/ (overlay vs routed vs cloud IP; Calico parts)
- https://docs.docker.com/engine/network/ (drivers, embedded DNS 127.0.0.11, publish)
- https://istio.io/latest/docs/ambient/overview/ (ztunnel, waypoint, HBONE)
- https://docs.kernel.org/networking/nf_conntrack-sysctl.html (nf_conntrack_max, buckets, timeout defaults)

Opened but no usable content:
- https://docs.aws.amazon.com/eks/latest/best-practices/vpc-cni-ip-prefix.html (only the page title came back)

Failed (404): https://gateway-api.sigs.k8s.io/concepts/api-overview/ and
https://kubernetes.io/docs/tasks/debug/debug-cluster/debug-running-pod/

Search-result pages (secondary, not opened in full): oneuptime.com iptables kube-proxy article;
lucaberton.com "kube proxy iptables nftables kubernetes services" (chain names and probability example);
labs.iximiuz.com Kubelings conntrack incident; getmason.io and codacy blog posts on DNS 5 s timeouts;
pkg.go.dev k8s IPVS proxier (KUBE-NODE-PORT-LOCAL mention); git.microlab.ntua.gr mirror of the IPVS proxier
(0x4000 mark).

## Doubts and gaps for more research

- Verify iptables chain names and the 0x4000 mark against a kube-proxy source file, not the blog.
- Verify externalTrafficPolicy Local and healthCheckNodePort text on the full Service page.
- Verify the NetworkPolicy from/to AND vs OR rule on the full page.
- Check the current nftables kube-proxy default and GA status (post is dated).
- AWS VPC CNI max-pods formula and warm-target defaults: fetch the full EKS page.
- The DNS 5 s race: find a kernel or k8s-project write-up (kernel patch history for nf_conntrack and
  the glibc single-request-reopen bug reports).
- Gateway API spec page and kubectl debug page (both 404 this session; try the other URLs).
- Cilium `strict` kube-proxy mode mentioned in older docs; not on the current page this session.
- Istio ambient and Linkerd comparison: Linkerd data plane (linkerd2-proxy) was not checked.
- Cilium Cluster Mesh and Submariner details for multi-cluster were not read.
