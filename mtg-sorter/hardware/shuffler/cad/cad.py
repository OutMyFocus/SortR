"""Sleeve shuffler CAD. World: X right, Y back->front, Z up. Wheel axis = Y axis through X=Z=0.
python3 cad.py OUTDIR   -> OUTDIR/world/*.stl (assembled) and OUTDIR/print/*.stl (laid flat for printing)
"""
import sys, os, math
import numpy as np, manifold3d as mf, trimesh
from shapely.geometry import Polygon, Point, box as sbox, LineString
from shapely.ops import unary_union
from shapely import affinity

SEG = 96
D2R = math.pi / 180

# ---------------- key numbers -----------------------------------------------------------
R_WHEEL, R_HUB, N_POCKET, FIN_T = 114.0, 22.0, 12, 2.4
Y_DISC0, Y_DISC1, Y_FIN1 = 1.0, 4.0, 75.0          # wheel back disc 1..4, fins/hub to 75
BOSS_R, BOSS_Y1 = 8.0, 82.0                         # hub boss through the front cheek (stepper shaft socket)
AXLE_R, AXLE_Y1, BORE_R = 10.0, 45.0, 10.35
SHROUD_R0, SHROUD_R1 = 116.0, 121.0
BACK_Y = (-6.0, 0.0)
FRONT_Y = (77.0, 83.0)
CHEEK_R = 117.0
TABLE_Z = -123.0
X_MIN, X_MAX = -121.0, 123.0                        # cheek bounding box (fits the A1 with margin)
POSTS = [(60, 121.0), (110, 121.0)]                 # tie posts (deg, r)
SHROUD_BOSSES = [205, 245, 300]                     # deg, screw bosses on the shroud
HINGE = (126.0 * math.cos(325 * D2R), 126.0 * math.sin(325 * D2R))
FLAP_A0, FLAP_R0, FLAP_R1 = 325.6, 116.0, 119.0
FLAP_TIP_A = 5.0
FLAP_Y = (1.0, 76.0)
FLAP_BOSS_R, FLAP_BOSS_Y1 = 9.0, 90.0
STEP_OFF = 8.0                                      # 28BYJ-48 body centre above the shaft
STEP_EAR = 17.5
HOME_R, HOME_A = 16.0, 15.0                         # home mark hole on the hub back face

# hopper frame: local x along u (outward, up-left along the 150 deg fin), local z along n (up-right), y = world Y
U = np.array([math.cos(150 * D2R), math.sin(150 * D2R)])
NRM = np.array([math.sin(150 * D2R), -math.cos(150 * D2R)])      # (0.5, 0.866)
R_GATE = 130.0
H0 = FIN_T / 2 + 3.0                                # hopper floor top sits 3 mm above the fin top face
CH_Y = (5.0, 74.0)                                  # card channel (69 wide)
WALL = 2.5
FLOOR_T = 4.0
HOP_H = 100.0
HOP_X = (-7.0, 100.0)
GATE_X = (-3.0, 0.0)
BACKWALL_X = (97.0, 100.0)
ROLLER_X = 17.0
ROLL_AXIS_Z = -12.7                                 # O-ring top 0.8 mm above the floor
ROLL_Y = (19.0, 57.0)                               # drum; horn pocket at the y=19 end
ORING_Y = (27.5, 51.5)
SERVO_TOP_Y = 18.5                                  # roller servo top face (shaft points +y)


def to_tm(m):
    g = m.to_mesh()
    return trimesh.Trimesh(np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts), process=True)


def cs_of(poly):
    polys = [poly] if poly.geom_type == "Polygon" else list(poly.geoms)
    rings = []
    from shapely.geometry.polygon import orient
    for p in polys:
        p = orient(p.buffer(0), 1.0)
        rings.append(np.asarray(p.exterior.coords)[:-1])
        rings += [np.asarray(i.coords)[:-1] for i in p.interiors]
    return mf.CrossSection(rings)


def prism_xz(poly, y0, y1):
    """extrude a shapely polygon given in (X, Z) along world Y from y0 to y1"""
    m = mf.Manifold.extrude(cs_of(poly), y1 - y0)
    return m.transform(np.array([[1, 0, 0, 0], [0, 0, 1, y0], [0, 1, 0, 0]], float))


def box(x0, x1, y0, y1, z0, z1):
    return mf.Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def cyl_y(r, y0, y1, x=0.0, z=0.0, seg=SEG):
    c = mf.Manifold.cylinder(y1 - y0, r, r, seg)          # along +Z from 0
    return c.transform(np.array([[1, 0, 0, x], [0, 0, 1, y0], [0, 1, 0, z]], float))


