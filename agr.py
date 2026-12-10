"""A tiny AGR layer on top of SPADE.

REUSED from FloodWatch (Dr. M. Zaghdoud, github.com/MontZ26/ai-course-mas-materials,
folder spade-floodwatch/agr.py), as allowed by the homework. Changes for PortBerth Radès:
  - time scale: 1 simulated minute = 0.05 s (a port works in hours, not minutes)
  - the log line also prints the ROLE (requirement R7) and the clock shows hh:mm
  - ordinary role messages use the ontology 'port' instead of 'fw'
  - log texts of the Organisation rewritten; the CdJ refusal prints the condition in words
  - GO event: the simulated clock starts only when all agents have joined (same run on slow and fast PCs)

 * Organisation  : an agent that keeps the groups, checks entry conditions (CdJ),
                   hands out the *provided* services, enforces "communication only inside a group"
                   and lets agents find the players of a role (agents address ROLES, not agents).
 * RoleAgent     : base class with play(), leave(), ask_org(), send_role(), ask_role().
Ontologies keep the SPADE templates disjoint:
   'agr'  requests to the Organisation   'rpc' replies (matched by thread)
   'port' ordinary role messages         'cnp' Contract-Net answers (matched by thread)
"""
import asyncio, json, time, uuid
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, OneShotBehaviour
from spade.message import Message
from spade.template import Template
from roles import ROLES

SIM_MIN = 0.05           # 1 simulated minute = 0.05 s of real time  (1 hour = 3 s)
T0 = time.time()
GO = asyncio.Event()     # set by main.py when every agent has joined: the scenario clock starts at T+00:00
STATS = {"messages": 0, "refused": 0}

def sim_now():            # simulated minutes since the start
    return (time.time() - T0) / SIM_MIN

def log(group, who, role, text, mark=" "):
    """one line per event: clock, mark, [group], agent, (role), text   (R7)"""
    m = int(sim_now())
    clock = f"T+{m//60:02d}:{m%60:02d}" if GO.is_set() else "setup  "
    g = ('[' + group + ']') if group else ''
    r = ('(' + role + ')') if role else ''
    print(f"[{clock}] {mark} {g:12s} {who:15s} {r:16s} {text}", flush=True)

def bare(jid): return str(jid).split("/")[0]
def j(msg): return json.loads(msg.body) if msg.body else {}

def mk(to, perf, ont, data, thread=None):
    STATS["messages"] += 1
    return Message(to=to, body=json.dumps(data), thread=thread,
                   metadata={"performative": perf, "ontology": ont})

class Organisation(Agent):
    """The AGR 'organisation manager'."""
    def __init__(self, jid, pw):
        super().__init__(jid, pw)
        self.members = {}        # (group, role) -> {jid: creds}

    class Serve(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)
            if not msg: return
            org, d, who = self.agent, j(msg), bare(msg.sender)
            op, tid = d["op"], msg.thread
            async def reply(perf, **data):
                await self.send(mk(who, perf, "rpc", data, tid))
            roles_of = lambda a: [(g, r) for (g, r), m in org.members.items() if a in m]
            groups_of = lambda a: {g for g, _ in roles_of(a)}
            if op == "request-role":
                key = (d["group"], d["role"]); spec = ROLES.get(key)
                if not spec:
                    return await reply("refuse", reason="unknown role")
                if not spec["cdj"](d.get("creds", {})):
                    STATS["refused"] += 1
                    log(d["group"], who.split("@")[0], d["role"], f"role REFUSED - entry condition (CdJ) not met: {spec.get('cdj_text','')}", "✗")
                    return await reply("refuse", reason="CdJ not satisfied")
                org.members.setdefault(key, {})[who] = d.get("creds", {})
                log(d["group"], who.split("@")[0], d["role"], "joins the group, plays the role", "+")
                await reply("agree", provided=spec["provided"], offered=spec["offered"])
            elif op == "leave-role":
                org.members.get((d["group"], d["role"]), {}).pop(who, None)
                log(d["group"], who.split("@")[0], d["role"], "leaves the role", "-")
                await reply("agree")
            elif op == "members":           # who plays <role> in <group>?  (caller must be in the group)
                if d["group"] not in groups_of(who):
                    STATS["refused"] += 1
                    log(d["group"], who.split("@")[0], "", f"wants to talk to the {d['role']} -> BLOCKED: not a member of [{d['group']}]", "✗")
                    return await reply("refuse", reason="not a member of the group")
                m = org.members.get((d["group"], d["role"]), {})
                await reply("inform", members=[{"jid": a, "creds": c} for a, c in m.items()])
            elif op == "plays":             # is <jid> playing <role> in <group>?  (CdU checks)
                ok = d["jid"] in org.members.get((d["group"], d["role"]), {})
                await reply("inform", plays=ok)
            elif op == "exclude":           # only the authority role of the group may exclude
                key = (d["group"], d["role"]); auth = ROLES[key].get("authority")
                if not auth or who not in org.members.get((d["group"], auth), {}):
                    return await reply("refuse", reason="not the authority of the role")
                org.members[key].pop(d["target"], None)
                log(d["group"], d["target"].split("@")[0], d["role"], f"EXCLUDED from the role by {who.split('@')[0]}", "-")
                await reply("agree")
            else:
                await reply("refuse", reason="unknown op")

    async def setup(self):
        self.add_behaviour(self.Serve(), Template(metadata={"ontology": "agr"}))

