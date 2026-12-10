import sys, os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cad import *
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
P = assembly()
ZY = np.array([[1,0,0,0],[0,0,-1,0],[0,1,0,0]], float)       # world +Y -> up (face at min Y on the bed)
ZmY = np.array([[1,0,0,0],[0,0,1,0],[0,-1,0,0]], float)      # world -Y -> up
nx, nz = NRM; ux, uz = U
HOP = np.array([[nx,0,nz,0],[0,-1,0,0],[-ux,0,-uz,0]], float)
for M in (ZY, ZmY, HOP): assert abs(np.linalg.det(M[:, :3]) - 1) < 1e-9
parts = {
 'wheel': P['wheel'].transform(ZY),
 'cheek_A_shroud': P['back_cheek'].transform(ZY),
 'cheek_B_motor': P['front_cheek'].transform(ZY),
 'arm_A': P['back_arm'].transform(ZY),
 'arm_B': P['front_arm'].transform(ZmY),
 'hopper': P['hopper'].transform(HOP),
 'flap': P['flap'].transform(ZY),
 'roller': roller_local(),
 'weight': weight_block(),
 'tray': tray(),
}
for g, n in ((0.8, 1), (1.0, 2), (1.2, 3), (1.4, 4)):
    parts[f'gate_{n}_gap_{str(g).replace(".", "_")}mm'] = gate(g, n)
for k, m in parts.items():
    t = to_tm(m)
    t.apply_translation([-(t.bounds[0][0]+t.bounds[1][0])/2, -(t.bounds[0][1]+t.bounds[1][1])/2, -t.bounds[0][2]])
    t.export(f"{OUT}/{k}.stl")
    print(f"{k:28s} {t.extents.round(1)} watertight={t.is_watertight} vol={t.volume/1000:.1f}cm3")