def pol(r, a, c=(0.0, 0.0)):
    return (c[0] + r * math.cos(a * D2R), c[1] + r * math.sin(a * D2R))


def sector(r0, r1, a0, a1, n=120):
    pts = [pol(r1, a0 + (a1 - a0) * i / n) for i in range(n + 1)] + [pol(r0, a1 - (a1 - a0) * i / n) for i in range(n + 1)]
    return Polygon(pts)


def U_(*ms):
    out = ms[0]
    for m in ms[1:]:
        out = out + m
    return out


# ---------------- wheel ------------------------------------------------------------------
def wheel():
    disc = cyl_y(R_WHEEL, Y_DISC0, Y_DISC1)
    hub = cyl_y(R_HUB, Y_DISC0, Y_FIN1)
    boss = cyl_y(BOSS_R, Y_FIN1 - 1, BOSS_Y1)
    fins = []
    for i in range(N_POCKET):
        a = i * 30.0
        f = box(R_HUB - 2, R_WHEEL, Y_DISC1 - 0.5, Y_FIN1, -FIN_T / 2, FIN_T / 2)
        fins.append(f.rotate([0, -a, 0]))                  # rotate about Y: -a so X->(cos a, sin a) in XZ
    w = U_(disc, hub, boss, *fins)
    w = w - cyl_y(BORE_R, Y_DISC0 - 1, AXLE_Y1 + 1.2)        # rides on the axle tube
    # 28BYJ-48 shaft: 5 mm with 3 mm flats, socket from the boss front
    dsh = Point(0, 0).buffer(2.62, quad_segs=24).intersection(sbox(-1.62, -3, 1.62, 3))
    w = w - prism_xz(dsh, BOSS_Y1 - 9.0, BOSS_Y1 + 1)
    hx, hz = pol(HOME_R, HOME_A)
    w = w - cyl_y(3.0, Y_DISC0 - 1, Y_DISC0 + 6, hx, hz, 32)  # dark home hole for the TCRT5000
    return w


def check_rot():
    """fin at angle a must point to (cos a, sin a) in (X,Z)"""
    f = box(10, 20, 0, 1, -0.5, 0.5).rotate([0, -90, 0])
    bb = f.bounding_box()
    return bb   # expect Z ~ 10..20


# ---------------- cheeks -----------------------------------------------------------------
def cheek_outline(front):
    o = Point(0, 0).buffer(CHEEK_R, quad_segs=64)
    o = o.union(sector(0, SHROUD_R1 + 6, 175, 333))
    for a, r in POSTS:
        o = o.union(Point(pol(r, a)).buffer(7, quad_segs=24)).union(sector(0, r, a - 4, a + 4))
    for a in SHROUD_BOSSES:
        o = o.union(Point(pol(SHROUD_R1 + 4, a)).buffer(7, quad_segs=24))
    o = o.union(Point(HINGE).buffer(13, quad_segs=32))
    if front:
        o = o.union(flap_servo_frame_outline())
    o = o.union(sbox(-85, TABLE_Z, 85, -95))                 # feet
    o = o.intersection(sbox(X_MIN, TABLE_Z, X_MAX, 200))
    return o.buffer(0)


def flap_servo_axes():
    """flap servo: body length along d (tangent at the hinge), pillars at -16..-11 and +19..+24"""
    d = np.array(pol(1, 235))
    p = np.array([-d[1], d[0]])
    return d, p


def flap_servo_frame_outline():
    d, p = flap_servo_axes(); h = np.array(HINGE)
    def rect(a0, a1, w):
        c = [h + d * a0 + p * w, h + d * a1 + p * w, h + d * a1 - p * w, h + d * a0 - p * w]
        return Polygon(c)
    return unary_union([rect(-16, 24, 8.5), Point(HINGE).buffer(13)])


def shroud_poly():
    s = sector(SHROUD_R0, SHROUD_R1, 180, 324.5)
    for a in SHROUD_BOSSES:
        s = s.union(Point(pol(SHROUD_R1 + 3.5, a)).buffer(4.5, quad_segs=24))
    return s.buffer(0)


