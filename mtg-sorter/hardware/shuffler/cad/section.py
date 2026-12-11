import sys, os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MP
from cad import *
from check import dummies
from render import COL, cards
def sect(m, y):
    mm = m.transform(np.array([[1,0,0,0],[0,0,1,0],[0,1,0,0]], float))   # (x,y,z)->(x,z,y): slice height = world y
    cs = mm.slice(y)
    return [np.asarray(p) for p in cs.to_polygons()]
def draw_section(items, y, path, extra=None, lim=None):
    fig, ax = plt.subplots(figsize=(14, 11))
    for m, c, a in items:
        for p in sect(m, y):
            ax.add_patch(MP(p, closed=True, fc=c, ec='k', lw=0.4, alpha=a))
    if extra: extra(ax)
    ax.set_aspect('equal'); ax.set_xlim(*(lim or (-250, 200))); ax.set_ylim(-130, 220); ax.grid(alpha=.2)
    fig.savefig(path, dpi=90, bbox_inches='tight'); plt.close(fig)
if __name__ == '__main__':
    P = assembly(); D = dummies()
    y = float(sys.argv[1]) if len(sys.argv) > 1 else 40
    items = [(P['back_cheek'], '#bbbbbb', 1.0)] if False else []
    for k in ('back_cheek', 'wheel', 'hopper', 'roller', 'gate', 'flap', 'flap_open', 'back_arm', 'front_arm'):
        items.append((P[k], COL[k], 0.9 if k != 'flap_open' else 0.4))
    items.append((D['roller_servo'], COL['roller_servo'], 0.9))
    items.append((cards(), COL['cards'], 1.0))
    draw_section(items, y, f'sec_{int(y)}.png')
