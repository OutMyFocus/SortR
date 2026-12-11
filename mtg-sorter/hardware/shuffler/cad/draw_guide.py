"""Sleeve shuffler: picture build guide + wiring picture. python3 guide.py OUTDIR"""
import math, sys
from PIL import Image, ImageDraw, ImageFont

F = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FB = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
def font(s, b=True): return ImageFont.truetype(FB if b else F, s)
BG = (246, 244, 238); INK = (35, 35, 40); WHITE = (252, 252, 252)
BLACK = (55, 55, 60); PURPLE = (128, 70, 170); PURPLE_L = (226, 212, 242)
GREEN = (55, 150, 80); RED = (205, 55, 55); GREY = (160, 160, 165); BLUE = (35, 105, 205)
SERVO = (40, 80, 170); TCRT = (30, 140, 140); METAL = (190, 190, 195); YEL = (240, 190, 40)
ORANGE = (240, 150, 30); BROWN = (140, 90, 40)
OUT = sys.argv[1] if len(sys.argv) > 1 else "."

def tsize(d, t, f):
    b = d.multiline_textbbox((0, 0), t, font=f, spacing=6); return b[2] - b[0], b[3] - b[1]

def callout(d, xy, text, target=None, color=BLUE, size=22):
    x, y = xy; f = font(size); tw, th = tsize(d, text, f); pad = 9
    box = (x - pad, y - pad, x + tw + pad, y + th + pad + 4)
    if target:
        cx = min(max(target[0], box[0]), box[2]); cy = min(max(target[1], box[1]), box[3])
        d.line([(cx, cy), target], fill=color, width=3)
        a = math.atan2(target[1] - cy, target[0] - cx)
        d.polygon([target, (target[0] - 15 * math.cos(a - .4), target[1] - 15 * math.sin(a - .4)),
                   (target[0] - 15 * math.cos(a + .4), target[1] - 15 * math.sin(a + .4))], fill=color)
    d.rounded_rectangle(box, 8, fill=WHITE, outline=color, width=3)
    d.multiline_text((x, y), text, font=f, fill=INK, spacing=6)

def arrow(d, a, b, color=ORANGE, w=7):
    d.line([a, b], fill=color, width=w)
    ang = math.atan2(b[1] - a[1], b[0] - a[0]); s = 22
    d.polygon([b, (b[0] - s * math.cos(ang - .45), b[1] - s * math.sin(ang - .45)),
               (b[0] - s * math.cos(ang + .45), b[1] - s * math.sin(ang + .45))], fill=color)

def screw(d, x, y, L=34, label=None, down=True):
    d.rectangle((x - 9, y - 6, x + 9, y), fill=METAL, outline=INK, width=2)
    d.rectangle((x - 4, y, x + 4, y + L), fill=METAL, outline=INK, width=2)
    for k in range(4, L, 6): d.line((x - 4, y + k, x + 4, y + k + 3), fill=INK, width=1)

def wheel_face(d, cx, cy, r, rot=0, fill=PURPLE_L):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill, outline=PURPLE, width=4)
    for i in range(12):
        a = math.radians(rot + 30 * i)
        d.line((cx + 0.2 * r * math.cos(a), cy - 0.2 * r * math.sin(a), cx + r * math.cos(a), cy - r * math.sin(a)), fill=PURPLE, width=5)
    d.ellipse((cx - 0.2 * r, cy - 0.2 * r, cx + 0.2 * r, cy + 0.2 * r), fill=PURPLE, outline=INK, width=2)

def servo(d, x, y, w=70, h=36, col=SERVO, text=None):
    d.rounded_rectangle((x, y, x + w, y + h), 5, fill=col, outline=INK, width=2)
    d.rectangle((x - 10, y + 6, x + w + 10, y + 12), fill=col, outline=INK, width=2)
    d.ellipse((x + w * .25 - 9, y - 9, x + w * .25 + 9, y + 9), fill=WHITE, outline=INK, width=2)
    if text: d.text((x + 6, y + h / 2 - 9), text, font=font(15), fill=WHITE)

def stepper(d, cx, cy, r=46):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(200, 200, 205), outline=INK, width=3)
    d.rectangle((cx - r - 22, cy - 8, cx + r + 22, cy + 8), fill=(200, 200, 205), outline=INK, width=2)
    d.ellipse((cx - 7, cy - r + 6, cx + 7, cy - r + 20), fill=YEL, outline=INK, width=2)
    d.rectangle((cx - 16, cy + r - 6, cx + 16, cy + r + 10), fill=BLUE, outline=INK, width=2)