def back_cheek():
    c = prism_xz(cheek_outline(False), *BACK_Y)
    c = c + prism_xz(shroud_poly(), BACK_Y[1] - 0.5, FRONT_Y[0])
    for a, r in POSTS:
        x, z = pol(r, a)
        c = c + cyl_y(5.0, BACK_Y[1] - 0.5, FRONT_Y[0], x, z, 40)
    # axle tube with a washer shoulder
    c = c + cyl_y(13.0, BACK_Y[1] - 0.5, Y_DISC0 - 0.05) + cyl_y(AXLE_R, BACK_Y[1] - 0.5, AXLE_Y1)
    c = c - cyl_y(6.0, BACK_Y[0] - 1, AXLE_Y1 + 1)
    # screw pilot holes (M3 self-tapping) in posts and shroud bosses, from the front
    for a, r in POSTS:
        x, z = pol(r, a); c = c - cyl_y(1.4, FRONT_Y[0] - 14, FRONT_Y[0] + 1, x, z, 24)
    for a in SHROUD_BOSSES:
        x, z = pol(SHROUD_R1 + 3.5, a); c = c - cyl_y(1.4, FRONT_Y[0] - 14, FRONT_Y[0] + 1, x, z, 24)
    # flap hinge: M3 clearance hole (the screw is the back pivot)
    c = c - cyl_y(1.7, BACK_Y[0] - 1, BACK_Y[1] + 1, HINGE[0], HINGE[1], 24)
    # home sensor window (TCRT5000 head 10.2 x 5.8), long side radial
    hx, hz = pol(HOME_R, HOME_A)
    win = affinity.rotate(sbox(-5.4, -3.2, 5.4, 3.2), HOME_A, origin=(0, 0)).buffer(0)
    win = affinity.translate(win, hx, hz)
    c = c - prism_xz(win, BACK_Y[0] - 1, BACK_Y[1] + 1)
    # zip-tie slots for the sensor board (board runs outward from the window)
    for off in (14, 22):
        sx, sz = pol(HOME_R + off, HOME_A)
        slot = affinity.rotate(sbox(-1, -9, 1, 9), HOME_A, origin=(0, 0))
        c = c - prism_xz(affinity.translate(slot, sx, sz), BACK_Y[0] - 1, BACK_Y[1] + 1)
    c = c - arm_holes(BACK_Y)
    return c


def arm_holes(yr, r=1.4):
    m = None
    for a in (160, 177, 194):
        x, z = pol(104, a)
        h = cyl_y(r, yr[0] - 1, yr[1] + 1, x, z, 24)
        m = h if m is None else m + h
    return m


def front_cheek():
    c = prism_xz(cheek_outline(True), *FRONT_Y)
    # hub boss passes through
    c = c - cyl_y(BOSS_R + 1.0, FRONT_Y[0] - 1, FRONT_Y[1] + 1)
    # stepper ear screws (M3 x 6 self-tapping), ears on a line through the body centre (0, +8)
    for s in (-1, 1):
        c = c - cyl_y(1.4, FRONT_Y[0] + 0.5, FRONT_Y[1] + 1, s * STEP_EAR, STEP_OFF, 24)
    # posts and shroud bosses: clearance + countersink from the outside
    for (x, z) in [pol(r, a) for a, r in POSTS] + [pol(SHROUD_R1 + 3.5, a) for a in SHROUD_BOSSES]:
        c = c - cyl_y(1.7, FRONT_Y[0] - 1, FRONT_Y[1] + 1, x, z, 24)
        c = c - mf.Manifold.cylinder(1.8, 1.7, 3.3, 24).transform(np.array([[1, 0, 0, x], [0, 0, 1, FRONT_Y[1] - 1.8 + 0.01], [0, 1, 0, z]], float))
    # flap boss hole
    c = c - cyl_y(FLAP_BOSS_R + 0.8, FRONT_Y[0] - 1, FRONT_Y[1] + 1, HINGE[0], HINGE[1], 64)
    # flap servo frame: two pillars + bridge with the body hole (MG90S, horn on the boss)
    d, p = flap_servo_axes(); h = np.array(HINGE)
    top = FLAP_BOSS_Y1 + 3.5                      # servo top face
    tab = top + 4.3                               # tabs rest here
    def rect(a0, a1, w):
        return Polygon([h + d * a0 + p * w, h + d * a1 + p * w, h + d * a1 - p * w, h + d * a0 - p * w])
    c = c + prism_xz(rect(-16, -11, 8.5), FRONT_Y[1] - 0.5, tab) + prism_xz(rect(19, 24, 8.5), FRONT_Y[1] - 0.5, tab)
    bridge = rect(-16, 24, 8.5).difference(rect(-6.1, 16.8, 6.4))       # body 22.8 x 12.5, centre +5.35
    c = c + prism_xz(bridge, tab - 3.0, tab)
    for a in (-8.55, 19.25):
        q = h + d * a
        c = c - cyl_y(0.9, tab - 3.5, tab + 1, q[0], q[1], 20)      # M2 tab screws
    c = c - arm_holes(FRONT_Y, 1.4)
    return c