class RoleAgent(Agent):
    org_jid = "org@localhost"
    name = "?"
    def __init__(self, jid, pw, **kw):
        super().__init__(jid, pw)
        self.short = jid.split("@")[0]
        self.provided = {}                  # services provided by the roles currently played

    # ---- low level: one-shot behaviours so that every conversation has its own template
    async def _exchange(self, to, perf, ont, data, timeout=6):
        tid = uuid.uuid4().hex; fut = asyncio.get_running_loop().create_future()
        class Ex(OneShotBehaviour):
            async def run(self_):
                await self_.send(mk(to, perf, ont, data, tid))
                fut.set_result(await self_.receive(timeout=timeout))
        self.add_behaviour(Ex(), Template(thread=tid, metadata={"ontology": "rpc"}))
        m = await fut
        return (m.metadata.get("performative"), j(m)) if m else ("timeout", {})

    async def post(self, to, perf, data, ont="port", thread=None):
        class P(OneShotBehaviour):
            async def run(self_): await self_.send(mk(to, perf, ont, data, thread))
        self.add_behaviour(P())

    # ---- AGR primitives
    async def play(self, group, role, **creds):
        perf, d = await self._exchange(self.org_jid, "request", "agr",
                    {"op": "request-role", "group": group, "role": role, "creds": creds})
        if perf == "agree": self.provided.update(d["provided"])
        return perf == "agree"

    async def leave(self, group, role):
        await self._exchange(self.org_jid, "request", "agr", {"op": "leave-role", "group": group, "role": role})

    async def members(self, group, role):
        perf, d = await self._exchange(self.org_jid, "request", "agr", {"op": "members", "group": group, "role": role})
        return d.get("members", []) if perf == "inform" else None

    async def plays(self, who, group, role):
        _, d = await self._exchange(self.org_jid, "request", "agr", {"op": "plays", "jid": who, "group": group, "role": role})
        return d.get("plays", False)

    async def send_role(self, group, role, perf, data, thread=None, only=None):
        """Address a ROLE of a group (the Organisation finds the agents)."""
        ms = await self.members(group, role)
        if ms is None: return []
        sent = []
        for m in ms:
            if only and not only(m): continue
            await self.post(m["jid"], perf, dict(data, group=group, to_role=role, from_jid=str(self.jid)), thread=thread)
            sent.append(m["jid"]); 
        return sent

    async def ask_role(self, group, role, typ, data=None, timeout=6):
        ms = await self.members(group, role)
        if not ms: return None
        perf, d = await self._exchange(ms[0]["jid"], "request", "port", dict(data or {}, type=typ, group=group, to_role=role), timeout)
        return d

    # ---- generic inbox: subclasses implement handle(perf, data, msg)
    class Inbox(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)
            if msg: await self.agent.handle(msg.metadata.get("performative"), j(msg), msg)
    async def handle(self, perf, d, msg): pass
    def start_inbox(self):
        self.add_behaviour(self.Inbox(), Template(metadata={"ontology": "port"}))

    async def reply_rpc(self, msg, data, perf="inform"):
        await self.post(bare(msg.sender), perf, data, ont="rpc", thread=msg.thread)
