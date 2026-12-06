# Net-6: HPC and GPU-cluster networking (study notes)

Scope: why training and inference clusters need special fabrics; collectives and NCCL; NVLink vs InfiniBand vs
RoCEv2; congestion and lossless Ethernet; fabric topologies; DPUs, SR-IOV and OVS offload; monitoring; troubleshooting;
inference-side traffic; tenant isolation. Written for spoken interview answers at Synthesia, Nebius, Runware.

Verification legend: [V] checked on a page opened in this session. [S] search snippet only, not opened.
[G] general engineering knowledge, not checked against a page here; treat as "verify before quoting".

---

## 1. Why AI clusters need a special network

A training step has a synchronisation point. Every GPU must exchange gradients or activations before the next step
starts, so the slowest link sets the step time. Three properties follow:

- **Bulk throughput:** gradient all-reduce moves gigabytes per step per GPU [G].
- **Latency sensitivity:** many small collectives per step, and tail latency stalls every rank [G].
- **Losslessness:** a retransmission on one flow delays the whole collective. Drops hurt far more than on
  web traffic [V, Meta: "lossless transport" for the backend network].

Meta's backend (BE) network is separate from the frontend (ingest, checkpoints, logging). It is a non-blocking
fabric of RDMA NICs running RoCEv2 (RDMA in UDP) [V engineering.fb.com, 2024].

Inter-node traffic rides NICs (400G is the current common port speed in the Meta article's era, 200G to 400G
transition). Intra-node traffic rides NVLink/NVSwitch, which is much wider per GPU than one NIC [G: check the SKU
datasheet for exact per-GPU NVLink figures; not verified on a page here].

```
 node A                                         node B
 +-----------------------------------+          +-----------------------------------+
 | GPU0 GPU1 GPU2 GPU3 GPU4 GPU5 ...|          | GPU0 GPU1 GPU2 GPU3 GPU4 GPU5 ... |
 |   \___ NVSwitch / NVLink ___/     |          |   \___ NVSwitch / NVLink ___/     |
 |  NIC0 NIC1 ... NIC7 (one per rail)|          |  NIC0 NIC1 ... NIC7               |
 +---|----|-----------------|---------+          +---|----|-----------------|---------+
     |    |                 |                        |    |                 |
   [leaf rail0]        [leaf rail7]             [leaf rail0]        [leaf rail7]
          \                 /                          \                 /
           ----- spine layer (fat-tree / rail-optimised) -------------------
```

## 2. Bandwidth vs latency vs message size

Alpha-beta model: time T(S) = alpha + S / beta.
- alpha = per-message latency (software + NIC + switch hops) [G].
- beta = achieved bandwidth. S = message size.
- Crossover size S* = alpha * beta. Below S*, latency dominates; above it, bandwidth dominates.

Worked numbers (illustrative): alpha = 5 us, beta = 50 GB/s (one 400G NIC, raw line rate 400 Gb/s = 50 GB/s).
S* = 5e-6 s * 5e10 B/s = 250 KB. Messages under about 250 KB are latency-bound; a 1 GB all-reduce is bandwidth-bound.

Bit/byte trap: 400 Gb/s = 50 GB/s before protocol overhead. Interviewers test this.

Implication: small messages favour trees and low-latency protocols; large messages favour rings and full
bandwidth. NCCL switches algorithm and protocol by size [V NCCL 2.4 post, which says NCCL picks automatically].

## 3. Collective operations [V NCCL collectives page]

| Collective | Semantics | Where in training |
|---|---|---|
| AllReduce | reduce across ranks, every rank gets result | data-parallel gradients |
| ReduceScatter | reduce, each rank keeps one block | FSDP/ZeRO gradient shards |
| AllGather | each rank gathers all blocks ordered by rank | FSDP parameter fetch, inference TP |
| AlltoAll | rank i sends distinct chunk to every rank j | MoE token routing, some sharding |
| Broadcast / Reduce | one root sends / receives | weight init, metric reduction |

Identity: all-reduce = reduce-scatter followed by all-gather [G, standard decomposition used by ring].