# ---------------- hopper (local frame) ---------------------------------------------------
def L2W(m):
    """local (x along U, y = world Y, z along NRM) -> world"""
    M = np.array([[U[0], 0, NRM[0], 0], [0, 1, 0, 0], [U[1], 0, NRM[1], 0]], float)
    M[0, 3] = R_GATE * U[0] + H0 * NRM[0]
    M[2, 3] = R_GATE * U[1] + H0 * NRM[1]
    return m.transform(M)


def lw(x, z, y=0.0):
    p = (R_GATE + x) * U + (H0 + z) * NRM
    return np.array([p[0], y, p[1]])


def hopper_local():
    y0, y1 = CH_Y
    floor = box(HOP_X[0], HOP_X[1], y0 - WALL, y1 + WALL, -FLOOR_T, 0)
    walls = box(HOP_X[0], HOP_X[1], y0 - WALL, y0, -FLOOR_T, HOP_H) + box(HOP_X[0], HOP_X[1], y1, y1 + WALL, -FLOOR_T, HOP_H)
    back = box(*BACKWALL_X, y0 - WALL, y1 + WALL, -FLOOR_T, HOP_H)
    ribs = box(-6, 3, y0 - WALL - 2.0, y0 - WALL + 0.01, -FLOOR_T, HOP_H) + box(-6, 3, y1 + WALL - 0.01, y1 + WALL + 3.0, -FLOOR_T, HOP_H)
    h = U_(floor, walls, back, ribs)
    # walls only from the gate back (front of the gate is open so cards leave)
    h = h - box(HOP_X[0] - 1, GATE_X[0] - 3.0, y0 - WALL - 5, y1 + WALL + 5, 0.01, HOP_H + 1)
    # gate slots (gate 3 mm thick, 0.25 clearance), 1.8 mm into each wall
    h = h - box(GATE_X[0] - 0.25, GATE_X[1] + 0.25, y0 - 1.8, y1 + 1.8, 0, HOP_H + 1)
    # roller window and sensor window
    h = h - box(ROLLER_X - 12, ROLLER_X + 12, ROLL_Y[0] - 1.5, ROLL_Y[1] + 1.5, -FLOOR_T - 1, 1)
    cy = (y0 + y1) / 2
    h = h - box(58, 69, cy - 3.25, cy + 3.25, -FLOOR_T - 1, 1)
    # roller servo plate (SG92R 360): tabs rest on the -y face at y = top - 4.3
    tab = SERVO_TOP_Y - 4.3
    plate = box(ROLLER_X - 14, ROLLER_X + 26, tab, tab + 3.3, -27.0, -FLOOR_T + 0.01)
    bc = ROLLER_X + 5.35
    plate = plate - box(bc - 11.4, bc + 11.4, tab - 1, tab + 4.5, ROLL_AXIS_Z - 6.3, ROLL_AXIS_Z + 6.3)
    for t in (bc - 13.9, bc + 13.9):
        plate = plate - cyl_y(0.9, tab - 1, tab + 4.5, t, ROLL_AXIS_Z, 20)
    # gusset from the plate to the floor so it does not flex (sloped for printing)
    h = h + plate
    # finger notch in the back wall top
    h = h - box(BACKWALL_X[0] - 1, BACKWALL_X[1] + 1, cy - 15, cy + 15, HOP_H - 12, HOP_H + 1)
    return h


def gate(gap, n_notch):
    """flat plate in (y, z), thickness along x. Built in a local print frame: X=y, Y=z, Z=thickness"""
    y0, y1 = CH_Y
    a, b = y0 - 1.6, y1 + 1.6                         # 0.2 clearance in the 1.8 slots
    body = box(a + 1.6, b - 1.6, gap, HOP_H + 6, 0, 3.0)
    feet = box(a, a + 1.5, 0, HOP_H + 6, 0, 3.0) + box(b - 1.5, b, 0, HOP_H + 6, 0, 3.0)
    g = body + feet
    for i in range(n_notch):
        cx = (a + b) / 2 - (n_notch - 1) * 4 + i * 8
        g = g - box(cx - 1.5, cx + 1.5, HOP_H + 2, HOP_H + 7, -1, 4)
    # grip tab on top
    g = g + box(a + 20, b - 20, HOP_H + 6, HOP_H + 14, 0, 3.0)
    return g


