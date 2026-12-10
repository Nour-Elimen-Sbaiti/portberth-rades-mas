"""The agents of PortBerth Radès.

Chain of the system (sense -> analyse -> decide -> act):
  Ship --AIS position--> AISStation --filtered traffic picture--> HarbourMaster      [Arrivals]
  HarbourMaster --hourly planning round: Contract Net on time slots--> Berths         [Berthing]
      (conflict when two ships want the same berth: priority rule + counter-proposal to the loser)
  Berth (FSM: FREE -> RESERVED -> OCCUPIED -> FREE, no-show timer) --ready--> HarbourMaster
  HarbourMaster --Contract Net--> Tugs, --request--> Pilot, then the ship is moored     [Towage]
"""
import asyncio, random, time, uuid
from spade.behaviour import CyclicBehaviour, OneShotBehaviour, PeriodicBehaviour, FSMBehaviour, State
from spade.template import Template
import agr
from agr import RoleAgent, SIM_MIN, sim_now, log, bare, j, mk

TICK = 10 * SIM_MIN          # AIS report every 10 simulated minutes
PLAN_EVERY = 60 * SIM_MIN    # the HarbourMaster makes a berth plan every hour
WINDOW_NM = 20               # a ship is planned when it is closer than 20 nautical miles
GRACE = 120                  # no-show timer: a reserved berth waits 2 h for its ship
UKC = 1.0                    # under-keel clearance: depth >= draught + 1 m
MARGIN = 10                  # length margin at the quay: berth length >= ship length + 10 m


def hhmm(t):
    t = int(t); return f"{t//60:02d}:{t%60:02d}"