def tcrt(d, x, y, w=24, h=66):
    d.rectangle((x, y, x + w, y + h), fill=TCRT, outline=INK, width=2)
    d.rectangle((x + 3, y - 14, x + 11, y), fill=(20, 20, 20)); d.rectangle((x + 13, y - 14, x + 21, y), fill=(70, 70, 200))

PW, PH = 900, 760
def panel(n, title, sub):
    im = Image.new("RGB", (PW, PH), BG); d = ImageDraw.Draw(im)
    d.ellipse((24, 22, 84, 82), fill=ORANGE); d.text((54, 52), str(n), font=font(36), fill=WHITE, anchor="mm")
    d.text((100, 26), title, font=font(34), fill=INK)
    d.text((100, 70), sub, font=font(20, False), fill=(90, 90, 95))
    return im, d

# 1 print ---------------------------------------------------------------------------------
def p1():
    im, d = panel(1, "Print the 9 plates", "Sleeve_Shuffler.3mf: open it, answer No, don't press Arrange")
    plates = [("1", "Wheel", PURPLE), ("2", "Side plate A\n(axle tube)", BLACK), ("3", "Side plate B\n(motor side)", BLACK),
              ("4", "Hopper arm A", BLACK), ("5", "Hopper arm B", BLACK), ("6", "Hopper", GREEN),
              ("7", "4 gap gates", GREEN), ("8", "Flap + tray", RED), ("9", "Roller +\nweight", BLACK)]
    for i, (n, name, col) in enumerate(plates):
        x = 60 + (i % 3) * 270; y = 130 + (i // 3) * 175
        d.rounded_rectangle((x, y, x + 240, y + 150), 14, fill=col, outline=INK, width=3)
        d.text((x + 16, y + 10), n, font=font(40), fill=WHITE)
        d.multiline_text((x + 16, y + 66), name, font=font(24), fill=WHITE, spacing=4)
    d.text((60, 660), "Support OFF on every plate.", font=font(22), fill=INK)
    d.text((60, 695), "The wheel is the longest print.", font=font(22), fill=INK)
    return im

# 2 wheel on side plate A ---------------------------------------------------------------------
def p2():
    im, d = panel(2, "Wheel onto side plate A", "Plate A flat on the table, tube pointing up")
    # side view: plate A at bottom
    d.rectangle((150, 600, 750, 640), fill=BLACK, outline=INK, width=3)
    d.rectangle((430, 470, 470, 600), fill=BLACK, outline=INK, width=3)        # axle tube
    d.rectangle((418, 585, 482, 600), fill=BLACK, outline=INK, width=2)        # shoulder
    d.rectangle((160, 560, 190, 600), fill=BLACK, outline=INK, width=2)        # shroud wall (cut)
    d.rectangle((710, 560, 740, 600), fill=BLACK, outline=INK, width=2)
    # wheel above (side), flat disc side down
    d.rectangle((200, 250, 700, 268), fill=PURPLE, outline=INK, width=3)       # disc
    for x in range(210, 700, 60): d.rectangle((x, 160, x + 8, 250), fill=PURPLE)  # fins (seen edge-on)
    d.rectangle((420, 130, 480, 268), fill=PURPLE, outline=INK, width=3)       # hub
    d.rectangle((438, 90, 462, 130), fill=PURPLE, outline=INK, width=2)        # boss with D hole
    callout(d, (520, 360), "Flat disc side down.\nIt slides over the tube\nand sits on the shoulder.", (470, 300))
    callout(d, (40, 430), "Axle tube", (430, 520))
    callout(d, (40, 140), "Small hole in the hub\n= home mark (faces\nplate A)", (300, 262))
    callout(d, (560, 660), "Turns freely by hand? Good.", None, GREEN, 20)
    return im

# 3 side plate B + motor ----------------------------------------------------------------------
def p3():
    im, d = panel(3, "Side plate B and the motor", "5 x M3x16 screws, then the 28BYJ-48 on top")
    d.rectangle((150, 600, 750, 640), fill=BLACK, outline=INK, width=3)
    d.rectangle((200, 470, 700, 488), fill=PURPLE, outline=INK, width=2)
    d.rectangle((420, 380, 480, 488), fill=PURPLE, outline=INK, width=2)
    d.rectangle((160, 380, 190, 600), fill=BLACK, outline=INK, width=2)
    d.rectangle((710, 380, 740, 600), fill=BLACK, outline=INK, width=2)
    d.rectangle((150, 330, 750, 360), fill=(80, 80, 85), outline=INK, width=3)  # plate B
    d.text((540, 334), "plate B", font=font(18), fill=WHITE)
    for x in (175, 725): screw(d, x, 290, 60)
    stepper(d, 450, 230)
    arrow(d, (450, 160), (450, 176), w=5)
    callout(d, (560, 120), "Motor shaft goes into the\nD-hole in the hub.\n2 x M3x6 through its ears.", (496, 230))
    callout(d, (20, 140), "5 x M3x16: 2 posts on top\n+ 3 round the black shroud", (175, 286))
    return im

# 4 flap ------------------------------------------------------------------------------------------
def p4():
    im, d = panel(4, "Exit flap", "Red flap on the hinge, MG90S servo on plate B")
    cx, cy, r = 380, 380, 230
    wheel_face(d, cx, cy, r)
    d.arc((cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), 180, 325, fill=BLACK, width=14)   # shroud (screen y down)
    d.arc((cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), 325, 360, fill=RED, width=14)
    hx, hy = cx + (r + 22) * math.cos(math.radians(35)), cy + (r + 22) * math.sin(math.radians(35))
    d.ellipse((hx - 16, hy - 16, hx + 16, hy + 16), fill=RED, outline=INK, width=3)
    servo(d, hx + 30, hy - 10, 70, 36, SERVO, "MG90S")
    callout(d, (610, 130), "Shorten the servo\nhorn to one arm\n(~8 mm), press it\ninto the flap's boss", (hx + 10, hy - 14))
    callout(d, (560, 600), "M3x16 from plate A\n= the back pivot", (hx, hy + 14))
    callout(d, (40, 640), "2 x M2x8 hold the servo", (hx + 60, hy + 30), BLUE, 20)
    return im

# 5 hopper ---------------------------------------------------------------------------------------
def p5():
    im, d = panel(5, "Hopper, roller, gap gate", "Arms first (6 x M3x12), then the hopper sits on them")
    # sloped hopper
    a = math.radians(30); ox, oy = 200, 600
    def P(x, z): return (ox + x * math.cos(a) - z * math.sin(a), oy - x * math.sin(a) - z * math.cos(a))
    d.polygon([P(0, 0), P(430, 0), P(430, 230), P(0, 230)], fill=(160, 215, 175), outline=GREEN)
    d.line([P(0, 0), P(430, 0)], fill=GREEN, width=12)
    d.line([P(430, 0), P(430, 230)], fill=GREEN, width=12)
    for k in range(6): d.line([P(40 + k * 3, 14 + k * 12), P(380 + k * 3, 14 + k * 12)], fill=BLUE, width=6)  # cards
    gx = P(10, 0); d.line([P(14, 10), P(14, 230)], fill=GREEN, width=14)
    rx, ry = P(80, -32); d.ellipse((rx - 30, ry - 30, rx + 30, ry + 30), fill=BLACK, outline=INK, width=3)
    d.ellipse((rx - 34, ry - 34, rx + 34, ry + 34), outline=(20, 20, 20), width=5)
    servo(d, rx + 40, ry + 20, 70, 36, SERVO, "360")
    tx, ty = P(260, -18); tcrt(d, tx - 12, ty + 10, 24, 50)
    d.polygon([P(-40, -50), P(420, -50), P(420, -80), P(-40, -80)], fill=BLACK)
    callout(d, (590, 120), "Gap gate 1 clips\nin here (gate 2 if\nyou double-sleeve).\nNotches on top =\ngate number", P(14, 200))
    callout(d, (20, 620), "Roller + 2 O-rings 27x3.1\non the 360 servo\n(2 x M2x8)", (rx - 20, ry + 30))
    callout(d, (430, 620), "Hopper sensor under the\nfloor window (hot glue)", (tx, ty + 40))
    callout(d, (600, 380), "Cards face down,\nweight on top", P(300, 60))
    return im

# 6 tray + test ---------------------------------------------------------------------------------
def p6():
    im, d = panel(6, "Home sensor, tray, test", "Then open SortR: Machine > Shuffler")
    d.rectangle((120, 180, 480, 540), fill=BLACK, outline=INK, width=3)
    d.text((140, 190), "plate A (outside)", font=font(20), fill=WHITE)
    d.ellipse((240, 300, 360, 420), fill=(90, 90, 95), outline=INK, width=2)
    d.rectangle((318, 340, 338, 372), fill=(15, 15, 15))       # window
    tcrt(d, 345, 330, 70, 26)
    for x in (430, 460): d.rectangle((x, 320, x + 6, 380), fill=WHITE)
    callout(d, (520, 160), "Home sensor: eyes into the\nsmall window, board zip-tied\nthrough the 2 slots", (380, 340))
    d.rounded_rectangle((520, 470, 820, 560), 10, fill=RED, outline=INK, width=3)
    callout(d, (540, 600), "Tray in front of the flap", (650, 510))
    d.rounded_rectangle((60, 580, 500, 740), 12, fill=WHITE, outline=GREEN, width=3)
    d.multiline_text((80, 592), "Test in this order:\nHome\n> Pocket 1 to the hopper\n> Feed one card > Open the flap",
                     font=font(21), fill=INK, spacing=6)
    return im

def guide():
    panels = [p1(), p2(), p3(), p4(), p5(), p6()]
    W, H = PW * 2 + 60, PH * 3 + 200
    im = Image.new("RGB", (W, H), (230, 228, 222)); d = ImageDraw.Draw(im)
    d.text((40, 40), "Sleeve shuffler: build it in 6 steps", font=font(52), fill=INK)
    d.text((40, 110), "Screws: 6 x M3x16, 6 x M3x12, 2 x M3x6, 4 x M2x8.   Never 12 V: everything runs on 5 V.",
           font=font(26, False), fill=INK)
    for i, p in enumerate(panels):
        im.paste(p, (20 + (i % 2) * (PW + 20), 180 + (i // 2) * (PH + 6)))
    im.save(f"{OUT}/shuffler_build_guide.png")

# wiring ------------------------------------------------------------------------------------------
def wiring():
    W, H = 1900, 1380
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    d.text((40, 30), "Shuffler wiring (on the sorter's Pi)", font=font(48), fill=INK)
    d.text((40, 95), "5 V only. Sensors on 3.3 V. All grounds joined.", font=font(26, False), fill=INK)
    # Pi header
    px, py = 820, 200
    d.rounded_rectangle((px - 40, py - 40, px + 200, py + 900), 18, fill=(40, 120, 70), outline=INK, width=3)
    d.text((px - 20, py - 30), "Raspberry Pi 5", font=font(24), fill=WHITE)
    pins = {}
    for n in range(1, 41):
        r, c = (n - 1) // 2, (n - 1) % 2
        x, y = px + 50 + c * 60, py + 20 + r * 42
        d.ellipse((x - 12, y - 12, x + 12, y + 12), fill=(220, 190, 80), outline=INK, width=2)
        pins[n] = (x, y)
    names = {1: "3.3V", 6: "GND", 7: "GPIO4", 12: "GPIO18", 16: "GPIO23", 18: "GPIO24", 22: "GPIO25", 35: "GPIO19", 3: "SDA", 5: "SCL"}
    def pinlabels():
        for n, t in names.items():
            x, y = pins[n]
            f = font(18); tx = f"{t}  pin {n}"; tw = d.textlength(tx, font=f)
            bx = px - 52 - tw if n % 2 else px + 212
            d.rounded_rectangle((bx - 6, y - 15, bx + tw + 6, y + 15), 6, fill=WHITE, outline=INK, width=2)
            d.text((bx, y), tx, font=f, fill=INK, anchor="lm")
    def wire(a, b, col, w=6, via=None):
        pts = [a] + (via or []) + [b]; d.line(pts, fill=col, width=w, joint="curve")
    # ULN2003 board
    ux, uy = 1250, 260
    d.rounded_rectangle((ux, uy, ux + 300, uy + 260), 12, fill=(30, 110, 60), outline=INK, width=3)
    d.text((ux + 20, uy + 14), "ULN2003 board", font=font(24), fill=WHITE)
    ins = []
    for k, t in enumerate(["IN1", "IN2", "IN3", "IN4"]):
        y = uy + 70 + k * 38; d.ellipse((ux - 10, y - 9, ux + 8, y + 9), fill=YEL, outline=INK); d.text((ux + 16, y), t, font=font(19), fill=WHITE, anchor="lm"); ins.append((ux, y))
    for k, t in enumerate(["+ 5V", "− GND"]):
        y = uy + 110 + k * 50; d.ellipse((ux + 290, y - 9, ux + 308, y + 9), fill=YEL, outline=INK); d.text((ux + 280, y), t, font=font(19), fill=WHITE, anchor="rm")
    cols = [(230, 120, 30), (230, 200, 40), (60, 170, 230), (180, 90, 200)]
    for k, pin in enumerate([12, 16, 18, 22]):
        x, y = pins[pin]; wire((x, y), ins[k], cols[k], 5, [(x + 270 + k * 25, y), (x + 270 + k * 25, ins[k][1])])
    stepper(d, ux + 150, uy + 380, 60)
    d.text((ux + 230, uy + 360), "28BYJ-48\n(wheel)", font=font(22), fill=INK)
    d.line((ux + 150, uy + 260, ux + 150, uy + 330), fill=(240, 240, 240), width=10)
    # power
    wx, wy = 1300, 820
    d.rounded_rectangle((wx, wy, wx + 160, wy + 80), 10, fill=(250, 120, 60), outline=INK, width=3); d.text((wx + 18, wy + 22), "+5V Wago", font=font(22), fill=WHITE)
    d.rounded_rectangle((wx + 220, wy, wx + 380, wy + 80), 10, fill=(60, 60, 65), outline=INK, width=3); d.text((wx + 240, wy + 22), "GND Wago", font=font(22), fill=WHITE)
    d.text((wx, wy + 100), "from the 5 V 10 A brick", font=font(22, False), fill=INK)
    wire((ux + 308, uy + 110), (wx + 80, wy), RED, 7, [(ux + 360, uy + 110), (ux + 360, wy - 60), (wx + 80, wy - 60)])
    wire((ux + 308, uy + 160), (wx + 300, wy), (20, 20, 20), 7, [(ux + 400, uy + 160), (ux + 400, wy)])
    # PCA9685
    sx, sy = 60, 420
    d.rounded_rectangle((sx, sy, sx + 460, sy + 220), 12, fill=(30, 70, 160), outline=INK, width=3)
    d.text((sx + 20, sy + 14), "Servo board (PCA9685)", font=font(20), fill=WHITE)
    for ch in range(16):
        x = sx + 30 + ch * 26; d.rectangle((x, sy + 60, x + 18, sy + 120), fill=(20, 20, 20))
        d.text((x + 9, sy + 140), str(ch), font=font(14), fill=WHITE, anchor="mm")
    for ch, lab, yy in ((8, "Roller servo (360)\nchannel 8", 720), (9, "Flap servo (MG90S)\nchannel 9", 720)):
        x = sx + 39 + ch * 26
        d.rectangle((x - 9, sy + 60, x + 9, sy + 120), fill=ORANGE)
        servo(d, 80 if ch == 8 else 360, yy, 90, 44, SERVO)
        wire((x, sy + 120), ((80 if ch == 8 else 360) + 45, yy), (200, 120, 40), 5)
        d.multiline_text((80 if ch == 8 else 360, yy + 60), lab, font=font(20), fill=INK, spacing=4)
    d.text((sx + 20, sy + 175), "Brown = GND edge, red = middle, orange = signal", font=font(17, False), fill=WHITE)
    # sensors
    for k, (pin, lab) in enumerate(((7, "Home sensor\n(plate A)"), (35, "Hopper sensor\n(under the floor)"))):
        x0, y0 = 100 + k * 300, 1010
        tcrt(d, x0, y0, 60, 110)
        for j, (t, col) in enumerate((("VCC", RED), ("GND", (20, 20, 20)), ("DO", (40, 170, 220)))):
            d.text((x0 + 70, y0 + 20 + j * 30), t, font=font(17), fill=INK)
        d.multiline_text((x0, y0 + 130), lab, font=font(20), fill=INK, spacing=4)
        X, Y = pins[pin]
        wire((x0 + 30, y0 - 14), (X, Y), (40, 170, 220), 5, [(x0 + 30, Y + (40 if k else 0)), (X - 60, Y + (40 if k else 0)), (X - 60, Y)])
        X1, Y1 = pins[1]
        wire((x0 + 10, y0 - 14), (X1, Y1), RED, 4, [(x0 + 10, 180 + k * 10), (X1 - 100 - k * 10, 180 + k * 10), (X1 - 100 - k * 10, Y1)])
    pinlabels()
    callout(d, (40, 1300), "Sensors' VCC on 3.3 V (pin 1), NEVER 5 V.  Their GND to any Pi GND (e.g. pin 6).", None, RED, 22)
    callout(d, (1150, 1100), "Never 12 V without a buck converter", None, RED, 22)
    im.save(f"{OUT}/shuffler_wiring.png")

guide(); wiring()