def roller_local():
    """axis along +Z for printing: z=0 is the horn-pocket end (servo side)"""
    L = ROLL_Y[1] - ROLL_Y[0]
    r = mf.Manifold.cylinder(L, 11.5, 11.5, 96)
    for oy in ORING_Y:
        zc = oy - ROLL_Y[0]
        ring = mf.Manifold.cylinder(3.4, 30, 30, 96).translate([0, 0, zc - 1.7]) - mf.Manifold.cylinder(3.4, 10.5, 10.5, 96).translate([0, 0, zc - 1.7])
        r = r - ring
    # trimmed single-arm horn pocket: hub 7.6 dia x 5.8 deep, arm 6 wide to r 10 at the bottom 1.6 mm
    r = r - mf.Manifold.cylinder(5.8, 3.8, 3.8, 48).translate([0, 0, -0.01])
    arm = mf.Manifold.cylinder(1.6, 3.0, 3.0, 32).translate([0, 0, 4.2])
    armslot = mf.Manifold.hull_points(np.array([[0, -3.0, 4.2], [0, 3.0, 4.2], [10.0, -2.2, 4.2], [10.0, 2.2, 4.2],
                                                [0, -3.0, 5.8], [0, 3.0, 5.8], [10.0, -2.2, 5.8], [10.0, 2.2, 5.8]], float))
    r = r - armslot - arm
    r = r - mf.Manifold.cylinder(L, 1.2, 1.2, 24).translate([0, 0, 5])          # horn screw clearance / weight
    return r


def roller_world():
    r = roller_local()
    # local z -> world +y starting at ROLL_Y[0]; axis at (ROLLER_X, ROLL_AXIS_Z) local
    r = r.transform(np.array([[1, 0, 0, ROLLER_X], [0, 0, 1, ROLL_Y[0]], [0, 1, 0, ROLL_AXIS_Z]], float))  # x,y,z local frame
    return L2W(r)


def weight_block():
    return box(0, 64, 0, 86, 0, 12) - box(24, 40, -1, 12, 8, 13)


# ---------------- hopper arms ------------------------------------------------------------
def arm_outline():
    """(X,Z) outline of the arm plate that carries the hopper (same for back and front)"""
    pts_top = [lw(x, -FLOOR_T)[[0, 2]] for x in (-10, 98)]
    pts_bot = [lw(x, -FLOOR_T - 30)[[0, 2]] for x in (98, -10)]
    strip = Polygon([tuple(p) for p in pts_top + pts_bot])
    over = sector(92, CHEEK_R - 0.5, 152, 200)
    web = unary_union([strip, over]).convex_hull
    leg_x = lw(92, -FLOOR_T - 30)[0]
    leg = sbox(leg_x - 4, TABLE_Z, leg_x + 14, lw(92, -FLOOR_T - 30)[2] + 5)
    foot = sbox(leg_x - 30, TABLE_Z, leg_x + 40, TABLE_Z + 8)
    brace = Polygon([(leg_x + 14, TABLE_Z + 8), (leg_x + 14, TABLE_Z + 30), (X_MIN + 6, -18), (X_MIN + 6, -36)])
    o = unary_union([web, leg, foot, brace])
    # keep clear of the cheek's own outline region except the overlap sector (it sits outside the cheek anyway)
    return o.buffer(0)


def arm(front):
    yo = (FRONT_Y[1], FRONT_Y[1] + 6) if front else (BACK_Y[0] - 6, BACK_Y[0])
    a = prism_xz(arm_outline(), *yo)
    # ledges under the hopper floor (local z -10..-4) reaching inside the hopper footprint
    if front:
        ly = (CH_Y[1] - 1.0, FRONT_Y[1] + 0.5)
        segs = [(-10, 98)]
        sy = (CH_Y[1] + WALL + 0.3, CH_Y[1] + WALL + 3.0)          # stop under the front gate rib
    else:
        ly = (BACK_Y[0] - 0.5, CH_Y[0] + 1.0)
        segs = [(-10, 4), (40, 98)]
        sy = (CH_Y[0] - WALL - 2.0, CH_Y[0] - WALL - 0.3)
    for x0, x1 in segs:
        a = a + L2W(box(x0, x1, ly[0], ly[1], -FLOOR_T - 6, -FLOOR_T - 0.15))
    a = a + L2W(box(-10, -6.25, sy[0], sy[1], -FLOOR_T - 6, 8))
    # connector holes to the cheek: clearance + countersink from outside
    a = a - arm_holes(yo, 1.7)
    return a