def overlap(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


# ====================================================================== shared helpers
class PortAgent(RoleAgent):
    """RoleAgent + a Contract-Net helper (cfp to every player of a role, answers collected by thread)."""

    async def cnp(self, group, role, data, wait_min=5):
        members = await self.members(group, role) or []
        tid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()

        class Cfp(OneShotBehaviour):
            async def run(s):
                for m in members:
                    await s.send(mk(m["jid"], "cfp", "port", dict(data, type="cfp", group=group), tid))
                answers, deadline = [], time.time() + wait_min * SIM_MIN
                while len(answers) < len(members):
                    m = await s.receive(timeout=max(0.05, deadline - time.time()))
                    if not m: break
                    answers.append((m.metadata["performative"], bare(m.sender), j(m)))
                fut.set_result(answers)
        self.add_behaviour(Cfp(), Template(thread=tid, metadata={"ontology": "cnp"}))
        return tid, await fut

    def listen(self, tid, n, timeout_min, group, role, about):
        """follow n status messages of a conversation (added BEFORE the accept is sent)"""
        fut = asyncio.get_running_loop().create_future()

        class Listen(OneShotBehaviour):
            async def run(s):
                got = []
                while len(got) < n:
                    m = await s.receive(timeout=timeout_min * SIM_MIN)
                    if not m: break
                    got.append((bare(m.sender), j(m)))
                    log(group, bare(m.sender).split("@")[0], role, f"{about}: {j(m)['status']}", "▶")
                fut.set_result(got)
        self.add_behaviour(Listen(), Template(thread=tid, metadata={"ontology": "cnp"}))
        return fut


# ====================================================================== Arrivals
class Ship(PortAgent):
    """A ship approaching Radès. Sends its AIS position every 10 min, answers counter-proposals."""

    def __init__(self, jid, pw, name, length, draught, cargo, priority, dist, speed,
                 service, max_wait, seed, imo=True, notice=True, breakdown=None):
        super().__init__(jid, pw)
        self.name, self.length, self.draught, self.cargo, self.priority = name, length, draught, cargo, priority
        self.dist, self.speed, self.service, self.max_wait = dist, speed, service, max_wait
        self.imo, self.notice, self.breakdown = imo, notice, breakdown   # breakdown = (at_min, for_min, slow_speed)
        self.rng = random.Random(seed)                                  # one fixed seed per ship (R6)
        self.moored, self.broken = False, False

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s):
                ok = await ag.play("Arrivals", "Ship", name=ag.name, length=ag.length, draught=ag.draught,
                                   cargo=ag.cargo, priority=ag.priority, service=ag.service,
                                   imo=ag.imo, pre_arrival_notice=ag.notice)
                if not ok: return
                await agr.GO.wait()                       # start sailing when the scenario clock starts
                ag.add_behaviour(Ship.Sail(period=TICK))
        self.add_behaviour(Boot())

    class Sail(PeriodicBehaviour):
        async def run(s):
            a = s.agent
            if a.moored: return
            now = sim_now(); speed = a.speed
            if a.breakdown:
                at, dur, slow = a.breakdown
                if at <= now < at + dur:
                    speed = slow
                    if not a.broken:
                        a.broken = True
                        log("Arrivals", a.short, "Ship", f"{a.name}: ENGINE FAILURE, speed {slow} kn (repair {dur//60} h {dur%60:02d})", "!")
                elif a.broken and now >= at + dur:
                    a.broken = False
                    log("Arrivals", a.short, "Ship", f"{a.name}: engine repaired, back to {a.speed} kn", "~")
            a.dist = max(0.0, a.dist - speed * 10 / 60)
            reported = a.dist
            if a.rng.random() < 0.04 and a.dist > 3:                    # a corrupted AIS frame (fixed seed)
                reported = a.dist + a.rng.choice([-1, 1]) * a.rng.uniform(15, 40)
            await a.send_role("Arrivals", "AISStation", "inform",
                              {"type": "ais", "ship": a.name, "dist": round(reported, 1), "speed": speed})

    async def handle(self, perf, d, msg):
        typ = d.get("type")
        if perf == "propose" and typ == "counterProposal":          # from the HarbourMaster
            wait = d["start"] - d["eta"]
            ok = wait <= self.max_wait
            log("Arrivals", self.short, "Ship",
                f"{self.name}: counter-proposal {d['berth']} at {hhmm(d['start'])} (wait {wait/60:.1f} h) -> "
                + ("ACCEPTS" if ok else f"REFUSES (max wait {self.max_wait/60:.0f} h)"), "←")
            await self.reply_rpc(msg, {"ship": self.name}, "accept-proposal" if ok else "reject-proposal")
        elif typ == "assigned":
            log("Arrivals", self.short, "Ship", f"{self.name}: berth {d['berth']} assigned, slot {hhmm(d['start'])}-{hhmm(d['end'])}", "✉")
        elif typ == "released":
            log("Arrivals", self.short, "Ship", f"{self.name}: informed that its slot was released (no-show)", "✉")
        elif typ == "moored":
            self.moored = True
            log("Arrivals", self.short, "Ship", f"{self.name}: all fast at {d['berth']}, unloading starts", "⚓")


class AISStation(PortAgent):
    """Shore AIS receiver (simulated sensor): removes impossible positions, sends a traffic picture."""

    def __init__(self, jid, pw):
        super().__init__(jid, pw)
        self.last = {}           # ship -> (dist, speed, t)
        self.removed = 0

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s):
                await ag.play("Arrivals", "AISStation", antenna_ok=True)
                await agr.GO.wait()
                ag.add_behaviour(AISStation.Picture(period=TICK, start_at=None))
        self.add_behaviour(Boot())

    async def handle(self, perf, d, msg):
        if d.get("type") != "ais": return
        ship, dist, now = d["ship"], d["dist"], sim_now()
        if ship in self.last:
            old, _, t = self.last[ship]
            max_move = 30 * max(now - t, 10) / 60 + 2                # nobody sails faster than 30 kn here
            if abs(dist - old) > max_move:
                self.removed += 1
                log("Arrivals", "ais", "AISStation", f"{ship}: impossible jump {old} -> {dist} NM, frame REMOVED", "✗")
                return
        self.last[ship] = (dist, d["speed"], now)

    class Picture(PeriodicBehaviour):
        async def run(s):
            a = s.agent
            if not a.last: return
            pic = {sh: {"dist": dv, "speed": sp} for sh, (dv, sp, _) in a.last.items()}
            await a.send_role("Arrivals", "HarbourMaster", "inform", {"type": "traffic", "picture": pic})


