import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cad import *
def dummies():
    d = {}
    # roller servo body (SG92R): shaft along +y at the roller axis, top at SERVO_TOP_Y
    bc = ROLLER_X + 5.35
    d['roller_servo'] = L2W(box(bc-11.4, bc+11.4, SERVO_TOP_Y-22.7, SERVO_TOP_Y, ROLL_AXIS_Z-6.1, ROLL_AXIS_Z+6.1) +
                          box(bc-16.1, bc+16.1, SERVO_TOP_Y-4.3-2.5, SERVO_TOP_Y-4.3, ROLL_AXIS_Z-6.1, ROLL_AXIS_Z+6.1))
    # stepper 28BYJ-48 on the front cheek outer face: body dia 28 x 19 centred (0, +8), ears
    d['stepper'] = cyl_y(14, FRONT_Y[1]+0.01, FRONT_Y[1]+19, 0, STEP_OFF) + box(-21, 21, FRONT_Y[1]+0.01, FRONT_Y[1]+0.8, STEP_OFF-3.5, STEP_OFF+3.5) + cyl_y(4.5, FRONT_Y[1]-1.5, FRONT_Y[1]+0.01, 0, 0) + cyl_y(2.5, FRONT_Y[1]-9.5, FRONT_Y[1], 0, 0)
    # flap servo (MG90S)
    dd, pp = flap_servo_axes(); h = np.array(HINGE)
    top = FLAP_BOSS_Y1 + 3.5
    c = h + dd*5.35
    body = Polygon([c+dd*11.4+pp*6.1, c-dd*11.4+pp*6.1, c-dd*11.4-pp*6.1, c+dd*11.4-pp*6.1])
    tabs = Polygon([c+dd*16.1+pp*6.1, c-dd*16.1+pp*6.1, c-dd*16.1-pp*6.1, c+dd*16.1-pp*6.1])
    d['flap_servo'] = prism_xz(body, top, top+22.7) + prism_xz(tabs, top+4.3, top+6.8) + cyl_y(3.5, FLAP_BOSS_Y1, top, h[0], h[1])
    return d
if __name__ == "__main__":
    P = assembly()
    D = dummies()
    def inter(a, b):
        v = (a ^ b).volume()
        return v
    names = list(P.keys())
    static = {k: v for k, v in P.items() if k not in ('wheel', 'flap_open')}
    static.update(D)
    print("--- static pairs (closed flap) ---")
    ks = [k for k in static]
    for i in range(len(ks)):
        for j in range(i+1, len(ks)):
            v = inter(static[ks[i]], static[ks[j]])
            if v > 0.5: print(f"{ks[i]:14s} x {ks[j]:14s} {v:8.1f} mm3")
    print("--- wheel at angles vs static ---")
    worst = {}
    for a in np.arange(0, 30, 2.5):
        w = P['wheel'].rotate([0, -a, 0])
        for k, m in static.items():
            if k == 'stepper': continue
            v = inter(w, m)
            if v > 0.5: worst[k] = max(worst.get(k, 0), v)
    print(worst)
    print("--- flap sweep vs cheeks/wheel/shroud ---")
    for ang in (-20, -40, -60, -80, -100, -110):
        f = rot_about_hinge(P['flap'], ang)
        for k in ('back_cheek', 'front_cheek', 'wheel', 'flap_servo'):
            v = inter(f, static.get(k, P.get(k)))
            if v > 0.5: print(ang, k, round(v, 1))
    print("min gap wheel-shroud(back_cheek):", P['wheel'].min_gap(P['back_cheek'], 5))
    print("min gap wheel-front_cheek:", P['wheel'].min_gap(P['front_cheek'], 5))
    print("min gap wheel-flap:", P['wheel'].min_gap(P['flap'], 5))
    print("min gap wheel-hopper:", P['wheel'].min_gap(P['hopper'], 10))
    print("min gap hopper-arms:", P['hopper'].min_gap(P['back_arm'], 5), P['hopper'].min_gap(P['front_arm'], 5))
    print("min gap roller-hopper:", P['roller'].min_gap(P['hopper'], 5))