The NCCL page says every rank must call a collective with the same count and datatype, otherwise behaviour is
undefined and can hang, crash or corrupt data [V].

## 4. Ring and tree algorithms

Ring all-reduce (bandwidth optimal, Patarasuk and Yuan 2009) [S: search snippet of the paper summary]:
- Each rank sends and receives 2 * (n-1)/n * S in total.
- Latency grows linearly with rank count (2(n-1) steps) [V NCCL 2.4 post: "latency scales linearly with the
  number of GPUs"].

Double binary tree (NCCL 2.4): latency grows logarithmically; each rank sends and receives about half the data twice,
so bandwidth is still full [V NVIDIA 2.4 post]. NVIDIA's post reports up to 180x lower latency than ring at 24k GPUs
on Summit (their figure) [V].

Practical rule:
- Small or medium messages and large scale: tree wins on latency.
- Large messages: ring is competitive on bandwidth; NCCL chooses per size and topology [V].
- Set `NCCL_ALGO` only to test a hypothesis; it accepts Ring, Tree, CollnetDirect, NVLS, NVLSTree, PAT depending on
  version [V env page].

Ring diagram, 4 ranks, S split into 4 chunks:
```
step  rank0   rank1   rank2   rank3
 1    c0->    c1->    c2->    c3->      (reduce-scatter, 3 steps)
 2    ...
 4    all chunks now fully reduced on one rank each
 then all-gather, 3 more steps; total sent per rank = 2*3/4*S = 1.5 S
```

## 5. Bandwidth math

algbw = S / t (size over time) [V PERFORMANCE.md].
busbw = algbw * factor, with factor:
- AllReduce: 2(n-1)/n
- AllGather and ReduceScatter: (n-1)/n
- Broadcast and Reduce: 1 [V nccl-tests PERFORMANCE.md]

Worked example A, one 1 GB all-reduce, 8 ranks, all bytes over one 50 GB/s link:
- bytes sent per rank = 2 * 7/8 * 1 GB = 1.75 GB
- ideal time = 1.75 / 50 = 35 ms, so busbw ceiling = 50 GB/s on that link.

Worked example B, 7B-parameter model, bf16 gradients (2 bytes/param) = 14 GB, 64 data-parallel ranks, one 400G NIC
per rank:
- bytes sent per rank = 2 * 63/64 * 14 GB = 27.6 GB
- ideal time = 27.6 / 50 = 0.55 s per step, before overlap with backward pass (overlap is standard practice [G]).

Worked example C, node with 8 NICs at 400G:
- 8 * 400 Gb/s = 3.2 Tb/s = 400 GB/s per node, one direction, ideal.

Bisection bandwidth: for a non-blocking fat-tree built from k-port switches, hosts = k^3 / 4 and the topology is
rearrangeably non-blocking [S: Al-Fares et al. SIGCOMM 2008 snippet; arithmetic G]. k = 48 gives 27,648 hosts.

Oversubscription ratio = total downlink bandwidth / total uplink bandwidth at a switch. A leaf with 32 x 400G down
and 16 x 400G up is 2:1. Meta says its cross-zone layer is oversubscribed by design, and their scheduler chooses a
"minimum cut" when splitting a job across zones [V].

## 6. NCCL: topology, transports, environment variables

Startup: NCCL detects topology (PCIe/NVLink/NIC paths, NUMA), builds rings and trees, and picks transports:
P2P (NVLink/PCIe), SHM (host shared memory), NET (IB or sockets) [G plus V env page for P2P/SHM names].

Key variables [V env page unless marked]:
- `NCCL_DEBUG` levels: VERSION, WARN, ATTN, INFO, TRACE [V].
- `NCCL_DEBUG_SUBSYS`: filters INFO by subsystem; default INIT,BOOTSTRAP,ENV [V].
- `NCCL_IB_HCA`: selects HCA devices and ports [V].
- `NCCL_IB_GID_INDEX`: GID for RoCE, default AUTO [V].
- `NCCL_IB_TC`, `NCCL_IB_SL`: traffic class and service level, default AUTO [V].
- `NCCL_IB_TIMEOUT`: ack timeout = 4.096 us * 2^value, default 20, so about 4.3 s [V; arithmetic checked].
- `NCCL_IB_RETRY_CNT`: default 7 [V].
- `NCCL_SOCKET_IFNAME`: filters interfaces; loopback and docker skipped by default [V].
- `NCCL_CROSS_NIC`: default 2, prefers same NIC but may switch [V].
- `NCCL_TOPO_FILE`: loads XML topology before detection [V].
- `NCCL_NET_GDR_LEVEL`: max NIC-to-GPU distance for GPUDirect RDMA; LOC (never), PIX (same PCIe switch), PXB (through
  PCIe switches), PHB (same NUMA node), SYS (across SMP interconnect) [V].
- `NCCL_NVLS_ENABLE`: 0 off, 1 on (init fails if unavailable), 2 default (fall back). Page notes 2.27 and 2.28
  silently fell back to other transports, which could hang; 2.29 reverted [V].
- `NCCL_MIN_NCHANNELS` / `NCCL_MAX_NCHANNELS` deprecated for `NCCL_MIN_CTAS` / `NCCL_MAX_CTAS` [V].
- `NCCL_PROTO`: LL, LL128, Simple; page discourages setting it except to disable one [V].
- `NCCL_P2P_DISABLE`, `NCCL_SHM_DISABLE`: disable transports; default enabled [V].

Gotcha: env var defaults change across NCCL versions. Record the version and the variables set.

Debug recipe:
1. `NCCL_DEBUG=INFO NCCL_DEBUG_SUBSYS=INIT,NET` and grep for the NET line that names the chosen device.
2. Confirm the device is the intended HCA, not a docker or management NIC.
3. Run nccl-tests on one node, then two nodes, and compare busbw with the NIC line rate.

## 7. Hangs and timeouts

PyTorch: `init_process_group` default timeout is 10 minutes for NCCL and 30 minutes for other backends [V pytorch
distributed page]. The timeout docs say the collective is aborted asynchronously and the process crashes, because
continuing after a failed CUDA-async NCCL op could corrupt later work [V]. `TORCH_NCCL_BLOCKING_WAIT` makes the
process block for the full timeout [V]. (I could not verify TORCH_NCCL_ASYNC_ERROR_HANDLING defaults on the page
text fetched; treat as unverified.)

Common causes [G, consistent with the NCCL collectives contract [V]]:
- One rank died or hit an OOM elsewhere, others wait forever.
- Ranks disagree on tensor count, dtype or order, often from data-dependent branching or a conditional collective.
- A rank is in a checkpoint save or dataloader stall while others enter the collective.
- Wrong NIC or a fallback path, so bandwidth collapses and a timeout looks like a hang.
- Fabric link flap or PFC storm stalls one flow.

"Timeout at step N" pattern: look for something that happens only at step N (checkpoint, eval, LR schedule,
data-shard boundary, a rank-specific log). Compare the step-N time across ranks.

## 8. NVLink, NVSwitch, PCIe [G, verify exact numbers on datasheets]

- NVLink: direct GPU-to-GPU links. Within a node, GPUs can all talk over NVLink; NVSwitch provides full
  any-to-any connectivity for an 8-GPU node [G].
- PCIe: host-mediated, much narrower. Crossing CPU sockets adds more hops [G].
- `nvidia-smi topo -m` shows the link matrix; `nvidia-smi nvlink -s` shows link status [G/cited in existing KB].

## 9. InfiniBand concepts [S for most, V where marked]

- Subnet manager (SM): discovers topology, assigns LIDs, programs linear forwarding tables (LFTs) in switches [S:
  search snippets citing the IB spec and NVIDIA RDMA programming guide].
- LID: 16-bit local identifier. Up to 49,151 unicast endpoints in one subnet [S].
- VL15: reserved for subnet management traffic [S].
- Virtual lanes (VLs): up to 16 per link, each with its own buffers and flow control [S].
- Service level (SL) in each packet maps to a VL via SM-configured tables [S].
- Credit-based flow control per VL: a sender transmits only when the receiver has advertised buffer credits. Hence
  no buffer-overflow drops inside a subnet [S, consistent with the NVIDIA-cited concept].
- Verbs: the API. Queue pairs (QPs), completion queues (CQs), protection domains (PDs), memory regions (MRs) with
  keys [G]. The NVIDIA RDMA programming page did not load during this session, so QP type details are general knowledge.
- Partition keys (P_Key): IB isolation within a subnet, analogous to a VLAN for tenants [G].
- Adaptive routing: the switch or subnet chooses paths per packet or flowlet instead of static LFT paths [S; mechanism
  details not verified].

## 10. RoCEv2 on Ethernet

- RoCEv2: RDMA carried in UDP (destination port 4791 per IANA, a known value [G]). Path MTU is an RDMA setting
  (common values 1024 to 4096 [G]). Jumbo MTU 9000 on the NIC and fabric is common [G], and Meta's network uses
  RoCEv2 at 400G [V].
- Lossless Ethernet is needed because go-back-N style recovery makes drops very expensive [G, see the Microsoft
  paper's "RDMA transport livelock" section title, V via outline only].

PFC (priority flow control, IEEE 802.1Qbb): per priority pause. Causes head-of-line blocking; can spread congestion
backwards (a pause storm) [S, Microsoft SIGCOMM 2016 section titles V via outline].

ECN plus DCQCN: switches mark packets above a queue threshold; the receiver returns CNPs (congestion notification
packets); the sender cuts its rate and slowly recovers [S: DCQCN SIGCOMM 2015 abstract; mechanism details from a
secondary summary, G]. DCQCN's abstract says it was deployed at Microsoft, and that PFC alone causes HOL blocking and
unfairness [S].

Meta's finding [V engineering.fb.com]:
- Default DCQCN with doubled ECN thresholds degraded performance at 400G. Firmware bugs and CNP counting problems.
- Meta ran PFC alone on 400G for over a year, reporting stable performance for training collectives.
- For 400G and beyond they use receiver-driven admission inside the NCCL collective library: sender posts an RDMA
  write only after a clear-to-send (CTS) packet arrives. CTS gets high-priority queueing.
- Over four years, production AI traffic had no persistent PFC from CTSWs to RTSWs, even with DCQCN off [V].

PFC storms and deadlocks [G plus Microsoft section titles V]:
- Storm: a NIC or port keeps asserting pause; upstream switches stall; the whole region slows [G].
- Deadlock: a cyclic buffer dependency across switches; no port can drain [G].
- Mitigation: watchdogs that disable lossless mode on a port after a timeout, and strict buffer headroom [G].
- Microsoft explicitly lists PFC deadlock, RDMA transport livelock and NIC PFC pause frame storm as safety problems
  they handled [S/outline V].

DSCP and traffic classes [G]: RoCE traffic is marked with a DSCP value that maps to a lossless priority; CNP and
control traffic get their own class. Verify the mapping on the switch and NIC (mlnx_qos, switch QoS config).

## 11. Load balancing: ECMP, E-ECMP, packet spraying

- ECMP hashes the 5-tuple. AI traffic has few large flows and low entropy, so hashes collide. Plain ECMP performed
  poorly for Meta [V].
- Meta's path pinning by destination worked only with fully allocated racks and no failures. Fragmented placement
  degraded training by up to 30% [V].
- E-ECMP hashes on the destination QP field via switch UDF capability. With QP scaling, up to 40% better AllReduce
  [V].
- Round-robin posting across QPs beat message splitting for the NCCL sizes Meta observed [V].
- Per-packet spraying: even load, but reordering. The receiver (NIC) must reorder. Spectrum-X does this with
  NIC-side load balancing and per-plane congestion control; the paper says RoCE assumes near in-order delivery [S].

## 12. Topologies

Fat-tree (Clos): leaf-spine, non-blocking when uplinks equal downlinks [S, Al-Fares 2008].
Rail-optimised: NIC index i on every node connects to leaf/rail i. Traffic on one rail reaches the other nodes in
the same scalable unit in one hop; cross-rail traffic goes up to the spine [S: NVIDIA DGX SuperPOD H100
reference architecture snippet; statement about one hop verified via snippet].
Dragonfly: groups of routers with global links; lower diameter and cost, more complex routing and deadlock
avoidance [G].
Two-stage Clos (Meta AI Zone): RTSW leaf for rack, CTSW spine for racks; ATSW across a building [V].

## 13. DPUs, SmartNICs, SR-IOV, DPDK, OVS offload

SR-IOV [V kernel docs]:
- Physical function (PF) and virtual functions (VFs). Each VF gets its own routing ID and register space.
- Enable: write count to `/sys/bus/pci/devices/<addr>/sriov_numvfs` (0 disables). The kernel checks
  numvfs <= totalvfs and requires 0 before changing it.
- `sriov_drivers_autoprobe` defaults on: host driver probes VFs automatically.
- Use case: VMs or containers that need near-native NIC performance without full passthrough of the PF.

DPDK: user-space packet processing with kernel bypass for Ethernet frames, polling, hugepages [G]. RDMA is a
different interface (verbs), not a DPDK feature. (Mooncake's Transfer Engine uses RDMA; not DPDK [S].)

BlueField DPU: NIC plus Arm cores and an embedded switch; runs infrastructure services (virtual switch, storage,
security) off the host CPU [G]. OVS hardware offload (ASAP2): the OVS control plane stays on the host, data-plane
flows move to the NIC embedded switch, and VFs can be passed to VMs with the NVIDIA driver inside the VM [S: DOCA
docs snippets]. Representors: one netdev per host function, used to program embedded-switch rules [S].

## 14. GPUDirect

- GPUDirect RDMA: NIC reads and writes GPU memory directly. Needs a peer-memory module, shared PCIe path or sane
  topology, and locked memory [existing KB; G].
- GPUDirect Storage: NVMe DMA into GPU memory via cuFile [G].
- NCCL decides GDR use through `NCCL_NET_GDR_LEVEL` and topology [V].

## 15. Monitoring and tools [V where marked]

- Link state: `ibstat`, `ibv_devinfo -v`, `rdma link show`, `ibdev2netdev` [G, standard tools].
- Error counters: `perfquery -x` (infiniband-diags) [G]; sysfs at `/sys/class/infiniband/<dev>/ports/<p>/counters/`
  (e.g. symbol_error, link_downed, port_xmit_discards) [G].
- Ethernet: `ethtool -S <iface>` (pause, discard and drop counters, driver dependent), `ethtool -a <iface>` for
  pause settings [G].
- Bandwidth test: `ib_write_bw` from perftest, client side with `--report_gbits` [G].
- GPU health: DCGM. `dcgmi diag` levels: `-r 1` seconds, `-r 2` about 2 minutes, `-r 3` about 15 minutes [V DCGM
  feature overview]. `dcgmi health` watches categories including NVLink and ConnectX [V]. `dcgmi policy` reports XID
  and ECC events; action policies can isolate or reset GPUs [V].
- Collective benchmark: nccl-tests `all_reduce_perf` with `-b -e -f -g -n -w` [V README].

Example run:
```
mpirun -np 16 -H node1:8,node2:8 ./build/all_reduce_perf -b 8 -e 1G -f 2 -g 1
```
Read the busbw column at the largest size; compare with NIC line rate times factor.

## 16. Troubleshooting scenarios

Multi-node scales badly (8 GPU to 64 GPU throughput flat):
1. Compare step time: is the time in compute or in comm? Profile.
2. Run nccl-tests across 1, 2, 4 nodes; find where busbw drops.
3. Check NET lines: right NIC, RDMA not sockets.
4. Check placement: job spanning rails or zones, oversubscribed uplinks.

NCCL timeouts at step N: check what happens at step N in the code, then which rank is late.

One node slower than the rest:
- Compare per-rank step time. Check GPU clocks (thermal throttle), XID, ECC, NIC errors and PCIe link width on
  that node only [existing KB entries cover these].
- A single slow NIC or a link at lower speed stalls every ring that touches it.

RoCE packet drops:
- Check pause and discard counters on NICs and switches. Check PFC configuration on both sides (same priority).
- Check ECN marking and CNP counts. Check MTU consistency across hops (9000 vs 1500 mismatch causes silent drops).
- Check for PFC storm: one port paused for long periods.

## 17. Inference-side networking

Model weight distribution (70B model, bf16 = 140 GB):
- 100 nodes pulling from one 10 GB/s object store endpoint: 14,000 GB / 10 GB/s = 1,400 s, about 23 minutes [G, arithmetic].
- Fix: caching tier per rack, peer-to-peer distribution, pre-staging on local NVMe [G].

Container image pulls at scale: layer cache, registry rate limits, pre-pull on scale-up, image size [G].

KV-cache transfer (disaggregated prefill and decode): Mooncake (Moonshot AI) separates prefill and decode clusters
and pools CPU, DRAM, SSD and RDMA resources for KV cache; its Transfer Engine recommends RDMA [S: arXiv 2407.00079
and GitHub summaries; reported gains are authors' claims].
Size math for a Llama-3-70B-like model (80 layers, 8 KV heads, head dim 128, bf16) [G for model dims]:
- bytes per token = 2 (K and V) * 80 * 8 * 128 * 2 bytes = 327,680 B, about 320 KB
- 4,096-token prompt = about 1.34 GB; at 50 GB/s = about 27 ms transfer, ideal.

Streaming media load balancing: session stickiness, anycast or DNS steering, per-region capacity, and egress planning [G].

Egress cost: volume times price per GB, with tiers and free allowances. The AWS on-demand EC2 page opened in this
session did not show per-GB internet egress prices, and states 100 GB of free data transfer out per month [V]. Use
the provider's data transfer price sheet; do not quote a number from memory.

## 18. Tenant isolation in GPU clouds

- VLAN per tenant at the Ethernet edge; VXLAN overlay with a VNI per tenant across leaf-spine [G].
- VRF per tenant at routers/leaves for routing isolation [G].
- InfiniBand: partition keys (P_Key) and SM policy isolate tenants; the SM programs them [G].
- SR-IOV VFs give each VM a NIC function; the host keeps the PF [V kernel docs].
- Keep RDMA traffic on a separate lossless class per fabric, not mixed with tenant data classes [G].

## 19. Ultra Ethernet and Spectrum-X

- Ultra Ethernet Consortium (UEC): multi-vendor Ethernet/IP stack for AI and HPC, RDMA and congestion control.
  Specification 1.0 was publicised in 2025 [S: press coverage snippets, not opened].
- Spectrum-X: NVIDIA's Ethernet stack with packet-level adaptive routing, NIC-side load balancing and per-plane
  congestion control. A 2026 paper co-authored by NVIDIA describes separate control loops [S].
- Vendor benchmark claims (for example StorageReview: 20 to 48% read improvement) are single-test and vendor-influenced [S].

## 20. Interview questions and answer shapes

- "Why not just use TCP for training?" Latency, CPU cost, zero-copy RDMA, and the collective pattern punishes tail
  latency. Mention TCP retransmits and CPU copies.
- "InfiniBand or RoCE?" Native lossless and mature stack versus Ethernet ecosystem; both appear in production. Decide on
  ops skills, vendor lock, scale, and existing Ethernet investment.
- "Ring or tree?" Bandwidth-bound large messages favour ring; latency-bound at scale favour tree. NCCL picks per size.
- "Design a 1024 GPU cluster network." Rail-optimised, 8 NICs per node, two-tier or three-tier Clos, state
  oversubscription (1:1 for training), PFC/ECN plan, rack-level placement, nccl-tests acceptance.
- "What is busbw?" Algorithm bandwidth scaled by the collective factor so it compares with NIC line rate.
- "Why use a subnet manager?" Central path computation, LID assignment, partition enforcement.

## 21. Gotchas

- Bits vs bytes: 400 Gb/s = 50 GB/s.
- NCCL picks the wrong NIC when docker or management interfaces appear first. Fix with `NCCL_SOCKET_IFNAME` and `NCCL_IB_HCA`.
- `NCCL_NVLS_ENABLE` default 2 can silently fall back in some NCCL releases (2.27 and 2.28 per page) [V].
- PFC on one side only, or different priorities, produces silent loss under load.
- MTU mismatch causes large-packet drops that look random.
- Pause storms look like "everything is slow" rather than a single bad port.
- Timeouts are not the root cause; they are the symptom of a stuck rank or a stuck flow.

## 22. Sources

Opened in this session (content used):
- https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/env.html (env vars; read in two passes)
- https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/usage/collectives.html
- https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/troubleshooting.html (index only; no detail)
- https://github.com/NVIDIA/nccl-tests (README)
- https://github.com/NVIDIA/nccl-tests/blob/master/doc/PERFORMANCE.md (busbw formulas)
- https://engineering.fb.com/2024/08/05/data-center-engineering/roce-network-distributed-ai-training-at-scale/
- https://developer.nvidia.com/blog/massively-scale-deep-learning-training-nccl-2-4/
- https://docs.kernel.org/PCI/pci-iov-howto.html (SR-IOV)
- https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/feature-overview.html (DCGM; first 100k chars)
- https://docs.pytorch.org/docs/2.14/distributed.html (timeouts)
- https://aws.amazon.com/ec2/pricing/on-demand/ (no per-GB egress price on this page)

Attempted, not readable: Microsoft "RDMA over Commodity Ethernet at Scale" PDF (binary, no text extracted;
course mirror at courses.grainger.illinois.edu); DCQCN ACM page (403); NVIDIA RDMA programming guide (404 after
redirect); NCCL usage environment page (404); BlueField DOCA index (redirect not followed); PyTorch stable page
(redirect to 2.14).

Search snippets only (not opened; treat as leads):
- Al-Fares et al. fat-tree SIGCOMM 2008 (Princeton PDF)
- Patarasuk and Yuan 2009, JPDC (FSU PDF)
- DCQCN SIGCOMM 2015 (Microsoft Research pages)
- Mooncake arXiv 2407.00079 and FAST 2025 paper
- Ultra Ethernet Consortium spec 1.0 press coverage
- Spectrum-X 2026 paper summary (alphaxiv / emergentmind)
- NVIDIA DGX SuperPOD H100 network fabrics page
- DOCA OVS offload pages
- arXiv 2207.10898 (congestion schemes for DNN training)

## 23. Doubts

- Exact NVLink per-GPU bandwidth and NIC overhead figures: not verified on a page; entries avoid quoting them.
- TORCH_NCCL_ASYNC_ERROR_HANDLING defaults: not verified.
- RoCE DSCP mapping specifics and PFC watchdog timers: general practice only, vendor-specific.
- Microsoft PFC deadlock root cause and watchdog details: section titles seen, content not read.
- InfiniBand adaptive routing mechanics on Quantum: no primary source read.
- Meta's 30% and 40% numbers come from a secondary article read in full; they are authors' results on their setup.

## 24. Gaps worth more research

1. Read the Microsoft SIGCOMM 2016 paper in HTML or ACM text: deadlock cycle, watchdog timers, slow-receiver symptom.
2. DCQCN paper body: CNP interval, rate-cut and recovery parameters.
3. NVIDIA InfiniBand (Quantum-2) docs on adaptive routing and SHARP, and the NCCL env page for NCCL_ALGO defaults by size.
4. NCCL logging page (format of NET lines) once a reachable URL is confirmed.
5. Spectrum-X and UEC primary docs; BlueField-3 DOCA current release.
6. Cloud egress price sheets (AWS, GCP, Azure, CoreWeave/Nebius if public) for the cost question.
7. A hands-on lab on a dedicated builder (not this box) to produce real nccl-tests and perfquery output for the notes.
