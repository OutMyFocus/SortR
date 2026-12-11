"""Bambu A1 project for the sleeve shuffler. python3 make3mf.py STLDIR OUT.3mf"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'bambu'))
import make_project as mp
mp.STL = sys.argv[1]; OUT = sys.argv[2]
mp.GLOBAL.update({'wall_loops': '3', 'sparse_infill_density': '15%'})
S = dict(mp.STRUCTURAL)
T = dict(mp.TALL)
SOL = dict(mp.SOLID, wall_loops='4')
mp.PER_PART.clear()
mp.PER_PART.update({'wheel': dict(S), 'cheek_A_shroud': dict(S), 'cheek_B_motor': dict(S), 'arm_A': dict(S), 'arm_B': dict(S),
                    'hopper': dict(S), 'flap': T, 'roller': SOL, 'weight': dict(mp.SOLID)})
for n in range(1, 5):
    for f in os.listdir(sys.argv[1]):
        if f.startswith(f'gate_{n}_'):
            mp.PER_PART[f[:-4]] = SOL
gates = sorted(f[:-4] for f in os.listdir(sys.argv[1]) if f.startswith('gate_'))
PLATES = [
    ("1 PURPLE - wheel", ['wheel']),
    ("2 BLACK - side plate A (guard + axle)", ['cheek_A_shroud']),
    ("3 BLACK - side plate B (motor side)", ['cheek_B_motor']),
    ("4 BLACK - hopper arm A", ['arm_A']),
    ("5 BLACK - hopper arm B", ['arm_B']),
    ("6 GREEN - hopper", ['hopper']),
    ("7 GREEN - 4 gap gates", gates),
    ("8 RED - exit flap + tray", ['flap', 'tray']),
    ("9 BLACK - roller + weight", ['roller', 'weight']),
]
mp.main(PLATES, OUT)
