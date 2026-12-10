"""PortBerth Radès - SPADE prototype (Project 17).   Run:  python main.py   (needs: pip install spade)

Scenario (simulated, fixed seeds): 4 ships approach Radès, 3 inspected berths, 3 tugs, 1 pilot.
  - Salammbô (Ro-Ro, perishable goods) and Medjerda Star (containers) want berth B2 at the same time
    (priority rule + counter-proposal to Medjerda Star)
  - Zembra Trader has an engine problem and misses its slot: the berth timer releases it
  - Ghost Runner (no pre-arrival notice) and berth B4 (not inspected) are refused by the Organisation
"""
import asyncio, time, spade
import agr
from agr import Organisation, SIM_MIN, STATS, sim_now
from agents import Ship, AISStation, HarbourMaster, Berth, Tug, Pilot, hhmm

MAX_REAL_S = 100          # safety limit, the run normally ends after ~45 s


async def main():
    org = Organisation("org@localhost", "pw"); await org.start(auto_register=True)
    A = lambda cls, name, *a, **k: cls(f"{name}@localhost", "pw", *a, **k)
    hm = A(HarbourMaster, "harbourmaster")
    berths = [A(Berth, "b1", "B1", 200, 10.0, occupied_by=("Ulysse", 300)),   # a ferry already at B1 until 05:00
              A(Berth, "b2", "B2", 260, 13.0),
              A(Berth, "b3", "B3", 190, 10.0),
              A(Berth, "b4", "B4", 220, 11.0, inspected=False)]                 # refused: quay not inspected
    #            name             length draught cargo                 P  dist speed service max_wait seed
    ships = [A(Ship, "salammbo", "Salammbô",      190, 7.5,  "Ro-Ro perishable", 1, 40, 15, 240, 180, 171),
             A(Ship, "medjerda", "Medjerda Star", 230, 11.0, "containers",       2, 42.5, 17, 240, 360, 172),
             A(Ship, "kerkennah", "Kerkennah Bay", 170, 9.0, "containers",       2, 62, 14, 200, 240, 173),
             A(Ship, "zembra", "Zembra Trader",   160, 8.5,  "bulk (cereals)",   3, 46, 12, 180, 480, 174,
               breakdown=(200, 210, 0)),                                        # engine failure at 03:20, stopped 3 h 30
             A(Ship, "ghost", "Ghost Runner",     150, 7.0,  "unknown",          3, 25, 14, 120, 240, 175,
               notice=False)]                                                   # refused: no pre-arrival notice
    tugs = [A(Tug, "t1", 35, 10), A(Tug, "t2", 30, 15), A(Tug, "t3", 20, 5)]   # bollard pull (t), delay (min)
    fleet = [hm, A(AISStation, "ais"), A(Pilot, "pilot")] + berths + tugs + ships

    print("=== PortBerth Radès: the agents join their groups by playing roles ===")
    for a in fleet:
        await a.start(auto_register=True); await asyncio.sleep(0.05)
    await asyncio.sleep(2)                       # let every agent finish joining (slow PCs included)
    agr.T0 = time.time(); agr.GO.set()           # the scenario clock starts now: T+00:00
    print("\n=== Scenario starts: 4 ships approach Radès ===")

    t0 = time.time()
    real = [s for s in ships if s.notice]
    while time.time() - t0 < MAX_REAL_S and len(hm.done) < len(real):
        await asyncio.sleep(1)

    print(f"\n=== Final berth plan (simulated time {hhmm(sim_now())}) ===")
    print(f"  {'ship':15s} {'berth':5s} {'planned':13s} status")
    for name, p in sorted(hm.plan.items(), key=lambda x: x[1]["start"]):
        print(f"  {name:15s} {p['berth']:5s} {hhmm(p['start'])}-{hhmm(p['end'])}   {p['status']}")
    print("\n=== Final organisation ===")
    for (g, r), m in sorted(org.members.items()):
        if m: print(f"  {g:9s} {r:14s} <- {', '.join(x.split('@')[0] for x in m)}")
    ais = fleet[1]
    print(f"\nmessages exchanged: {STATS['messages']}   refusals / blocked by the Organisation: {STATS['refused']}")
    print(f"corrupted AIS frames removed: {ais.removed}   ships served: {len(hm.done)}/{len(real)}")
    for a in fleet: await a.stop()
    await org.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
