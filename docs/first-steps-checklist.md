# First Steps Checklist: AI for Network Operations

Use this checklist to find a sensible place to start. It follows the order of the webinar: get the data right, pick one problem worth solving, prove it works, and only then hand the network more autonomy. You don't need every box ticked before you begin. The goal is to know which gaps you're working around.

## 1. Data Readiness

When the data underneath is poor, AI tools tend to give confident answers that turn out to be wrong. Most teams find that this section takes up most of the early work, and that's normal.

- [ ] **A source of truth for inventory.** Every device, interface, link, and circuit is recorded in one place, such as NetBox or Nautobot, and the live network is checked against it regularly.
- [ ] **Consistent naming.** Interface and device names in telemetry match the inventory exactly, across vendors and collectors. Where they can't, there's one documented mapping that every tool uses.
- [ ] **Synchronized clocks.** Every device and collector uses NTP or PTP, and you monitor clock offset. Correlation across devices doesn't work when timestamps disagree.
- [ ] **Streaming telemetry where it matters.** Fabric links and critical devices stream counters at 10- to 60-second intervals over gNMI with OpenConfig models, rather than being polled every five minutes over SNMP.
- [ ] **Counters handled correctly.** Your pipeline turns cumulative counters into rates, and it copes with counter resets after reboots and with wraps.
- [ ] **Gaps are visible.** Missing samples are marked as missing rather than filled in silently, and you alert on collector outages.
- [ ] **Enough history.** You keep at least four weeks of history at full resolution, so a baseline can learn the normal daily and weekly rhythm.
- [ ] **Labelled incidents.** Past incidents and hardware failures are recorded with start and end times, the devices involved, and the root cause. These labels are how you score a model, and later how you train one.
- [ ] **Optics and hardware health.** Transceiver readings (rx and tx power, laser bias, temperature, FEC counters) are collected daily at least, and replacements are recorded against the optic that failed.

## 2. Pick One Problem

- [ ] Choose a problem that costs real time today, such as alert noise, a recurring hardware failure, or configuration drift.
- [ ] Write down how you'll measure success before you build anything: alerts per incident, days of warning before a failure, or time to detect drift.
- [ ] Score your current approach, usually static thresholds, against the same labels you'll use for the new one, so the comparison is fair.
- [ ] Test on a later period than you trained on. A random split mixes the future into the past and makes every model look better than it is.

## 3. Tooling

Start with what you can run on your own machine, then move to platforms once the approach is proven.

- [ ] **Local and open source:** Python with pandas and scikit-learn for analytics, networkx for topology, Batfish or a similar model-based verifier for checking configurations before deployment, Containerlab for lab topologies, and Prometheus or InfluxDB with Grafana for time-series data.
- [ ] **Collection:** gNMI collectors such as gnmic or Telegraf, and flow data such as IPFIX or sFlow.
- [ ] **Automation:** a configuration pipeline (templates, version control, and pre- and post-change checks) is in place before you let anything act on the network.
- [ ] **Commercial and cloud options to evaluate:** vendor intent and assurance platforms, AIOps platforms, and cloud network tools such as AWS VPC Reachability Analyzer and Azure Network Watcher for networks that run in the cloud.
- [ ] **AI assistants:** if you let an AI assistant work with your network data, give it read-only tools first, for example through an MCP server, and make sure every fact it reports comes from a tool result.

## 4. Skills for Network Engineers

- [ ] **Python and APIs:** reading and writing scripts, working with REST and gNMI, and using version control every day.
- [ ] **Data literacy:** time series, baselines, percentiles, and why the average often hides the problem.
- [ ] **Machine learning basics:** features, labels, train and test splits, precision and recall, and how to tell when a score is too good to be true.
- [ ] **Intent and policy thinking:** describing what the network must do in terms of outcomes, and expressing it as data rather than CLI.
- [ ] **AI fabric fundamentals**, if you'll run GPU clusters: rail-optimized designs, RoCEv2 with PFC and ECN, or InfiniBand, and how collectives such as all-reduce load the network.

## 5. Autonomy Self-Assessment

Find the level that describes most of your operations today. Aim one level higher for one well-understood task, not for the whole network at once.

| Level | Name | Who decides and acts | Ready to move up when |
|-------|------|----------------------|-----------------------|
| 0 | Manual | People do everything by hand | Changes are scripted and version controlled |
| 1 | Assisted | Tools collect data and suggest; people analyze and act | Telemetry and inventory are trusted |
| 2 | Partial automation | The system recommends specific changes; people act | Recommendations are right most of the time |
| 3 | Conditional autonomy | The system acts after a person approves | Approvals have become routine, and rollback is proven |
| 4 | High autonomy | The system acts alone within guardrails and escalates the rest | Guardrails and audits have held up over time |
| 5 | Full autonomy | The system handles every case on its own | An aspiration for most networks today |

Before raising the level for any task, check that you have:

- [ ] a blast-radius limit on every automated change
- [ ] change freezes and maintenance windows that the automation respects
- [ ] verification before and after every change, with automatic rollback
- [ ] an audit log of every decision, including the ones the system escalated
- [ ] a simple way for people to pause the automation
