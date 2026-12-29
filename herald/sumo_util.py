"""Outils SUMO : SUMO_HOME, binaires, réseau en boucle pour la ligne de navettes."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def ensure_sumo_home() -> str:
    if not os.environ.get("SUMO_HOME"):
        try:
            import sumo  # paquet pip eclipse-sumo

            os.environ["SUMO_HOME"] = sumo.SUMO_HOME
        except ImportError as e:
            raise RuntimeError("SUMO introuvable : installez eclipse-sumo (pip) ou définissez SUMO_HOME") from e
    return os.environ["SUMO_HOME"]


def binary(name: str) -> str:
    ensure_sumo_home()
    import sumolib

    return sumolib.checkBinary(name)


def build_loop_net(out_dir: Path, lap_length_m: float, edge_speed: float = 13.9) -> dict:
    """Ligne en boucle carrée de périmètre ~lap_length_m, sans liens internes (position = arête + abscisse)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    a = lap_length_m / 4.0
    nodes = [("n0", 0.0, 0.0), ("n1", a, 0.0), ("n2", a, a), ("n3", 0.0, a)]
    edges = [("e0", "n0", "n1"), ("e1", "n1", "n2"), ("e2", "n2", "n3"), ("e3", "n3", "n0")]
    nod = out_dir / "line.nod.xml"
    edg = out_dir / "line.edg.xml"
    net = out_dir / "line.net.xml"
    with open(nod, "w", encoding="utf-8") as f:
        f.write("<nodes>\n")
        for nid, x, y in nodes:
            f.write(f'  <node id="{nid}" x="{x:.2f}" y="{y:.2f}" type="priority"/>\n')
        f.write("</nodes>\n")
    with open(edg, "w", encoding="utf-8") as f:
        f.write("<edges>\n")
        for eid, fr, to in edges:
            f.write(f'  <edge id="{eid}" from="{fr}" to="{to}" numLanes="1" speed="{edge_speed}"/>\n')
        f.write("</edges>\n")
    cmd = [binary("netconvert"), "-n", str(nod), "-e", str(edg), "-o", str(net),
           "--no-internal-links", "true", "--no-turnarounds", "true", "--offset.disable-normalization", "true"]
    subprocess.run(cmd, check=True)

    import sumolib

    netobj = sumolib.net.readNet(str(net))
    order = [e[0] for e in edges]
    lengths = {eid: float(netobj.getEdge(eid).getLane(0).getLength()) for eid in order}
    offsets, acc = {}, 0.0
    for eid in order:
        offsets[eid] = acc
        acc += lengths[eid]
    return {"net": str(net), "edges": order, "lengths": lengths, "offsets": offsets, "lap_length_m": acc}


def write_run_files(run_dir: Path, info: dict, cfg: dict, n_shuttles: int, headway_s: float, laps: int,
                    step_s: float) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    sh = cfg["shuttle"]
    rou = run_dir / "routes.rou.xml"
    with open(rou, "w", encoding="utf-8") as f:
        f.write("<routes>\n")
        f.write(f'  <vType id="shuttle" accel="{sh["a_acc"]}" decel="{sh["a_e"]}" emergencyDecel="{float(sh["a_e"]) + 2}" '
                f'sigma="0" length="5" minGap="2.5" maxSpeed="{float(sh["v_max"]) + 0.5}" speedFactor="1" speedDev="0"/>\n')
        edges = " ".join(info["edges"])
        for i in range(int(n_shuttles)):
            # repeat = nombre de répétitions EN PLUS du premier tour
            f.write(f'  <vehicle id="sh{i}" type="shuttle" depart="{i * float(headway_s):.1f}" '
                    f'departPos="0" departSpeed="0" departLane="0">\n'
                    f'    <route edges="{edges}" repeat="{max(int(laps) - 1, 0)}"/>\n'
                    f'  </vehicle>\n')
        f.write("</routes>\n")
    cfg_file = run_dir / "run.sumocfg"
    with open(cfg_file, "w", encoding="utf-8") as f:
        f.write("<configuration>\n")
        f.write(f'  <input><net-file value="{info["net"]}"/><route-files value="{rou}"/></input>\n')
        f.write(f'  <time><begin value="0"/><step-length value="{step_s}"/></time>\n')
        f.write('  <processing><time-to-teleport value="-1"/></processing>\n')
        f.write('  <report><no-step-log value="true"/><no-warnings value="true"/></report>\n')
        f.write("</configuration>\n")
    return cfg_file
