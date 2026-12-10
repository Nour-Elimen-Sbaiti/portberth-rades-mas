<div align="center">

# PortBerth Radès

**Multi-agent berth and tug allocation for the port of Radès**

![Python](https://img.shields.io/badge/Python-3.11%E2%80%933.14-3776AB?logo=python&logoColor=white)
![SPADE](https://img.shields.io/badge/SPADE-4.2-1F3A5F)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![Model](https://img.shields.io/badge/Organisation-AGR-6E5494)

</div>

---

## Overview

PortBerth Radès coordinates ship arrivals at a busy port. Autonomous agents track incoming vessels, plan arrivals, negotiate berth slots, resolve conflicts and assign tugs, so that every ship reaches a suitable quay.

The system is organised with the **AGR** model (Agent–Group–Role) and implemented with **[SPADE](https://spade-mas.readthedocs.io)**, a Python multi-agent platform based on XMPP.

## Features

- **Role-based organisation:** 3 groups, 6 roles, entry conditions enforced by an Organisation agent
- **Berth Contract Net:** parallel negotiations on time slots, with priority-based conflict resolution and counter-proposals
- **Towage Contract Net:** tug selection by bollard pull and availability, plus pilot request
- **Berth state machine:** `FREE → RESERVED → OCCUPIED`, with an automatic no-show timer
- **Sensor filtering:** corrupted AIS positions are detected and discarded
- **Reproducible runs:** fixed random seeds and a scenario clock that starts once all agents are ready

## Quick start

### Docker

```bash
docker build -t portberth-rades .
docker run --rm portberth-rades
```

### Python

Requires Python 3.11–3.14.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

A full run takes about 45 seconds and uses SPADE's embedded XMPP server. No external service is needed.

## Architecture

![AGR diagram](diagrams/agr.png)

| Group | Roles | Responsibility |
|---|---|---|
| **Arrivals** | Ship, AISStation, HarbourMaster | Track vessels and estimate arrival times |
| **Berthing** | HarbourMaster, Berth | Allocate quay slots |
| **Towage** | HarbourMaster, Tug, Pilot | Bring ships alongside |

The **HarbourMaster** is the only agent in all three groups. Agents address **roles, not agents**, and the Organisation agent refuses any lookup outside the caller's groups.

| Role | Entry condition | Offered services |
|---|---|---|
| Ship | IMO number and pre-arrival notice | AIS position, answer to counter-proposals |
| AISStation | Working AIS antenna | Filtered traffic picture |
| HarbourMaster | Appointed by the port authority | Planning, arbitration, contract management |
| Berth | Quay inspected this year | Slot proposals, status reports |
| Tug | Valid towage certificate | Towage offers, status reports |
| Pilot | Pilot licence for Radès | Pilotage |

## Protocols

### Berth allocation

![Sequence diagram](diagrams/sequence_berth_cnp.png)

`cfp` → `propose` / `refuse` → `accept-proposal` / `reject-proposal`

When two ships compete for the same berth, the higher-priority ship wins, and the other receives a counter-proposal it can accept or refuse.

### Berth lifecycle

![State diagram](diagrams/state_berth.png)

A reserved berth waits two hours for its ship. If the ship does not arrive, the slot is released and the ship is re-planned.

### Message routing

Each conversation has its own thread, and each message type has its own ontology, so that SPADE templates never overlap.

| Ontology | Purpose |
|---|---|
| `agr` | Organisation requests |
| `port` | Role messages (cfp, accept, reject, inform) |
| `cnp` | Contract Net replies and status reports |
| `rpc` | Request replies |
| `berth-ops` | Berth state-machine events |

## Example run

```
[T+02:00] ⚔ [Berthing]   harbourmaster   (HarbourMaster)  CONFLICT: Salammbô and Medjerda Star both want B2 -> priority to Salammbô
[T+02:01] → [Arrivals]   harbourmaster   (HarbourMaster)  counter-proposal -> Medjerda Star: B2 at 06:50
[T+02:01] ← [Arrivals]   medjerda        (Ship)           counter-proposal B2 at 06:50 (wait 4.2 h) -> ACCEPTS
[T+03:20] ! [Arrivals]   zembra          (Ship)           ENGINE FAILURE, speed 0 kn
[T+06:00] ⏱ [Berthing]   b3              (Berth)          Zembra Trader did not come within 120 min -> NO-SHOW, slot released
```

```
messages exchanged: 956   refusals / blocked by the Organisation: 3
corrupted AIS frames removed: 4   ships served: 4/4
```

The complete log of a run is in [`run_log.txt`](run_log.txt).

## Project structure

```
.
├── main.py             # Scenario setup and execution
├── agents.py           # Ship, AISStation, HarbourMaster, Berth, Tug, Pilot
├── roles.py            # Role catalogue and entry conditions
├── agr.py              # AGR layer: Organisation agent and RoleAgent base class
├── requirements.txt
├── Dockerfile
├── run_log.txt         # Log of a complete run
└── diagrams/           # AGR, sequence and state diagrams (Mermaid + PNG)
```

## Credits

The AGR layer (`agr.py`) is adapted from the FloodWatch case study ([MontZ26/ai-course-mas-materials](https://github.com/MontZ26/ai-course-mas-materials)).