# ====================================================================== the HarbourMaster (3 groups)
class HarbourMaster(PortAgent):
    """Decision agent. Analyses the traffic, runs the berth Contract Net, solves conflicts,
       then organises the towage (Contract Net with the tugs + request to the pilot)."""

    def __init__(self, jid, pw):
        super().__init__(jid, pw)
        self.picture, self.ships = {}, {}       # traffic picture; ship name -> creds (+ jid)
        self.plan = {}                          # ship -> {berth, berth_jid, start, end, status}
        self.planning = False
        self.done = []

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s):
                for g in ("Arrivals", "Berthing", "Towage"):
                    await ag.play(g, "HarbourMaster", port_authority=True)
                await agr.GO.wait()
                ag.add_behaviour(HarbourMaster.Round(period=PLAN_EVERY))
        self.add_behaviour(Boot())

    # ---------------------------------------------------------- sense -> analyse
    async def handle(self, perf, d, msg):
        typ = d.get("type")
        if typ == "traffic":
            self.picture = d["picture"]
            await self.check_manoeuvres()
        elif typ == "ready":                                     # a berth is free and waits for its ship
            p = self.plan.get(d["ship"])
            if p: p["status"] = "ready"; p["berth_jid"] = d["from_jid"]
        elif typ == "noshow":                                    # the berth timer expired
            p = self.plan.pop(d["ship"], None)
            log("Berthing", "harbourmaster", "HarbourMaster", f"{d['ship']} missed its slot at {d['berth']} -> will be re-planned", "↻")
            if d["ship"] in self.ships:
                await self.post(self.ships[d["ship"]]["jid"], "inform", {"type": "released"})
        elif typ == "free":
            if d["ship"] in self.plan:
                self.plan[d["ship"]]["status"] = "left"; self.done.append(d["ship"])

    class Round(PeriodicBehaviour):
        async def run(s):
            a = s.agent
            if a.planning: return
            a.planning = True
            try: await a.planning_round()
            finally: a.planning = False

    async def planning_round(self):
        for m in await self.members("Arrivals", "Ship") or []:
            self.ships[m["creds"]["name"]] = dict(m["creds"], jid=m["jid"])
        now, cands = sim_now(), []
        for name, pos in self.picture.items():
            if name in self.plan or name not in self.ships or pos["dist"] > WINDOW_NM: continue
            if pos["speed"] <= 0 and pos["dist"] > 1:               # stopped at sea: no ETA, plan it later
                log("Arrivals", "harbourmaster", "HarbourMaster", f"{name} is stopped at sea ({pos['dist']} NM) -> not planned this round", "…")
                continue
            eta = now + (pos["dist"] / pos["speed"] * 60 if pos["speed"] > 0 else 0)
            cands.append(dict(self.ships[name], ship=name, eta=round(eta), dist=pos["dist"]))
        if not cands: return
        log("Arrivals", "harbourmaster", "HarbourMaster", "planning round: " + ", ".join(
            f"{c['ship']} ({c['dist']} NM, ETA {hhmm(c['eta'])})" for c in cands), "▣")
        # ------------------------------------------------ decide: one Contract Net per ship, in parallel
        res = await asyncio.gather(*[self.cnp("Berthing", "Berth",
                    {"ship": c["ship"], "length": c["length"], "draught": c["draught"],
                     "eta": c["eta"], "service": c["service"]}) for c in cands])
        offers = {}
        for c, (tid, answers) in zip(cands, res):
            props = []
            for perf, who, d in answers:
                if perf == "propose":
                    props.append(dict(d, jid=who, tid=tid))
                    log("Berthing", who.split("@")[0], "Berth", f"propose {c['ship']}: {hhmm(d['start'])}-{hhmm(d['end'])} (spare {d['spare']} m)", "←")
                else:
                    log("Berthing", who.split("@")[0], "Berth", f"refuse {c['ship']}: {d.get('why')}", "←")
            props.sort(key=lambda p: (p["start"], p["spare"]))
            offers[c["ship"]] = (c, tid, props)
        # ------------------------------------------------ conflict: two ships, same berth, overlapping slots
        chosen, losers = {}, []
        for name in sorted(offers, key=lambda n: (offers[n][0]["priority"], offers[n][0]["eta"])):
            c, tid, props = offers[name]
            ok = [p for p in props if not any(q["berth"] == p["berth"] and overlap(p, q) for q in chosen.values())]
            if props and (not ok or ok[0] is not props[0]):
                rival = next(n for n, q in chosen.items() if q["berth"] == props[0]["berth"] and overlap(props[0], q))
                log("Berthing", "harbourmaster", "HarbourMaster",
                    f"CONFLICT: {rival} and {name} both want {props[0]['berth']} at {hhmm(props[0]['start'])} -> priority to {rival} "
                    f"({offers[rival][0]['cargo']}, P{offers[rival][0]['priority']}) over {name} ({c['cargo']}, P{c['priority']})", "⚔")
            if ok and ok[0]["start"] - c["eta"] <= 30:
                chosen[name] = ok[0]
            elif props:
                losers.append(name)       # its slot is taken or too late: it gets a counter-proposal
            else:
                log("Berthing", "harbourmaster", "HarbourMaster", f"no berth can take {name} -> stays at anchorage", "!")
        for name, (c, tid, props) in offers.items():                 # accept the chosen slot, reject the others
            for p in props:
                win = chosen.get(name) is p
                await self.post(p["jid"], "accept-proposal" if win else "reject-proposal",
                                {"ship": name, "start": p["start"], "end": p["end"]}, thread=tid)
                if win:
                    log("Berthing", "harbourmaster", "HarbourMaster", f"accept-proposal -> {p['berth']} for {name}", "✔")
                    await self.assign(name, p)
        await asyncio.sleep(1 * SIM_MIN)
        for name in losers:                                          # counter-proposal: a new cfp, then ask the ship
            await self.counter(offers[name][0])

    async def counter(self, c):
        tid, answers = await self.cnp("Berthing", "Berth", {"ship": c["ship"], "length": c["length"],
                                      "draught": c["draught"], "eta": c["eta"], "service": c["service"]})
        props = sorted([dict(d, jid=w) for p, w, d in answers if p == "propose"], key=lambda p: (p["start"], p["spare"]))
        best, perf = (props[0] if props else None), None
        if best:
            log("Arrivals", "harbourmaster", "HarbourMaster", f"counter-proposal -> {c['ship']}: {best['berth']} at {hhmm(best['start'])}", "→")
            perf, _ = await self._exchange(c["jid"], "propose", "port",
                        {"type": "counterProposal", "berth": best["berth"], "start": best["start"], "eta": c["eta"]})
        for p in props:
            win = best is p and perf == "accept-proposal"
            await self.post(p["jid"], "accept-proposal" if win else "reject-proposal",
                            {"ship": c["ship"], "start": p["start"], "end": p["end"]}, thread=tid)
            if win:
                log("Berthing", "harbourmaster", "HarbourMaster", f"accept-proposal -> {p['berth']} for {c['ship']}", "✔")
                await self.assign(c["ship"], p)

    async def assign(self, name, p):
        self.plan[name] = dict(berth=p["berth"], berth_jid=p["jid"], start=p["start"], end=p["end"], status="planned")
        await self.post(self.ships[name]["jid"], "inform", {"type": "assigned", "berth": p["berth"], "start": p["start"], "end": p["end"]})

    # ---------------------------------------------------------- act: towage
    async def check_manoeuvres(self):
        for name, p in self.plan.items():
            pos = self.picture.get(name)
            if p["status"] == "ready" and pos and pos["dist"] <= 1:
                p["status"] = "manoeuvre"
                self.add_behaviour(self.Manoeuvre(name))

    class Manoeuvre(OneShotBehaviour):
        def __init__(self, ship): super().__init__(); self.ship = ship

        async def run(s):
            a, name = s.agent, s.ship
            p, info = a.plan[name], a.ships[name]
            n, pull = (2, 30) if info["length"] >= 200 else (1, 25)
            log("Towage", "harbourmaster", "HarbourMaster", f"{name} at the pilot station, {p['berth']} ready -> cfp {n} tug(s) >= {pull} t", "→")
            tid, answers = await a.cnp("Towage", "Tug", {"ship": name, "pull": pull, "berth": p["berth"]}, wait_min=4)
            props = []
            for perf, who, d in answers:
                if perf == "propose":
                    props.append((d["delay"], who)); log("Towage", who.split("@")[0], "Tug", f"propose {name}: {d['pull']} t, alongside in {d['delay']} min", "←")
                else: log("Towage", who.split("@")[0], "Tug", f"refuse {name}: {d.get('why')}", "←")
            props.sort()
            if len(props) < n:
                for _, who in props: await a.post(who, "reject-proposal", {"ship": name}, thread=tid)
                log("Towage", "harbourmaster", "HarbourMaster", f"not enough tugs for {name} -> retry in 10 min", "!")
                p["status"] = "ready"; return
            perf, d = await a.ask_pilot(name, p["berth"])
            if perf != "agree":
                for _, who in props: await a.post(who, "reject-proposal", {"ship": name}, thread=tid)
                log("Towage", "harbourmaster", "HarbourMaster", f"pilot not available for {name} -> retry in 10 min", "!")
                p["status"] = "ready"; return
            chosen = props[:n]
            status = a.listen(tid, 3 * n, 60, "Towage", "Tug", name)   # listen BEFORE accepting
            for k, (delay, who) in enumerate(props):
                win = k < n
                await a.post(who, "accept-proposal" if win else "reject-proposal", {"ship": name, "berth": p["berth"]}, thread=tid)
                log("Towage", "harbourmaster", "HarbourMaster", f"{'accept' if win else 'reject'}-proposal -> {who.split('@')[0]}", "✔" if win else "✘")
            await status
            await a.post(p["berth_jid"], "inform", {"type": "moored", "ship": name}, ont="berth-ops")
            await a.post(info["jid"], "inform", {"type": "moored", "berth": p["berth"]})
            p["status"] = "moored"
            log("Berthing", "harbourmaster", "HarbourMaster", f"{name} MOORED at {p['berth']} (planned {hhmm(p['start'])}, real {hhmm(sim_now())})", "⚓")

    async def ask_pilot(self, ship, berth):
        ms = await self.members("Towage", "Pilot")
        if not ms: return "timeout", {}
        log("Towage", "harbourmaster", "HarbourMaster", f"request pilot for {ship} -> {berth}", "→")
        return await self._exchange(ms[0]["jid"], "request", "port", {"type": "pilotage", "ship": ship, "berth": berth})


