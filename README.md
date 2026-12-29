# HERALD: network-exposure notice for remote-driven shuttles over 5G

HERALD makes a remotely driven shuttle slow down where the network is likely to degrade, and only there. It combines the alerts a 5G core can expose (NEF monitoring events, NWDAF analytics, a QoS monitor at the UPF) with a speed law that spreads a risk budget along the line. On real Berlin V2X traces replayed through a free5GC core, with a lap 7.7 % longer, the shuttle enters 19.1 % of degradations too fast, against 71.3 % with the standard NEF alert.

> Research code for a paper in preparation (IEEE VTC 2027). Results may change until publication.

## What is real and what is emulated

| Component | Status | Detail |
| --- | --- | --- |
| 5G SA core (NRF, AMF, SMF, UPF, PCF, UDM, UDR, AUSF, NSSF, CHF, NEF) | real | free5GC v4.3.1 (NEF v1.2.7, Monitoring Event API) |
| gNB, UE, GTP-U tunnel | real, no radio | UERANSIM; gtp5g kernel user plane |
| Radio | trace-driven | real RTT, uplink rate and radio KPIs from Berlin V2X, replayed second by second |
| Degradations | injected | tc/netem on GTP-U (UDP 2152), both directions; N2, PFCP and SBI untouched |
| AF → NEF → UDM → AMF subscription | real, measured | `subscription_setup.csv` (12.7 ms median) |
| Native LOSS_OF_CONNECTIVITY event | real, tested | free5GC accepts the subscription but never emits the event (`native_check.csv`) |
| QoS monitor | emulated | ICMP probes every 20 ms from the UPF network namespace to the UE, through the real tunnel |
| Delivery of monitor alerts to the AF | real NEF | posted on the NEF callback interface; NEF processing and delivery are real NEF code |
| NWDAF | Python (absent from free5GC) | registered in the real NRF, QOS_SUSTAINABILITY analytics (TS 29.520), model from script 22; every deviation from 3GPP is listed in `tab_3gpp.tex` |
| Shuttles | simulated | SUMO + TraCI, 4 shuttles |

## Repository layout

```
config/       herald.yaml (defaults), demo.yaml; berlin.yaml and donext.yaml are written by the converters
herald/       library: configuration, traces, predictor, speed law, monitor, simulator
bench/        free5GC testbed, scripts 00 to 15 (needs root, Docker and the gtp5g kernel module)
2x_*.py       traces and predictor: 21 prepare traces, 22 train and select the model,
              23-24 Berlin V2X, 25-28 DoNext and robustness checks
3x_*.py       notice samples per alert path (30), speed tables (31)
4x_*.py       SUMO line (40), closed loop (41), sweep (42)
6x_*.py       evaluation: 62 equal lap time, 63 scenarios, 64 trajectories, 67 monitor,
              68 uncertainty, 69 NWDAF replica check
8x_*.py       paper outputs: 80 figures, 81 3GPP table, 83 paired ablation, 84 final folder
run_*.sh      pipelines (see below)
results/      tables, figures and per-run JSON files
```

`data/` is not versioned: raw traces, derived traces and testbed captures stay on the local machine.

## Requirements

- Ubuntu 22.04 or 24.04, Python 3.10 or later.
- Python packages in `requirements.txt`, SUMO included (installed with pip).
- For the testbed only: Docker Engine with `docker compose`, sudo, the gtp5g kernel module (`bench/00_host_setup.sh`) and free5gc-compose.

## Quick start, without the testbed

```bash
git clone -b main https://github.com/khsoukaina/Herald-5G.git && cd Herald-5G
./00_setup.sh                                   # Python virtual environment and SUMO
source .venv/bin/activate && source .env
./run_smoke_test.sh                             # synthetic trace, fallback delays, down to the figures
```

The smoke test takes a few minutes and only checks that everything installs and runs.

## Full pipeline on Berlin V2X

1. Put the Berlin V2X files in `data/berlin/raw/`.
2. `./run_berlin.sh` runs the whole chain: conversion, five predictor models, replay on free5GC with the NWDAF, SUMO analysis, and a check at each step.
3. `./run_final.sh` runs the final evaluation: replay, equal-lap-time comparison, scenarios, monitor, uncertainty, figures. `FROM=sumo ./run_final.sh` skips the testbed replay.
4. `./run_ablation.sh` runs the ablations (HERALD without AI, uniform risk budget).
5. `./run_final_results.sh` regenerates every table and figure of the paper from existing results, with no simulation. It writes `results/berlin/paper_final/` (figures, LaTeX tables, `key_numbers.md`, `MANIFEST.md`).

