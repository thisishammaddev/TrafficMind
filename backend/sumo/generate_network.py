"""Generate the SUMO network + routes for TrafficMind's real SUMO engine.

Run once on a machine with Eclipse SUMO installed:

    python generate_network.py

It uses SUMO's own tools (netgenerate / netconvert + a small route writer)
to build a 2x2 grid of signalised junctions in this folder:
    grid.net.xml   — the road network (4 junctions, traffic lights)
    grid.rou.xml   — car flows on every approach road
    grid.sumocfg   — the config TraCI loads

The Python engine in app/engine.py models the exact same 2x2 grid, so both
engines show the same city on the dashboard.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    sumo_home = os.environ.get("SUMO_HOME", "")
    tools = os.path.join(sumo_home, "tools") if sumo_home else ""
    if tools and tools not in sys.path:
        sys.path.append(tools)

    # 1) Plain-text node/edge files -> netconvert (full control, no guessing)
    nodes = os.path.join(HERE, "grid.nod.xml")
    edges = os.path.join(HERE, "grid.edg.xml")
    conns = os.path.join(HERE, "grid.con.xml")
    types = os.path.join(HERE, "grid.typ.xml")
    net = os.path.join(HERE, "grid.net.xml")
    cmd = [
        "netconvert",
        f"--node-files={nodes}",
        f"--edge-files={edges}",
        f"--connection-files={conns}",
        f"--type-files={types}",
        "--tls.guess=true",
        f"--output-file={net}",
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)

    # 2) Routes: steady flows entering from every edge of the grid.
    routes = os.path.join(HERE, "grid.rou.xml")
    flows = []
    # Edge ids follow grid.edg.xml (e.g. in_N_J1 = approach road into J1 from north).
    approach_edges = [
        "inN_J1", "inW_J1", "inN_J2", "inE_J2",
        "inW_J3", "inS_J3", "inE_J4", "inS_J4",
        "J1_J2", "J2_J1", "J1_J3", "J3_J1", "J2_J4", "J4_J2", "J3_J4", "J4_J3",
    ]
    for i, e in enumerate(approach_edges):
        flows.append(
            f'  <flow id="f{i}" begin="0" end="3600" vehsPerHour="220" '
            f'from="{e}" to="{e}"/>'
        )
    with open(routes, "w") as f:
        f.write("<routes>\n" + "\n".join(flows) + "\n</routes>\n")

    # 3) Config TraCI loads.
    cfg = os.path.join(HERE, "grid.sumocfg")
    with open(cfg, "w") as f:
        f.write(
            "<configuration>\n  <input>\n"
            '    <net-file value="grid.net.xml"/>\n'
            '    <route-files value="grid.rou.xml"/>\n'
            "  </input>\n  <time>\n    <begin value=\"0\"/>\n    <step-length value=\"1\"/>\n"
            "  </time>\n</configuration>\n"
        )
    print("Done: grid.net.xml, grid.rou.xml, grid.sumocfg are ready.")


if __name__ == "__main__":
    main()