# ====================================================================== Berthing
class Berth(PortAgent):
    """A quay. Proposes the first free slot that fits the ship; its physical state is an FSM."""

    def __init__(self, jid, pw, name, length, depth, inspected=True, occupied_by=None):
        super().__init__(jid, pw)
        self.name, self.length, self.depth, self.inspected = name, length, depth, inspected
        self.slots, self.pending = [], {}            # accepted reservations; thread -> proposal
        self.current = None
        if occupied_by:                              # a ship already at the quay when the run starts
            ship, until = occupied_by
            self.current = {"ship": ship, "start": 0, "end": until, "state": "occupied"}
            self.slots.append(self.current)

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s):
                ok = await ag.play("Berthing", "Berth", berth=ag.name, inspected=ag.inspected)
                if not ok: return
                fsm = FSMBehaviour()
                fsm.add_state("FREE", Berth.Free(), initial=ag.current is None)
                fsm.add_state("RESERVED", Berth.Reserved())
                fsm.add_state("OCCUPIED", Berth.Occupied(), initial=ag.current is not None)
                for a, b in [("FREE", "FREE"), ("FREE", "RESERVED"), ("RESERVED", "OCCUPIED"),
                             ("RESERVED", "FREE"), ("OCCUPIED", "FREE")]:
                    fsm.add_transition(a, b)
                if ag.name == "B3":                  # R3: a Berth tries to reach the Pilot directly
                    await asyncio.sleep(0.5)
                    r = await ag.members("Towage", "Pilot")
                    log("Berthing", "b3", "Berth", "tried to call the Pilot directly -> "
                        + ("allowed?!" if r is not None else "BLOCKED by the Organisation (Towage is not its group)"), "·")
                await agr.GO.wait()
                ag.add_behaviour(fsm, Template(metadata={"ontology": "berth-ops"}))
        self.add_behaviour(Boot())

    # ---------------------------------------------------------- Contract Net participant
    def first_slot(self, eta, service):
        start = eta
        for s in sorted(self.slots, key=lambda s: s["start"]):
            if start < s["end"] and s["start"] < start + service:
                start = s["end"]
        return start

    async def handle(self, perf, d, msg):
        to, tid = bare(msg.sender), msg.thread
        if perf == "cfp":
            if self.length < d["length"] + MARGIN:
                return await self.post(to, "refuse", {"why": f"quay {self.length} m < ship {d['length']} m + {MARGIN} m margin"}, ont="cnp", thread=tid)
            if self.depth < d["draught"] + UKC:
                return await self.post(to, "refuse", {"why": f"depth {self.depth} m < draught {d['draught']} + {UKC} m"}, ont="cnp", thread=tid)
            start = max(self.first_slot(d["eta"], d["service"]), int(sim_now()))
            prop = {"berth": self.name, "start": start, "end": start + d["service"], "spare": self.length - d["length"]}
            self.pending[tid] = dict(prop, ship=d["ship"])
            await self.post(to, "propose", prop, ont="cnp", thread=tid)
        elif perf == "accept-proposal":
            p = self.pending.pop(tid, None)
            if p: self.slots.append({"ship": p["ship"], "start": p["start"], "end": p["end"]})
        elif perf == "reject-proposal":
            self.pending.pop(tid, None)

    def next_slot(self):
        future = [s for s in self.slots if s is not self.current and s.get("state") is None]
        return min(future, key=lambda s: s["start"]) if future else None

    # ---------------------------------------------------------- FSM (R5): FREE -> RESERVED -> OCCUPIED
    class Free(State):
        async def run(s):
            a = s.agent; nxt = a.next_slot()
            if nxt and sim_now() >= nxt["start"] - 30:
                nxt["state"] = "reserved"; a.current = nxt
                nxt["deadline"] = max(nxt["start"], sim_now()) + GRACE
                log("Berthing", a.short, "Berth", f"state FREE -> RESERVED for {nxt['ship']} (no-show timer until {hhmm(nxt['deadline'])})", "◆")
                await a.send_role("Berthing", "HarbourMaster", "inform", {"type": "ready", "ship": nxt["ship"], "berth": a.name})
                s.set_next_state("RESERVED")
            else:
                await asyncio.sleep(2 * SIM_MIN); s.set_next_state("FREE")

    class Reserved(State):
        async def run(s):
            a = s.agent; cur = a.current
            while True:
                left = (cur["deadline"] - sim_now()) * SIM_MIN
                msg = await s.receive(timeout=max(0.01, left))
                if msg is None:                                  # timer expired: NO-SHOW
                    log("Berthing", a.short, "Berth", f"⏱ {cur['ship']} did not come within {GRACE} min -> NO-SHOW, slot released; RESERVED -> FREE", "⏱")
                    a.slots.remove(cur); a.current = None
                    await a.send_role("Berthing", "HarbourMaster", "inform", {"type": "noshow", "ship": cur["ship"], "berth": a.name})
                    return s.set_next_state("FREE")
                d = j(msg)
                if d.get("type") == "moored" and d.get("ship") == cur["ship"]:
                    cur["end"] = max(cur["end"], sim_now() + (cur["end"] - cur["start"]))   # real stay = service time
                    log("Berthing", a.short, "Berth", f"state RESERVED -> OCCUPIED by {cur['ship']} until {hhmm(cur['end'])}", "◆")
                    return s.set_next_state("OCCUPIED")

    class Occupied(State):
        async def run(s):
            a = s.agent; cur = a.current
            await asyncio.sleep(max(0, cur["end"] - sim_now()) * SIM_MIN)
            log("Berthing", a.short, "Berth", f"{cur['ship']} leaves; state OCCUPIED -> FREE", "◆")
            cur["state"] = "done"; a.current = None
            await a.send_role("Berthing", "HarbourMaster", "inform", {"type": "free", "ship": cur["ship"], "berth": a.name})
            s.set_next_state("FREE")