The testbed steps need root. Everything else (predictor, SUMO, figures) runs as a normal user.

## DoNext (5G NSA) check

DoNext measures latency only every 16 s (median), too coarse to time a degradation onset against a 3.8 s notice requirement. It is therefore used only to test, out of sample, the premise of the risk map:

```bash
python 25_donext.py inspect && python 25_donext.py convert --force-config --exclude-servers 129.217.211.34
python 26_donext_coverage.py        # how often latency is measured, per pass
python 27_risk_map_check.py         # risk map learned on old passes, judged on recent ones (Berlin and DoNext)
```

## Key results (Berlin V2X)

Share of degradations entered faster than the fallback speed, with the lap-time overhead against the standard NEF in brackets (5 seeds per setting, 270 simulations):

| Lap-time budget | Standard NEF | Latency rule | NEF + AI | HERALD |
| --- | --- | --- | --- | --- |
| +10 % | 71.3 % | 45.3 % (+8.7 %) | 62.0 % (−1.3 %) | **19.1 %** (+7.7 %, ρ = 4) |
| +25 % | 71.3 % | 45.3 % (+8.7 %) | 62.0 % (−1.3 %) | **10.7 %** (+21.2 %) |
| +50 % | 71.3 % | 45.3 % (+8.7 %) | 62.0 % (−1.3 %) | **1.7 %** (+47.2 %) |

- **Where the gain comes from** (paired by seed, ρ = 4): the risk map and its per-segment allocation remove 49.0 points [−65.1, −33.0]. The NWDAF alerts add 3.2 points [−4.9, −1.5], p = 0.006, with no lap-time cost.
- **Out of sample**: 46 % (Berlin, LTE) and 45 % (DoNext, 5G NSA) of test degradations fall in the riskiest 20 % of the line, against 20 % by chance.
- **Monitor**: the CUSUM detects an injected slowdown of the alert chain in 5 runs out of 5, within 50 to 80 s, with no false alarm in 5 runs out of 5.

## Limitations

- The closed-loop results use LTE traces (Berlin V2X). The 5G NSA data (DoNext) only supports the out-of-sample risk-map check.
- The NWDAF warns 12.7 % of degradations at least 3.8 s ahead on the test passes. With that quality the optimal speed plan is all-or-nothing and promises no notice. Figure 8 shows that promises start to pay off between 13 and 20 %.
- Shuttle and requirement parameters are illustrative: v_max 7 m/s, fallback 2 m/s, RTT 100 ms, uplink 8 Mbit/s (one camera).
- The radio is replayed from traces, not transmitted over the air.

## Backing up to GitHub

```bash
./sauver.sh "what changed"          # commit, pull --rebase, push
git pull --rebase origin main        # get work done on another machine
```

## Data and citation

- **Berlin V2X**: R. Hernangómez et al., "Berlin V2X: A Machine Learning Dataset from Multiple Vehicles and Radio Access Technologies," IEEE VTC2023-Spring. Data on IEEE DataPort, DOI [10.21227/8cj7-q373](https://doi.org/10.21227/8cj7-q373).
- **DoNext**: H. Schippers, M. Geis, S. Böcker and C. Wietfeld, "DoNext: An Open-Access Measurement Dataset for Machine Learning-Driven 5G Mobile Network Analysis," IEEE Transactions on Machine Learning in Communications and Networking, vol. 3, pp. 585–604, 2025, DOI [10.1109/TMLCN.2025.3564239](https://doi.org/10.1109/TMLCN.2025.3564239). Data: DOI [10.17877/TUDODATA-2026-T6MYPO](https://doi.org/10.17877/TUDODATA-2026-T6MYPO), CC BY 4.0.

The HERALD paper's citation will be added after publication.

## Licence and contact

No licence has been chosen yet: all rights reserved until then. free5GC, UERANSIM and SUMO keep their own licences and are not redistributed here.

Soukaina Khalil, Luxembourg Institute of Science and Technology (LIST).

The previous French README is kept as `README.fr.md`.
