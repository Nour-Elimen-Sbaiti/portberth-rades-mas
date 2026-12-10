"""AGR role catalogue of PortBerth Radès: one entry per (group, role).

  cdj       : entry condition, checked by the Organisation when an agent asks for the role
  cdj_text  : the same condition in words (printed when a role is refused)
  offered   : services the role gives to the other roles of its group
  provided  : services the port gives to the agent WHILE it plays the role (lost when it leaves)
  authority : role of the same group allowed to exclude a player

3 groups, 6 roles:
  Arrivals  : AISStation, Ship, HarbourMaster        (sensing + analysis)
  Berthing  : HarbourMaster, Berth                   (decision: who gets which quay, when)
  Towage    : HarbourMaster, Tug, Pilot              (action: bring the ship to the quay)
The HarbourMaster plays a role in the three groups: it is the only bridge between them.
"""

def has(*keys):
    return lambda c: all(c.get(k) for k in keys)

ROLES = {
    # ---------------------------------------------------------------- Arrivals
    ("Arrivals", "HarbourMaster"): dict(
        cdj=has("port_authority"), cdj_text="appointed by the port authority (OMMP)",
        offered=["arrivalPlan", "berthAssignment", "counterProposal"],
        provided={"vts_console": "VTS-Rades"}),
    ("Arrivals", "AISStation"): dict(
        cdj=has("antenna_ok"), cdj_text="working AIS antenna",
        offered=["traffic picture (filtered AIS positions)"],
        provided={"time_reference": "GPS"}, authority="HarbourMaster"),
    ("Arrivals", "Ship"): dict(
        cdj=has("imo", "pre_arrival_notice"),
        cdj_text="IMO number + pre-arrival notice sent 24 h before",
        offered=["AIS position", "accept / refuse a counter-proposal"],
        provided={"vhf_channel": 12}, authority="HarbourMaster"),
    # ---------------------------------------------------------------- Berthing
    ("Berthing", "HarbourMaster"): dict(
        cdj=has("port_authority"), cdj_text="appointed by the port authority (OMMP)",
        offered=["cfp", "accept-proposal", "reject-proposal", "conflict arbitration"],
        provided={"berth_plan": "rades_berth_plan"}),
    ("Berthing", "Berth"): dict(
        cdj=has("inspected"), cdj_text="quay inspected this year (fenders, bollards)",
        offered=["propose a time slot", "refuse", "report moored / free / no-show"],
        provided={}, authority="HarbourMaster"),
    # ---------------------------------------------------------------- Towage
    ("Towage", "HarbourMaster"): dict(
        cdj=has("port_authority"), cdj_text="appointed by the port authority (OMMP)",
        offered=["cfp", "accept-proposal", "reject-proposal", "request pilot"],
        provided={}),
    ("Towage", "Tug"): dict(
        cdj=has("certified"), cdj_text="valid towage certificate",
        offered=["propose (bollard pull, delay)", "refuse", "status reports"],
        provided={"port_radio": "VHF 14"}, authority="HarbourMaster"),
    ("Towage", "Pilot"): dict(
        cdj=has("licence_rades"), cdj_text="pilot licence for the port of Radès",
        offered=["agree / refuse to pilot", "manoeuvre report"],
        provided={"pilot_boat": "Pilot-1"}),
}