# ====================================================================== Towage
class Tug(PortAgent):
    def __init__(self, jid, pw, pull, delay, certified=True):
        super().__init__(jid, pw)
        self.pull, self.delay, self.certified, self.busy = pull, delay, certified, False

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s): await ag.play("Towage", "Tug", certified=ag.certified, pull=ag.pull)
        self.add_behaviour(Boot())

    async def handle(self, perf, d, msg):
        to, tid = bare(msg.sender), msg.thread
        if perf == "cfp":
            if self.busy: await self.post(to, "refuse", {"why": "busy with another ship"}, ont="cnp", thread=tid)
            elif self.pull < d["pull"]: await self.post(to, "refuse", {"why": f"bollard pull {self.pull} t < {d['pull']} t"}, ont="cnp", thread=tid)
            else: await self.post(to, "propose", {"pull": self.pull, "delay": self.delay}, ont="cnp", thread=tid)
        elif perf == "accept-proposal":
            self.busy = True; ag = self

            class Job(OneShotBehaviour):
                async def run(s):
                    for st, dt in (("made fast to the ship", ag.delay), ("pushing to " + d["berth"], 15), ("done, back to base", 15)):
                        await asyncio.sleep(dt * SIM_MIN)
                        await s.send(mk(to, "inform", "cnp", {"status": st}, tid))
                    ag.busy = False
            self.add_behaviour(Job())


class Pilot(PortAgent):
    """Represents the human harbour pilot: agrees or refuses (busy) to bring a ship in."""

    def __init__(self, jid, pw):
        super().__init__(jid, pw); self.busy_until = -1

    async def setup(self):
        self.start_inbox(); ag = self

        class Boot(OneShotBehaviour):
            async def run(s): await ag.play("Towage", "Pilot", licence_rades=True)
        self.add_behaviour(Boot())

    async def handle(self, perf, d, msg):
        if d.get("type") != "pilotage": return
        if sim_now() < self.busy_until:
            log("Towage", "pilot", "Pilot", f"refuse {d['ship']}: already on board another ship until {hhmm(self.busy_until)}", "✘")
            return await self.reply_rpc(msg, {"why": "busy"}, "refuse")
        self.busy_until = sim_now() + 45
        log("Towage", "pilot", "Pilot", f"agree: boards {d['ship']} with {self.provided.get('pilot_boat')} -> {d['berth']}", "✔")
        await self.reply_rpc(msg, {"ship": d["ship"]}, "agree")