# ---------------- flap -------------------------------------------------------------------
def flap_profile():
    h = np.array(HINGE)
    arc = sector(FLAP_R0, FLAP_R1, FLAP_A0, 360 + FLAP_TIP_A)
    tube = Point(tuple(h)).buffer(5.0, quad_segs=24)
    web = Polygon([pol(FLAP_R1 - 0.5, FLAP_A0), pol(FLAP_R1 - 0.5, FLAP_A0 + 8), tuple(h + np.array(pol(4.0, 55))), tuple(h + np.array(pol(4.0, 235)))])
    return unary_union([arc, tube, web.convex_hull]).buffer(0)


def flap_world():
    h = np.array(HINGE)
    prof = flap_profile()
    f = prism_xz(prof, *FLAP_Y)
    f = f + cyl_y(5.0, FLAP_Y[1] - 1, 77.6, h[0], h[1], 48)
    f = f + cyl_y(FLAP_BOSS_R, 77.4, FLAP_BOSS_Y1, h[0], h[1], 64)
    f = f - cyl_y(1.25, FLAP_Y[0] - 1, FLAP_Y[0] + 14, h[0], h[1], 20)          # M3 pivot screw from the back
    hx, hz = h
    f = f - cyl_y(3.8, FLAP_BOSS_Y1 - 6.0, FLAP_BOSS_Y1 + 1, hx, hz, 40)
    slot = Polygon([(0, -3.0), (8.3, -2.3), (8.3, 2.3), (0, 3.0)])
    sl = affinity.translate(affinity.rotate(slot, 145, origin=(0, 0)), hx, hz)
    f = f - prism_xz(sl, FLAP_BOSS_Y1 - 2.0, FLAP_BOSS_Y1 + 1)
    return f, prof


def rot_about_hinge(m, deg):
    """rotate a world part about the hinge axis (Y) by deg (positive = counter-clockwise in the X-Z view)"""
    hx, hz = HINGE
    return m.translate([-hx, 0, -hz]).rotate([0, -deg, 0]).translate([hx, 0, hz])


def tray():
    L, W, Hs = 118.0, 80.0, 30.0
    t = box(0, L, 0, W, 0, Hs) - box(2.5, L - 2.5, 2.5, W - 2.5, 2.0, Hs + 1)
    t = t - box(-1, 2.6, 2.5, W - 2.5, 7.0, Hs + 1)     # low entry side
    t = t - box(L / 2 - 15, L / 2 + 15, W - 3, W + 1, 12, Hs + 1)   # finger notches
    t = t - box(L / 2 - 15, L / 2 + 15, -1, 3, 12, Hs + 1)
    return t


# ---------------- build ------------------------------------------------------------------
def assembly():
    parts = {}
    parts['wheel'] = wheel()
    parts['back_cheek'] = back_cheek()
    parts['front_cheek'] = front_cheek()
    parts['hopper'] = L2W(hopper_local())
    parts['roller'] = roller_world()
    parts['back_arm'] = arm(False)
    parts['front_arm'] = arm(True)
    f, _ = flap_world(); parts['flap'] = f
    parts['flap_open'] = rot_about_hinge(f, -110)
    g = gate(1.0, 2)
    # gate in place: print frame X=y, Y=z, Z=thickness(x local) -> local (x=GATE_X[0]+Z, y=X, z=Y)
    gl = g.transform(np.array([[0, 0, 1, GATE_X[0]], [1, 0, 0, 0], [0, 1, 0, 0]], float))
    parts['gate'] = L2W(gl)
    return parts


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out + "/world", exist_ok=True)
    P = assembly()
    for k, m in P.items():
        t = to_tm(m); t.export(f"{out}/world/{k}.stl")
        bb = m.bounding_box()
        print(f"{k:12s} vol {m.volume()/1000:7.1f} cm3  bb x {bb[0]:7.1f}..{bb[3]:7.1f} y {bb[1]:6.1f}..{bb[4]:6.1f} z {bb[2]:7.1f}..{bb[5]:7.1f}  watertight {t.is_watertight}")
