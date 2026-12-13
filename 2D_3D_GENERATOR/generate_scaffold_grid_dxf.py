"""
generate_scaffold_grid_dxf.py
Gridline-dimensioned scaffold drawing generator (letters/numbers/levels,
dimension chains, tie markers) - implements the behaviour described in
STAAD_Grid_Dimensioning_Prompt.md: grid detection from merged standard
coverage, lift-level detection from merged horizontal coverage, plan views
grouped into consecutive "TYPICAL FOR LEVEL ..." runs, one elevation view per
*every* main grid line (grouped only when truly identical), full dimension
chains with an assert-sum self-check, and a compass/orientation CONFIG.

Outputs (same four-file contract as generate_scaffold_dxf.py, so either
script can be selected by ENGINEERING_DRAWING_FORMAT without changing the
report pipeline):
  dxf_output/scaffold_grid_plans.dxf / _front.dxf / _side.dxf / _3d.dxf
  pdf_output/{DRAWING_NO}-PLAN-VIEW.pdf / -FRONT-VIEW.pdf / -SIDE-VIEW.pdf / -3D-VIEW.pdf
Each PDF may now contain several pages (one per plan-level group, or one per
batch of up to CONFIG["ELEV_PER_SHEET"] grid-line elevations) - the filename
stays fixed so generate_report.py's collect_engineering_drawings() still
finds exactly one PDF per view category.

Gridline convention (defaults, all overridable in CONFIG below):
  X axis  ->  lettered columns  A, B, C ...   (EAST -> WEST by default)
  Z axis  ->  numbered rows     1, 2, 3 ...   (SOUTH -> NORTH by default)
  Y axis  ->  levels            BASE, EL0, EL1 ...

Usage:
  py generate_scaffold_grid_dxf.py [staad_file.txt]
  (Falls back to staad_input.txt then embedded sample data.)
"""

from __future__ import annotations
from collections import defaultdict
import math, os, sys
import re
from pathlib import Path

from engineering_sheet_pdf import export_engineering_sheet_pdfs

os.environ.setdefault("XDG_CACHE_HOME", str((Path.cwd() / ".ezdxf_cache").resolve()))
try:
    import ezdxf
    from ezdxf import units
    from ezdxf.enums import TextEntityAlignment
except ImportError:
    ezdxf = units = TextEntityAlignment = None

# ── CONFIG - every tunable value lives here ──────────────────────────────────
CONFIG = {
    # geometry / drawing scale (model units are metres; SCALE converts to mm on save)
    "SCALE": 1000,
    "GAP": 0.06,
    "BUBBLE_RADIUS": 0.12,
    "TEXT_H": 0.09,
    "TEXT_H_SMALL": 0.07,
    "ARROW_SIZE": 0.06,
    "DIM_CHAIN_OFFSET": 0.38,
    "DIM_TOTAL_OFFSET": 0.62,
    "BUBBLE_OFFSET": 0.92,
    "DIM_TEXT_OFFSET": 0.17,
    "TIE_MARK_SIZE": 0.12,
    "STANDARD_DOT_RADIUS": 0.035,
    "TALL_ELEVATION_HEIGHT": 10.0,   # lie a structure taller than this on its side when drawn radial

    # parsing / grid-detection tolerances (metres)
    "TOL": 0.01,
    "MIN_STD_LEN": 0.5,          # merged vertical run that counts as "a standard stands here"
    "MIN_STD_PER_LINE": 2,       # standards sharing a coordinate before it's a main grid line
    "MAIN_LINE_DENSITY_FRACTION": 0.55,  # share of the other axis's lines a real grid line must touch
    "LIFT_FRACTION": 0.4,        # elevation kept as a lift level if total horiz. length >= this * max

    # orientation / compass (see spec section 6)
    "COMPASS": {"+X": "WEST", "-X": "EAST", "+Z": "NORTH", "-Z": "SOUTH"},
    "PLAN_TOP": "SOUTH",          # which compass word is drawn at the top of the plan
    "LETTER_AXIS": "X",           # letters run along X, numbers along the other axis
    "FRONT_FROM": "SOUTH",        # front elevations: fixed Z (numbers), viewed from here looking across
    "SIDE_FROM": "EAST",          # side elevations: fixed X (letters), viewed from here looking across
    "SHOW_PLANT_NORTH_ARROW": True,
    "SKIP_LETTERS": "",           # e.g. "IO" to skip I and O

    # what to draw / how to group
    "SHOW_LINES_WITHOUT_STANDARDS": False,
    "SHOW_SECONDARY_DIMENSIONS": False,
    "ELEV_PER_SHEET": 4,
    "STRUCTURE_LABEL": "SCAFFOLD",  # e.g. set to "TOWER SCAFFOLD" for a tower-specific title

    # style
    "PIPE_COLOR": 1,
    "DIM_COLOR": 5,
    "BUBBLE_COLOR": 1,
    "TIE_COLOR": 6,
    "STANDARD_COLOR": 7,
}

# flat aliases used throughout the drawing code below (kept short on purpose)
SCALE        = CONFIG["SCALE"]
GAP          = CONFIG["GAP"]
BR           = CONFIG["BUBBLE_RADIUS"]
TH           = CONFIG["TEXT_H"]
TH_SM        = CONFIG["TEXT_H_SMALL"]
ARROW_SZ     = CONFIG["ARROW_SIZE"]
DIM_CHAIN    = CONFIG["DIM_CHAIN_OFFSET"]
DIM_TOTAL    = CONFIG["DIM_TOTAL_OFFSET"]
BUBBLE_OFF   = CONFIG["BUBBLE_OFFSET"]
DIM_TEXT_OFF = CONFIG["DIM_TEXT_OFFSET"]
TIE_MARK_SZ  = CONFIG["TIE_MARK_SIZE"]
STD_DOT_R    = CONFIG["STANDARD_DOT_RADIUS"]
TALL_ELEVATION_HEIGHT = CONFIG["TALL_ELEVATION_HEIGHT"]
TOL              = CONFIG["TOL"]
MIN_STD_LEN      = CONFIG["MIN_STD_LEN"]
MIN_STD_PER_LINE = CONFIG["MIN_STD_PER_LINE"]
LIFT_FRACTION    = CONFIG["LIFT_FRACTION"]

OUTPUT_DIR   = Path("dxf_output")
DEFAULT_INPUT = Path("staad_input.txt")

PIPE_COLOR = CONFIG["PIPE_COLOR"]
DIM_COLOR = CONFIG["DIM_COLOR"]
BUBBLE_COLOR = CONFIG["BUBBLE_COLOR"]
TIE_COLOR = CONFIG["TIE_COLOR"]
STANDARD_COLOR = CONFIG["STANDARD_COLOR"]

LAYER_COLOR  = {
    "PIPES": PIPE_COLOR,
    "GRIDLINE": DIM_COLOR,
    "DIMENSION": DIM_COLOR,
    "BUBBLE": BUBBLE_COLOR,
    "TIE": TIE_COLOR,
    "STANDARD": STANDARD_COLOR,
}

NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?")

# ── embedded sample (tiny fallback structure so the script never hard-fails
#    with no input at all - see load_input()) ────────────────────────────────
DATA = r"""
JOINT COORDINATES
1 0 0 0; 2 4 0 0; 3 4 0 4; 4 0 0 4;
5 0 1.7 0; 6 4 1.7 0; 7 4 1.7 4; 8 0 1.7 4;
9 0 3.7 0; 10 4 3.7 0; 11 4 3.7 4; 12 0 3.7 4;
MEMBER INCIDENCES
1 1 5; 2 2 6; 3 3 7; 4 4 8;
5 5 9; 6 6 10; 7 7 11; 8 8 12;
9 5 6; 10 6 7; 11 7 8; 12 8 5;
13 9 10; 14 10 11; 15 11 12; 16 12 9;
SUPPORTS
1 2 3 4 FIXED
"""


# ── input loading ─────────────────────────────────────────────────────────────
def load_input():
    if len(sys.argv) > 1:
        p = Path(sys.argv[1])
        return p.read_text(encoding="utf-8"), str(p)
    if DEFAULT_INPUT.exists():
        return DEFAULT_INPUT.read_text(encoding="utf-8"), str(DEFAULT_INPUT)
    return DATA, "embedded sample data"


# ── STAAD parser ──────────────────────────────────────────────────────────────
def parse_staad(text):
    joints, members = {}, {}
    jblock = mblock = ""
    in_j = in_m = False
    STOP = {"MEMBER PROPERTY", "ELEMENT", "SUPPORT", "LOAD", "DEFINE", "CONSTANT"}
    for line in text.splitlines():
        u = line.upper().strip()
        if "JOINT COORDINATES" in u:
            in_j, in_m = True, False; continue
        if "MEMBER INCIDENCES" in u:
            in_m, in_j = True, False; continue
        if any(k in u for k in STOP):
            in_j = in_m = False
        if in_j:  jblock += " " + line
        elif in_m: mblock += " " + line

    toks = jblock.replace(";", " ").split(); i = 0
    while i < len(toks):
        try:
            jid = int(toks[i]); x, y, z = float(toks[i+1]), float(toks[i+2]), float(toks[i+3])
            joints[jid] = (x, y, z); i += 4
        except (ValueError, IndexError): i += 1

    toks = mblock.replace(";", " ").split(); i = 0
    while i < len(toks):
        try:
            mid = int(toks[i]); a, b = int(toks[i+1]), int(toks[i+2])
            members[mid] = (a, b); i += 3
        except (ValueError, IndexError): i += 1

    for kw in ("REPEAT ALL", "REPEAT"):
        if kw in text.upper():
            print(f"  [WARN] STAAD '{kw}' generation command found - this script does not expand it; "
                  f"the drawing may be missing members/joints it would have generated.")
            break

    return joints, members, parse_supports(text)


def _is_int_token(token):
    try:
        int(float(token))
        return True
    except ValueError:
        return False


def _as_int(token):
    return int(float(token))


def expand_id_tokens(tokens):
    ids = []
    i = 0
    while i < len(tokens):
        token = tokens[i].upper()
        if not _is_int_token(token):
            i += 1
            continue
        start = _as_int(token)
        if i + 2 < len(tokens) and tokens[i + 1].upper() == "TO" and _is_int_token(tokens[i + 2]):
            end = _as_int(tokens[i + 2])
            step = 1 if end >= start else -1
            ids.extend(range(start, end + step, step))
            i += 3
        else:
            ids.append(start)
            i += 1
    return ids


def join_staad_continuation_lines(text):
    return re.sub(r"\s+-\s*\n\s*", " ", text)


def parse_supports(text):
    text = join_staad_continuation_lines(text)
    support_keywords = {
        "FIXED", "PINNED", "ENFORCED", "SPRING", "ELASTIC", "INCLINED",
        "MULTILINEAR", "COMPRESSION", "TENSION", "BUT", "FX", "FY", "FZ",
        "MX", "MY", "MZ", "KFX", "KFY", "KFZ", "KMX", "KMY", "KMZ",
    }
    stop_headers = {
        "LOAD", "MEMBER", "ELEMENT", "DEFINE", "CONSTANT", "PERFORM",
        "PARAMETER", "CHECK", "FINISH", "UNIT", "JOINT", "START", "END",
    }
    supports = {}
    in_supports = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("SUPPORTS"):
            in_supports = True
            line = line[len("SUPPORTS"):].strip()
            if not line:
                continue
            upper = line.upper()
        elif in_supports and any(upper.startswith(header) for header in stop_headers):
            break
        if not in_supports:
            continue

        line = line.replace(";", " ")
        tokens = line.split()
        if not tokens:
            continue

        split_at = len(tokens)
        for i, token in enumerate(tokens):
            if token.upper() in support_keywords:
                split_at = i
                break
        ids = expand_id_tokens(tokens[:split_at])
        spec = " ".join(tokens[split_at:]).strip()
        if ids and spec:
            for joint_id in ids:
                supports[joint_id] = spec
    return supports


def tie_joints_from_supports(joints, supports, tol=0.003):
    if not supports or not joints:
        return []
    ties = []
    for jid, spec in sorted(supports.items()):
        if jid not in joints:
            continue
        upper = spec.upper()
        released = set()
        if " BUT " in f" {upper} ":
            released = set(upper.split("BUT", 1)[1].split())
        if "FY" in released:
            ties.append(jid)
    return ties


# ── Canvas ────────────────────────────────────────────────────────────────────
class Canvas:
    def __init__(self): self.entities = []

    def line(self, p0, p1, layer="PIPES", ltype=None, color=None):
        self.entities.append(("LINE", tuple(p0), tuple(p1), layer, color, ltype))

    def circle(self, center, radius, layer="BUBBLE", color=None):
        self.entities.append(("CIRCLE", tuple(center), radius, layer, color))

    def text(self, txt, pos, height=TH, rotation=0.0, layer="DIMENSION", color=None, align="left"):
        self.entities.append(("TEXT", str(txt), tuple(pos), height, rotation, layer, color, align))

    def bounds(self):
        pts = []
        for e in self.entities:
            if e[0] == "LINE": pts += [e[1], e[2]]
            elif e[0] == "CIRCLE": cx,cy=e[1]; r=e[2]; pts+=[(cx-r,cy-r),(cx+r,cy+r)]
            elif e[0] == "TEXT": pts.append(e[2])
        if not pts: return (0,0,1,1)
        xs=[p[0] for p in pts]; ys=[p[1] for p in pts]
        return (min(xs),min(ys),max(xs),max(ys))


# ── DXF save ──────────────────────────────────────────────────────────────────
def _lc(layer, explicit=None):
    return explicit if explicit is not None else LAYER_COLOR.get(layer, 5)


def _ta(align):
    if TextEntityAlignment is None: return None
    return {"center": TextEntityAlignment.MIDDLE_CENTER,
            "right":  TextEntityAlignment.MIDDLE_RIGHT}.get(align, TextEntityAlignment.LEFT)


def _add_text(layout, txt, pt, h, rot, layer, color, align):
    a = _ta(align)
    att = {"layer": layer, "color": color, "height": h, "rotation": rot}
    if a is None or align == "left":
        layout.add_text(txt, dxfattribs={**att, "insert": pt})
    else:
        layout.add_text(txt, dxfattribs={**att, "insert": pt,
                                          "halign": 1 if align == "center" else 2,
                                          "valign": 2, "align_point": pt})


def save_dxf(canvas, path):
    if ezdxf is None:
        _save_plain(canvas, path); return
    doc = ezdxf.new("R2010")
    doc.units = units.MM
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LUNITS"] = 2
    for name, color in LAYER_COLOR.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    try:
        if "DASHED" not in doc.linetypes:
            doc.linetypes.add("DASHED", [0.6, 0.4, -0.2])
    except Exception:
        pass

    msp = doc.modelspace()
    xmin,ymin,xmax,ymax = canvas.bounds()
    cx=(xmin+xmax)/2; cy=(ymin+ymax)/2
    def tx(pt): return ((pt[0]-cx)*SCALE, (pt[1]-cy)*SCALE, 0.0)

    for e in canvas.entities:
        if e[0] == "LINE":
            _,p0,p1,layer,color,ltype = e
            att = {"layer": layer, "color": _lc(layer, color)}
            if ltype == "DASHED": att["linetype"] = "DASHED"
            msp.add_line(tx(p0), tx(p1), dxfattribs=att)
        elif e[0] == "CIRCLE":
            _,cen,r,layer,color = e
            msp.add_circle(tx(cen), r*SCALE, dxfattribs={"layer":layer,"color":_lc(layer,color)})
        elif e[0] == "TEXT":
            _,txt,pos,h,rot,layer,color,align = e
            _add_text(msp, txt, tx(pos), h*SCALE, rot, layer, _lc(layer,color), align)

    h = max((ymax-ymin)*SCALE, 1000.0)
    doc.set_modelspace_vport(height=h+200, center=(0,0))
    doc.saveas(path)


def _save_plain(canvas, path):
    xmin,ymin,xmax,ymax = canvas.bounds()
    cx=(xmin+xmax)/2; cy=(ymin+ymax)/2
    def tx(pt): return ((pt[0]-cx)*SCALE, (pt[1]-cy)*SCALE)
    def n(v): return f"{v:.4f}".rstrip("0").rstrip(".")
    out = [
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n"
        "9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLTYPE\n70\n2\n"
        "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid\n72\n65\n73\n0\n40\n0\n"
        "0\nLTYPE\n2\nDASHED\n70\n0\n3\nDashed\n72\n65\n73\n2\n40\n240\n49\n120\n74\n0\n49\n-120\n74\n0\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nLAYER\n70\n5\n"
        f"0\nLAYER\n2\nPIPES\n70\n0\n62\n{PIPE_COLOR}\n6\nCONTINUOUS\n"
        f"0\nLAYER\n2\nGRIDLINE\n70\n0\n62\n{DIM_COLOR}\n6\nDASHED\n"
        f"0\nLAYER\n2\nDIMENSION\n70\n0\n62\n{DIM_COLOR}\n6\nCONTINUOUS\n"
        f"0\nLAYER\n2\nBUBBLE\n70\n0\n62\n{BUBBLE_COLOR}\n6\nCONTINUOUS\n"
        f"0\nLAYER\n2\nTIE\n70\n0\n62\n{TIE_COLOR}\n6\nCONTINUOUS\n"
        f"0\nLAYER\n2\nSTANDARD\n70\n0\n62\n{STANDARD_COLOR}\n6\nCONTINUOUS\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
    ]
    for e in canvas.entities:
        if e[0] == "LINE":
            _,p0,p1,layer,color,ltype = e
            t0=tx(p0); t1=tx(p1); lt="DASHED" if ltype=="DASHED" else "CONTINUOUS"
            out.append(f"0\nLINE\n8\n{layer}\n6\n{lt}\n"
                       f"10\n{n(t0[0])}\n20\n{n(t0[1])}\n30\n0\n"
                       f"11\n{n(t1[0])}\n21\n{n(t1[1])}\n31\n0")
        elif e[0] == "CIRCLE":
            _,cen,r,layer,color = e; tc=tx(cen)
            out.append(f"0\nCIRCLE\n8\n{layer}\n10\n{n(tc[0])}\n20\n{n(tc[1])}\n30\n0\n40\n{n(r*SCALE)}")
        elif e[0] == "TEXT":
            _,txt,pos,h,rot,layer,color,align = e; tp=tx(pos)
            out.append(f"0\nTEXT\n8\n{layer}\n10\n{n(tp[0])}\n20\n{n(tp[1])}\n30\n0\n40\n{n(h*SCALE)}\n1\n{txt}\n50\n{n(rot)}")
    out.append("0\nENDSEC\n0\nEOF")
    path.write_text("\n".join(out)+"\n", encoding="ascii")


# ── member classification (spec section 2) ────────────────────────────────────
def classify_direction(pa, pb, tol=TOL):
    """V / HX / HZ / DX / DZ / OTHER - see spec section 2. Never used to decide
    whether to DRAW a member (everything is still drawn); only used to decide
    whether a member counts toward standards / grid lines / lift levels."""
    dx = abs(pa[0] - pb[0]); dy = abs(pa[1] - pb[1]); dz = abs(pa[2] - pb[2])
    if dx <= tol and dz <= tol and dy > tol:
        return "V"
    if dy <= tol and dz <= tol and dx > tol:
        return "HX"
    if dy <= tol and dx <= tol and dz > tol:
        return "HZ"
    if dz <= tol and dx > tol and dy > tol:
        return "DX"
    if dx <= tol and dz > tol and dy > tol:
        return "DZ"
    return "OTHER"


def merge_intervals(intervals, tol=TOL):
    """Sort and join any (lo, hi) intervals that touch or overlap within tol -
    turns many split member pieces (ladder-beam splits etc.) into continuous
    coverage runs. See spec section 2."""
    if not intervals:
        return []
    ivs = sorted((min(a, b), max(a, b)) for a, b in intervals)
    merged = [list(ivs[0])]
    for lo, hi in ivs[1:]:
        if lo <= merged[-1][1] + tol:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


# ── grid analysis (spec section 3) ────────────────────────────────────────────
def grid_vals(joints, axis, tol=0.012):
    """Every distinct coordinate on `axis` across all joints - a last-resort
    fallback when there isn't enough vertical-member data to find standards."""
    raw = sorted(p[axis] for p in joints.values())
    merged = []
    for v in raw:
        if not merged or abs(v - merged[-1]) > tol:
            merged.append(round(v, 3))
    return merged


def find_standard_positions(joints, members, tol=TOL):
    """{(x, z) rounded: merged vertical (lo, hi) runs} for every plan position
    whose standards/risers reach at least CONFIG['MIN_STD_LEN'] of continuous
    vertical coverage at some height - a short ladder-beam rung never
    qualifies. See spec section 3."""
    by_xz = defaultdict(list)
    for a, b in members.values():
        pa, pb = joints.get(a), joints.get(b)
        if pa is None or pb is None:
            continue
        if classify_direction(pa, pb, tol) != "V":
            continue
        key = (round(pa[0], 3), round(pa[2], 3))
        by_xz[key].append((pa[1], pb[1]))

    out = {}
    for key, ivs in by_xz.items():
        merged = merge_intervals(ivs, tol)
        longest = max((hi - lo for lo, hi in merged), default=0.0)
        if longest >= MIN_STD_LEN:
            out[key] = merged
    return out


def standards_at_level(standard_positions, y_level, tol=TOL):
    return tuple(sorted(
        key for key, runs in standard_positions.items()
        if any(lo - tol <= y_level <= hi + tol for lo, hi in runs)
    ))


def _provisional_grid_lines(standard_positions, axis):
    counts = defaultdict(int)
    for (x, z) in standard_positions:
        counts[round(x if axis == 0 else z, 3)] += 1
    return sorted(v for v, c in counts.items() if c >= MIN_STD_PER_LINE)


def grid_axis_values(joints, standard_positions, axis, tol=TOL):
    """Main grid-line coordinates on `axis` - distinct standard-position
    coordinates shared by at least CONFIG['MIN_STD_PER_LINE'] standards.

    A count alone isn't enough: a local feature built into the middle of the
    structure (an internal stair/landing opening, say) can easily put two or
    more standards on the very same coordinate without that coordinate being
    a real bay-defining column line the way the outer frame's lines are - the
    tell is that a real grid line's standards sit at (nearly) every position
    the *other* axis's grid lines are at, while a local feature's only touch
    a handful of them. So once both axes have enough provisional lines to make
    that comparison meaningful, keep only the ones whose standards cover at
    least CONFIG['MAIN_LINE_DENSITY_FRACTION'] of the other axis's provisional
    positions - with graceful fallbacks throughout so even a tiny project
    (one bay, one lift) still gets usable grid lines instead of an empty list.
    """
    this_lines = _provisional_grid_lines(standard_positions, axis)
    other_axis = 2 if axis == 0 else 0
    other_lines = _provisional_grid_lines(standard_positions, other_axis)

    lines = this_lines
    if len(this_lines) >= 3 and len(other_lines) >= 3:
        other_set = set(other_lines)
        this_set = set(this_lines)
        other_touched = defaultdict(set)
        for (x, z) in standard_positions:
            key = round(x if axis == 0 else z, 3)
            if key not in this_set:
                continue
            other_touched[key].add(round(z if axis == 0 else x, 3))
        density = CONFIG["MAIN_LINE_DENSITY_FRACTION"]
        kept = [
            v for v in this_lines
            if len(other_touched.get(v, set()) & other_set) / len(other_set) >= density
        ]
        if len(kept) >= 2:
            lines = sorted(kept)

    if len(lines) < 2:
        lines = sorted({round(x if axis == 0 else z, 3) for (x, z) in standard_positions})
    if len(lines) < 2:
        lines = grid_vals(joints, axis, tol)
    return lines


# ── lift levels (spec section 4) ──────────────────────────────────────────────
def compute_base_elevation(joints, supports, tol=TOL):
    support_ys = [joints[j][1] for j in supports if j in joints]
    if support_ys:
        return round(min(support_ys), 3)
    return round(min((p[1] for p in joints.values()), default=0.0), 3)


def compute_lift_levels(joints, members, tol=TOL):
    """Elevations with enough merged horizontal coverage to be a real
    working/lift level: total horizontal member length at that elevation
    >= CONFIG['LIFT_FRACTION'] * the maximum total at any elevation. See spec
    section 4 - this is what keeps the kicker lift and drops stray guardrail
    levels in with the rest without hard-coding either."""
    totals = defaultdict(float)
    for a, b in members.values():
        pa, pb = joints.get(a), joints.get(b)
        if pa is None or pb is None:
            continue
        direction = classify_direction(pa, pb, tol)
        if direction not in ("HX", "HZ"):
            continue
        y = round((pa[1] + pb[1]) / 2.0, 3)
        totals[y] += math.hypot(pb[0] - pa[0], pb[2] - pa[2])
    if not totals:
        return sorted({round(p[1], 3) for p in joints.values()})
    threshold = LIFT_FRACTION * max(totals.values())
    return sorted(y for y, total in totals.items() if total >= threshold)


def level_label_map(lift_levels):
    return {y: f"EL{i}" for i, y in enumerate(lift_levels)}


def combined_level_list(base_y, lift_levels, level_labels):
    """[(label, y), ...] ascending, BASE first, for drawing the full elevation
    level chain (BASE -> EL0 -> EL1 -> ... -> top)."""
    items = [("BASE", base_y)]
    items += [(level_labels[y], y) for y in lift_levels]
    items.sort(key=lambda t: t[1])
    # de-duplicate in the rare case BASE coincides with EL0 (no kicker offset)
    out, seen_y = [], set()
    for label, y in items:
        key = round(y, 4)
        if key in seen_y:
            continue
        seen_y.add(key)
        out.append((label, y))
    return out


def fmt_elev(y):
    sign = "+" if y >= -1e-9 else "-"
    return f"{sign}{abs(y):.3f}"


def fmt_mm(v):
    mm = v * 1000
    return str(int(round(mm))) if abs(mm-round(mm)) < 0.5 else f"{mm:.1f}"


def mm_int(v):
    """Millimetres rounded to the nearest whole mm - the unit every dimension
    chain is asserted in (see assert_chain_sum)."""
    return int(round(v * 1000))


def assert_chain_sum(total_value, part_values, label):
    """Every dimension chain must sum exactly (to the nearest mm, which is
    what gets printed) to its overall dimension - spec section 8's forcing
    check. Raises loudly on mismatch rather than silently drawing a chain
    that lies about its own total."""
    total_mm = mm_int(total_value)
    parts_mm = [mm_int(v) for v in part_values]
    if sum(parts_mm) != total_mm:
        raise AssertionError(
            f"Dimension chain '{label}' does not sum to its overall dimension: "
            f"parts {parts_mm} = {sum(parts_mm)} mm, expected {total_mm} mm"
        )


# ── grid labels (letters / numbers), compass-aware ────────────────────────────
def letter_labels(n):
    skip = set(CONFIG["SKIP_LETTERS"].upper())
    out, i = [], 0
    while len(out) < n:
        ch = chr(65 + i % 26) if i < 26 else chr(64 + i // 26) + chr(65 + i % 26)
        i += 1
        if ch not in skip:
            out.append(ch)
    return out


def number_labels(n):
    return [str(i + 1) for i in range(n)]


def axis_labels(axis, n):
    """axis 0 = X, axis 2 = Z. Whichever one CONFIG['LETTER_AXIS'] names gets
    letters; the other gets numbers."""
    letter_axis = 0 if CONFIG["LETTER_AXIS"].upper() == "X" else 2
    return letter_labels(n) if axis == letter_axis else number_labels(n)


def format_refs(items, single_word, plural_word):
    values = list(items)
    if not values:
        return ""
    word = single_word if len(values) == 1 else plural_word
    if len(values) == 1:
        return f"{word} {values[0]}"
    if len(values) == 2:
        return f"{word} {values[0]} & {values[1]}"
    return f"{word} {', '.join(values[:-1])} & {values[-1]}"


def line_key(p0, p1, precision=3):
    a = (round(p0[0], precision), round(p0[1], precision))
    b = (round(p1[0], precision), round(p1[1], precision))
    return tuple(sorted((a, b)))


def grid_range_label(labels):
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    return f"{labels[0]} - {labels[-1]}"


# ── plan-view signature / grouping (spec section 5) ───────────────────────────
def bay_coverage_signature(joints, members, y_level, xs, zs, tol=TOL):
    """Which elementary bays (between consecutive grid points), on every main
    grid line in both directions, are fully covered by merged horizontal
    member coverage at this level. Using merged coverage means member splits
    (ladder beams etc.) never make two otherwise-identical levels look
    different - see spec section 5.1."""
    hx_runs = defaultdict(list)  # z -> (x0, x1) intervals, from HX members
    hz_runs = defaultdict(list)  # x -> (z0, z1) intervals, from HZ members
    for a, b in members.values():
        pa, pb = joints.get(a), joints.get(b)
        if pa is None or pb is None:
            continue
        if abs(pa[1] - y_level) > tol or abs(pb[1] - y_level) > tol:
            continue
        direction = classify_direction(pa, pb, tol)
        if direction == "HX":
            hx_runs[round((pa[2] + pb[2]) / 2.0, 3)].append((pa[0], pb[0]))
        elif direction == "HZ":
            hz_runs[round((pa[0] + pb[0]) / 2.0, 3)].append((pa[2], pb[2]))

    bays = []
    for z, ivs in hx_runs.items():
        merged = merge_intervals(ivs, tol)
        for i in range(len(xs) - 1):
            lo, hi = xs[i], xs[i + 1]
            if any(m_lo <= lo + tol and m_hi >= hi - tol for m_lo, m_hi in merged):
                bays.append(("HX", z, i))
    for x, ivs in hz_runs.items():
        merged = merge_intervals(ivs, tol)
        for i in range(len(zs) - 1):
            lo, hi = zs[i], zs[i + 1]
            if any(m_lo <= lo + tol and m_hi >= hi - tol for m_lo, m_hi in merged):
                bays.append(("HZ", x, i))
    return tuple(sorted(bays))


def grouped_plan_levels(joints, members, standard_positions, xs, zs, y_levels, tol=TOL):
    """Levels with an identical plan signature, split into runs of consecutive
    levels (spec section 5.2) - each run becomes one plan sheet. Folding the
    standards-present-at-this-level set into the signature (on top of the bay
    coverage) is a conservative extra: it can only split an accidental
    false-merge further, never wrongly combine two really-different levels."""
    signatures = [
        (bay_coverage_signature(joints, members, y, xs, zs, tol),
         standards_at_level(standard_positions, y, tol))
        for y in y_levels
    ]
    groups = []
    i, n = 0, len(y_levels)
    while i < n:
        j = i + 1
        while j < n and signatures[j] == signatures[i]:
            j += 1
        groups.append(list(range(i, j)))
        i = j
    return groups


def plan_title_lines(y_levels, idx_group, level_labels):
    first_y, last_y = y_levels[idx_group[0]], y_levels[idx_group[-1]]
    first_label = level_labels.get(round(first_y, 3), "EL?")
    last_label = level_labels.get(round(last_y, 3), "EL?")
    structure = CONFIG["STRUCTURE_LABEL"]
    if len(idx_group) == 1:
        subtitle = f"LEVEL {first_label} ({fmt_elev(first_y)})"
    else:
        subtitle = f"TYPICAL FOR LEVEL {first_label} - {last_label}"
    return [f"{structure} PLAN VIEW", subtitle]


# ── elevation-view signature / grouping (spec section 7) ──────────────────────
def elevation_signature(joints, members, fixed_axis, fixed_value, h_axis, tol=TOL):
    lines = set()
    for a, b in members.values():
        pa, pb = joints.get(a), joints.get(b)
        if pa is None or pb is None:
            continue
        if abs(pa[fixed_axis] - fixed_value) > tol or abs(pb[fixed_axis] - fixed_value) > tol:
            continue
        p0, p1 = (pa[h_axis], pa[1]), (pb[h_axis], pb[1])
        if abs(p0[0] - p1[0]) > tol or abs(p0[1] - p1[1]) > tol:
            lines.add(line_key(p0, p1))
    return tuple(sorted(lines))


def grouped_gridline_views(joints, members, fixed_axis, fixed_values, h_axis, labels,
                            standards_on_axis, tol=TOL):
    groups = []
    seen = {}
    for idx, fixed_value in enumerate(fixed_values):
        if not CONFIG["SHOW_LINES_WITHOUT_STANDARDS"] and round(fixed_value, 3) not in standards_on_axis:
            print(f"  [WARN] grid line {labels[idx]} carries no standards - skipped "
                  f"(set SHOW_LINES_WITHOUT_STANDARDS=True to draw it anyway)")
            continue
        signature = elevation_signature(joints, members, fixed_axis, fixed_value, h_axis, tol)
        if not signature:
            continue
        ref = (idx, fixed_value, labels[idx])
        if signature in seen:
            groups[seen[signature]]["refs"].append(ref)
        else:
            seen[signature] = len(groups)
            groups.append({"signature": signature, "refs": [ref]})
    return groups


def face_label_for_group(group, n_values, axis):
    """'- SOUTH FACE' / '- NORTH FACE' (front, axis=2) or '- EAST FACE' /
    '- WEST FACE' (side, axis=0) for whichever outermost grid line(s) a group
    contains - spec section 7.2."""
    idxs = {ref[0] for ref in group["refs"]}
    sign = "X" if axis == 0 else "Z"
    low_word = CONFIG["COMPASS"].get(f"-{sign}")
    high_word = CONFIG["COMPASS"].get(f"+{sign}")
    labels = []
    if 0 in idxs and low_word:
        labels.append(low_word)
    if (n_values - 1) in idxs and high_word and high_word not in labels:
        labels.append(high_word)
    return " / ".join(f"{w} FACE" for w in labels)


def viewed_from_line(from_word, compass):
    opposite = {"SOUTH": "NORTH", "NORTH": "SOUTH", "EAST": "WEST", "WEST": "EAST"}
    return f"VIEWED FROM {from_word}, LOOKING {opposite.get(from_word, '')}"


# ── drawing primitives ────────────────────────────────────────────────────────
def arrow(canvas, tip, angle):
    for d in (math.radians(150), math.radians(-150)):
        end = (tip[0]+ARROW_SZ*math.cos(angle+d), tip[1]+ARROW_SZ*math.sin(angle+d))
        canvas.line(tip, end, layer="DIMENSION", color=DIM_COLOR)


def dim_h(canvas, x0, x1, y_line, y_struct, text_rotation=0.0):
    if abs(x1-x0) < 1e-6: return
    sign = math.copysign(1, y_line-y_struct)
    ys = y_struct + sign*GAP
    canvas.line((x0,ys),(x0,y_line),layer="DIMENSION", color=DIM_COLOR)
    canvas.line((x1,ys),(x1,y_line),layer="DIMENSION", color=DIM_COLOR)
    canvas.line((x0,y_line),(x1,y_line),layer="DIMENSION", color=DIM_COLOR)
    arrow(canvas,(x0,y_line),0.0); arrow(canvas,(x1,y_line),math.pi)
    canvas.text(fmt_mm(abs(x1-x0)),((x0+x1)/2, y_line+sign*DIM_TEXT_OFF),TH_SM,
                rotation=text_rotation, layer="DIMENSION",color=DIM_COLOR,align="center")


def dim_v(canvas, y0, y1, x_line, x_struct):
    if abs(y1-y0) < 1e-6: return
    sign = math.copysign(1, x_line-x_struct)
    xs = x_struct + sign*GAP
    canvas.line((xs,y0),(x_line,y0),layer="DIMENSION", color=DIM_COLOR)
    canvas.line((xs,y1),(x_line,y1),layer="DIMENSION", color=DIM_COLOR)
    canvas.line((x_line,y0),(x_line,y1),layer="DIMENSION", color=DIM_COLOR)
    arrow(canvas,(x_line,y0),math.pi/2); arrow(canvas,(x_line,y1),-math.pi/2)
    canvas.text(fmt_mm(abs(y1-y0)),(x_line+sign*DIM_TEXT_OFF,(y0+y1)/2),TH_SM,rotation=90,layer="DIMENSION",color=DIM_COLOR,align="center")


def bubble(canvas, cx, cy, label):
    canvas.circle((cx,cy), BR, layer="BUBBLE", color=BUBBLE_COLOR)
    canvas.text(label, (cx,cy), TH, layer="BUBBLE", color=STANDARD_COLOR, align="center")


def standard_dot(canvas, cx, cy):
    canvas.circle((cx, cy), STD_DOT_R, layer="STANDARD", color=STANDARD_COLOR)


def draw_tie_marker(canvas, center, size=TIE_MARK_SZ):
    """A small upward triangle - distinct from the round standard dots and
    round bubbles - marking where a tie lands, on plan and elevation views
    alike (see tie_joints_from_supports)."""
    cx, cy = center
    s = size
    p1 = (cx, cy + s)
    p2 = (cx - s * 0.87, cy - s * 0.5)
    p3 = (cx + s * 0.87, cy - s * 0.5)
    canvas.line(p1, p2, layer="TIE", color=TIE_COLOR)
    canvas.line(p2, p3, layer="TIE", color=TIE_COLOR)
    canvas.line(p3, p1, layer="TIE", color=TIE_COLOR)


def title_block_text(canvas, centre_x, base_y, lines):
    for i, text in enumerate(lines):
        y = base_y - i * 0.16
        canvas.text(text, (centre_x, y), TH_SM, layer="DIMENSION", color=PIPE_COLOR, align="center")


# ── radial / circular plan (e.g. a scaffold tower built around a tank) ─────────
def _ring_has_member_connectivity(points, cx, cz, joints, members):
    """A genuine radial/circular ring is BUILT from real circumferential members
    connecting each angularly-adjacent pair of ring nodes. An ordinary rectangular
    frame with symmetric interior features (a central ladder opening, symmetric
    handrail posts) can produce a set of points that are coincidentally equidistant
    from the centroid and evenly spaced in angle, with no such member anywhere -
    this checks the one thing that actually tells the two apart."""
    by_xz = {}
    for jid, p in joints.items():
        by_xz.setdefault((round(p[0], 3), round(p[2], 3)), set()).add(jid)

    ordered = sorted(points, key=lambda p: math.atan2(p[1] - cz, p[0] - cx))
    n = len(ordered)
    if n < 3:
        return False

    member_pairs = {frozenset(pair) for pair in members.values()}
    connected = 0
    for i in range(n):
        a_ids = by_xz.get(ordered[i], set())
        b_ids = by_xz.get(ordered[(i + 1) % n], set())
        if any(frozenset((a, b)) in member_pairs for a in a_ids for b in b_ids):
            connected += 1

    # Allow one missing link (e.g. an access gap in the ring) but otherwise require
    # the ring to actually be built from members, not just coincidentally equidistant.
    return connected >= n - 1


def detect_radial_rings(joints, members, min_ring_nodes=5, radius_tol_frac=0.06):
    """If the plan layout (X-Z) is radial/circular - concentric rings of evenly
    spaced nodes around a shared centre - return {'center', 'rings', 'bay_count',
    'bay_angle_deg'}; otherwise None, so the ordinary lettered/numbered gridline
    plan is used unchanged. Candidate rings are found from geometry alone (angularly
    uniform, tight radius tolerance, large share of all distinct plan positions),
    then every candidate must be confirmed against the actual STAAD member
    connectivity (_ring_has_member_connectivity) - a symmetric rectangular frame can
    coincidentally produce an evenly-spaced, equidistant point set with no real ring
    of members behind it, so coordinates alone are not enough."""
    plan = sorted({(round(p[0], 3), round(p[2], 3)) for p in joints.values()})
    if len(plan) < min_ring_nodes:
        return None

    cx = sum(p[0] for p in plan) / len(plan)
    cz = sum(p[1] for p in plan) / len(plan)
    with_r = sorted((math.hypot(x - cx, z - cz), x, z) for x, z in plan)

    bands = []
    for r, x, z in with_r:
        if bands and r - bands[-1][-1][0] < 0.1:
            bands[-1].append((r, x, z))
        else:
            bands.append([(r, x, z)])

    rings = []
    for band in bands:
        if len(band) < min_ring_nodes:
            continue
        avg_r = sum(b[0] for b in band) / len(band)
        if avg_r < 0.2:
            continue
        if max(abs(b[0] - avg_r) for b in band) > radius_tol_frac * max(avg_r, 1.0):
            continue
        points = [(b[1], b[2]) for b in band]
        angles = sorted(math.atan2(z - cz, x - cx) for x, z in points)
        n = len(angles)
        gaps = [(angles[(i + 1) % n] - angles[i]) % (2 * math.pi) for i in range(n)]
        expected_gap = (2 * math.pi) / n
        if max(gaps) > 2.5 * expected_gap or min(gaps) < expected_gap / 2.5:
            continue  # gaps too uneven - points bunched, not a real ring
        if not _ring_has_member_connectivity(points, cx, cz, joints, members):
            continue  # no real circumferential members - coincidental geometry only
        rings.append({'radius': avg_r, 'points': points})

    if not rings:
        return None
    bay_count = max(len(r['points']) for r in rings)
    if bay_count < min_ring_nodes:
        return None

    # A genuine radial/circular scaffold is BUILT from concentric rings, so the
    # vast majority of its distinct plan positions sit on one. A rectangular
    # grid can still throw up one accidental equal-radius, evenly-angled band
    # (by sheer symmetry) among dozens of positions that plainly don't ring
    # around the centre at all - reject those.
    ring_points = sum(len(r['points']) for r in rings)
    if ring_points < 0.3 * len(plan):
        return None

    return {
        'center': (cx, cz),
        'rings': sorted(rings, key=lambda r: r['radius']),
        'bay_count': bay_count,
        'bay_angle_deg': 360.0 / bay_count,
    }


def dim_radius(canvas, center, point, text=None, text_height=0.11, layer="DIMENSION"):
    cx, cy = center
    px, py = point
    angle = math.atan2(py - cy, px - cx)
    canvas.line(center, point, layer=layer, color=DIM_COLOR)
    arrow(canvas, point, angle)
    label = text if text is not None else f"R{fmt_mm(math.hypot(px - cx, py - cy))}"
    mid = ((cx + px) / 2.0, (cy + py) / 2.0)
    perp = angle + math.pi / 2
    off = text_height * 0.9
    label_pt = (mid[0] + off * math.cos(perp), mid[1] + off * math.sin(perp))
    deg = math.degrees(angle)
    if deg > 90 or deg < -90:
        deg += 180  # keep the label text upright/readable
    canvas.text(label, label_pt, text_height, rotation=deg, layer=layer, color=DIM_COLOR, align="center")


def dim_between(canvas, p0, p1, offset, text=None, text_height=0.11, layer="DIMENSION"):
    """Linear dimension between two arbitrary (not necessarily axis-aligned)
    points. `offset` is a signed perpendicular distance from p0-p1; its sign
    picks which side the dimension line is drawn on."""
    dx, dz = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dx, dz)
    if length < 1e-6:
        return
    ux, uz = dx / length, dz / length
    nx, nz = -uz, ux
    p0e = (p0[0] + nx * offset, p0[1] + nz * offset)
    p1e = (p1[0] + nx * offset, p1[1] + nz * offset)
    sign = math.copysign(1, offset)
    canvas.line((p0[0] + nx * GAP * sign, p0[1] + nz * GAP * sign), p0e, layer=layer, color=DIM_COLOR)
    canvas.line((p1[0] + nx * GAP * sign, p1[1] + nz * GAP * sign), p1e, layer=layer, color=DIM_COLOR)
    canvas.line(p0e, p1e, layer=layer, color=DIM_COLOR)
    angle = math.atan2(uz, ux)
    arrow(canvas, p0e, angle + math.pi)
    arrow(canvas, p1e, angle)
    label = text if text is not None else fmt_mm(length)
    mid = ((p0e[0] + p1e[0]) / 2.0, (p0e[1] + p1e[1]) / 2.0)
    off2 = text_height * 0.9 * sign
    label_pt = (mid[0] + nx * off2, mid[1] + nz * off2)
    deg = math.degrees(angle)
    if deg > 90 or deg < -90:
        deg += 180
    canvas.text(label, label_pt, text_height, rotation=deg, layer=layer, color=DIM_COLOR, align="center")


def _rings_at_level(radial, joints, y_level, tol):
    """Which of the model's overall rings (see detect_radial_rings, built from the
    whole model at once) actually have real nodes at this one plan page's elevation,
    filtered down to just those positions and re-sorted by angle. A radial tower's
    rings don't all necessarily run the full height - an apex ring that only exists
    at the very top boarded deck, or an outer-edge platform that isn't boarded at
    every lift - so what gets dimensioned on a given page has to be re-derived per
    page rather than assumed from the whole model's ring list (the old code always
    dimensioned the same pair of points regardless of page, which on every page but
    the one they actually belonged to meant dimensioning a line nothing was drawn
    on)."""
    cx, cz = radial['center']
    xz_to_ys = {}
    for p in joints.values():
        xz_to_ys.setdefault((round(p[0], 3), round(p[2], 3)), []).append(p[1])

    out = []
    for ring in radial['rings']:
        pts = [p for p in ring['points'] if any(abs(y - y_level) < tol for y in xz_to_ys.get(p, []))]
        if len(pts) < 2:
            continue
        pts.sort(key=lambda p: math.atan2(p[1] - cz, p[0] - cx))
        out.append({'radius': ring['radius'], 'points': pts})
    return out


def _ring_ledger_sample(ring, level_xz_to_jid, member_pairs):
    """One real, actually-connected bay chord (circumferential ledger) within this
    ring at this level, if any - most adjacent pairs qualify, but detect_radial_rings
    allows a ring to have one unconnected gap (e.g. an access opening), so this
    checks rather than assumes the first pair is a real member."""
    pts = ring['points']
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        ja, jb = level_xz_to_jid.get(a), level_xz_to_jid.get(b)
        if ja is not None and jb is not None and frozenset((ja, jb)) in member_pairs:
            return (a, b)
    return None


def _ring_pair_transom(ring_in, ring_out, level_xz_to_jid, member_pairs, cx, cz):
    """One real, actually-connected radial transom between two adjacent rings at
    this level, if any - some ring-to-ring steps have no connecting members at a
    given level at all (e.g. an edge platform only boarded at certain lifts), and
    there is nothing to dimension there (see _rings_at_level)."""
    for p_in in ring_in['points']:
        a_in = math.atan2(p_in[1] - cz, p_in[0] - cx)
        p_out = min(
            ring_out['points'],
            key=lambda p: abs(((math.atan2(p[1] - cz, p[0] - cx) - a_in + math.pi) % (2 * math.pi)) - math.pi),
        )
        ja, jb = level_xz_to_jid.get(p_in), level_xz_to_jid.get(p_out)
        if ja is not None and jb is not None and frozenset((ja, jb)) in member_pairs:
            return (p_in, p_out)
    return None


def draw_radial_plan(canvas, joints, members, radial, level_refs, tie_joints, ox, oz, tol=TOL):
    y_level = level_refs[0][1]
    for _, (a, b) in members.items():
        ya, yb = joints[a][1], joints[b][1]
        if abs(ya - y_level) < tol and abs(yb - y_level) < tol:
            canvas.line((ox + joints[a][0], oz + joints[a][2]),
                        (ox + joints[b][0], oz + joints[b][2]), layer="PIPES", color=PIPE_COLOR)

    cx, cz = radial['center']
    ccx, ccz = ox + cx, oz + cz
    canvas.circle((ccx, ccz), 0.05, layer="DIMENSION", color=DIM_COLOR)
    canvas.text("C/L", (ccx, ccz - 0.18), TH_SM, layer="DIMENSION", color=DIM_COLOR, align="center")

    for jid in tie_joints:
        pt = joints.get(jid)
        if pt is not None and abs(pt[1] - y_level) < tol:
            draw_tie_marker(canvas, (ox + pt[0], oz + pt[2]))

    rings_here = _rings_at_level(radial, joints, y_level, tol)
    level_xz_to_jid = {
        (round(p[0], 3), round(p[2], 3)): jid
        for jid, p in joints.items() if abs(p[1] - y_level) < tol
    }
    member_pairs = {frozenset(pair) for pair in members.values()}

    # One bay (ledger) dimension per distinct bay geometry actually present at this
    # level. An ordinary level has one uniform bay angle throughout, so this is just
    # one dimension as before - but a fully-boarded top deck can have inner rings
    # that merge into coarser bays nearer the centre, so every distinct bay count
    # present gets its own representative dimension instead of assuming the
    # innermost ring's bay stands for all of them.
    seen_bay_counts = set()
    for ring in rings_here:
        if len(ring['points']) in seen_bay_counts:
            continue
        ledger = _ring_ledger_sample(ring, level_xz_to_jid, member_pairs)
        if ledger is None:
            continue
        seen_bay_counts.add(len(ring['points']))
        p0 = (ox + ledger[0][0], oz + ledger[0][1])
        p1 = (ox + ledger[1][0], oz + ledger[1][1])
        mid = ((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)
        outward = 1 if math.hypot(mid[0] - ccx, mid[1] - ccz) >= ring['radius'] else -1
        dim_between(canvas, p0, p1, 0.2 * outward)

    # One transom (ring-to-ring pitch) dimension per adjacent ring pair that is
    # actually connected at this level - chained ring to ring, exactly like the
    # lettered-grid elevations' own bay-by-bay dimension chain, rather than a
    # separate radius leader per ring from the centre (which only ever touches the
    # ring at one end - the centre mark is a reference point, not a built thing - so
    # it wasn't a real two-point dimension and is dropped in favour of this chain).
    for ring_in, ring_out in zip(rings_here, rings_here[1:]):
        transom = _ring_pair_transom(ring_in, ring_out, level_xz_to_jid, member_pairs, cx, cz)
        if transom is None:
            continue
        p0 = (ox + transom[0][0], oz + transom[0][1])
        p1 = (ox + transom[1][0], oz + transom[1][1])
        dim_between(canvas, p0, p1, -0.2)

    # One overall radius dimension, centre to the outermost ring actually present at
    # this level - the ring-to-ring chain above already accounts for every ring in
    # between, so this is the one legitimate centre-referenced dimension needed.
    if rings_here:
        outer_point = rings_here[-1]['points'][0]
        dim_radius(canvas, (ccx, ccz), (ox + outer_point[0], oz + outer_point[1]))

    outer = radial['rings'][-1]['radius']
    title_block_text(
        canvas,
        ccx,
        ccz - outer - 0.45,
        [
            f"{CONFIG['STRUCTURE_LABEL']} PLAN VIEW - RADIAL",
            "TYPICAL FOR " + (f"LEVEL {level_refs[0][0]}" if len(level_refs) == 1
                               else f"LEVELS {level_refs[0][0]} - {level_refs[-1][0]}"),
            f"{radial['bay_count']} No. BAYS @ {radial['bay_angle_deg']:.2f} DEG c/c  -  DIA {fmt_mm(2 * outer)}",
        ],
    )


# ── plan view at one level (or one consecutive run of identical levels) ──────
FLIP_PLAN_VERTICAL = CONFIG["COMPASS"].get("-Z") == CONFIG["PLAN_TOP"]


def _plan_point(ox, oz, xmin, zmin, zspan, x, z):
    cx = ox + (x - xmin)
    local_z = z - zmin
    cz = oz + ((zspan - local_z) if FLIP_PLAN_VERTICAL else local_z)
    return (cx, cz)


def draw_plan(canvas, joints, members, xs, zs, level_refs, standard_positions, tie_joints,
              level_labels, ox, oz, tol=TOL):
    xmin, xmax = xs[0], xs[-1]
    zmin, zmax = zs[0], zs[-1]
    xspan, zspan = xmax - xmin, zmax - zmin
    y_level = level_refs[0][1]

    def P(x, z):
        return _plan_point(ox, oz, xmin, zmin, zspan, x, z)

    for _, (a, b) in members.items():
        ya, yb = joints[a][1], joints[b][1]
        if abs(ya-y_level) < tol and abs(yb-y_level) < tol:
            canvas.line(P(joints[a][0], joints[a][2]), P(joints[b][0], joints[b][2]),
                        layer="PIPES", color=PIPE_COLOR)

    for (x, z) in standards_at_level(standard_positions, y_level, tol):
        standard_dot(canvas, *P(x, z))

    for jid in tie_joints:
        pt = joints.get(jid)
        if pt is not None and abs(pt[1] - y_level) < tol:
            draw_tie_marker(canvas, P(pt[0], pt[2]))

    x_labels = axis_labels(0, len(xs))
    z_labels = axis_labels(2, len(zs))

    # top/bottom compass words, placed at the physical top/bottom this plan
    # actually renders at (FLIP_PLAN_VERTICAL swaps which world extreme that is)
    top_word = CONFIG["PLAN_TOP"]
    compass = CONFIG["COMPASS"]
    bottom_word = compass["+Z"] if top_word == compass["-Z"] else compass["-Z"]
    left_word, right_word = compass["-X"], compass["+X"]

    top_edge = oz + zspan
    bottom_edge = oz
    canvas.text(top_word, (ox + xspan / 2.0, top_edge + 0.70), TH, layer="DIMENSION", align="center")
    canvas.text(bottom_word, (ox + xspan / 2.0, bottom_edge - 0.70), TH, layer="DIMENSION", align="center")
    canvas.text(left_word, (ox - 1.05, oz + zspan / 2.0), TH, layer="DIMENSION", align="center")
    canvas.text(right_word, (ox + xspan + 1.05, oz + zspan / 2.0), TH, layer="DIMENSION", align="center")

    if CONFIG["SHOW_PLANT_NORTH_ARROW"]:
        north_down = compass["+Z"] != top_word  # north renders toward the bottom when south is on top
        ax = ox - 1.05
        ay0 = oz + zspan * 0.62
        ay1 = ay0 + (-0.45 if north_down else 0.45)
        canvas.line((ax, ay0), (ax, ay1), layer="DIMENSION", color=DIM_COLOR)
        arrow(canvas, (ax, ay1), -math.pi / 2 if north_down else math.pi / 2)
        canvas.text("PLANT NORTH", (ax, ay1 + (-0.14 if north_down else 0.10)), TH_SM,
                    layer="DIMENSION", align="center")

    # top bubbles - letters along X (unaffected by the vertical flip)
    bub_top = top_edge + 0.44
    for i, xi in enumerate(xs):
        bubble(canvas, *(ox + (xi - xmin), bub_top), label=x_labels[i])

    # side bubbles - numbers along Z (placed on the left; flip only changes
    # which physical row each number ends up next to, via P())
    bub_left = ox - 0.44
    for i, zi in enumerate(zs):
        _, cz = P(xmin, zi)
        bubble(canvas, bub_left, cz, z_labels[i])

    # bay chains + overall chains, with the sum self-check (spec section 8)
    dh_y = top_edge + 0.22
    bay_mm = []
    for i in range(len(xs) - 1):
        dim_h(canvas, ox + (xs[i] - xmin), ox + (xs[i+1] - xmin), dh_y, top_edge)
        bay_mm.append(xs[i+1] - xs[i])
    assert_chain_sum(xspan, bay_mm, "plan X bay chain")
    if len(xs) > 2:
        dim_h(canvas, ox, ox + xspan, dh_y + DIM_CHAIN, top_edge)

    dv_x = ox - 0.22
    bay_mm = []
    z_order = [P(xmin, z)[1] for z in zs]  # physical (flip-aware) vertical position per row
    for i in range(len(zs) - 1):
        dim_v(canvas, z_order[i], z_order[i+1], dv_x, ox)
        bay_mm.append(abs(zs[i+1] - zs[i]))
    assert_chain_sum(zspan, bay_mm, "plan Z bay chain")
    if len(zs) > 2:
        dim_v(canvas, z_order[0], z_order[-1], dv_x - DIM_CHAIN, ox)

    centre_x = ox + xspan / 2.0
    title_block_text(canvas, centre_x, bottom_edge - 1.05, plan_title_lines(
        [y for _, y in level_refs], list(range(len(level_refs))), level_labels
    ))


# ── isometric ─────────────────────────────────────────────────────────────────
def iso(pt):
    ang = math.radians(30.0)
    return ((pt[0]-pt[2])*math.cos(ang), pt[1]+(pt[0]+pt[2])*math.sin(ang))


def iso_bounds(joints):
    pts = [iso(pt) for pt in joints.values()]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def draw_iso_dim(canvas, p0, p1, text, offset=(0.0, 0.0)):
    u0,v0 = iso(p0)
    u1,v1 = iso(p1)
    u0 += offset[0]; v0 += offset[1]
    u1 += offset[0]; v1 += offset[1]
    canvas.line((u0,v0),(u1,v1),layer="DIMENSION",color=DIM_COLOR)
    angle = math.atan2(v1-v0, u1-u0)
    arrow(canvas, (u0,v0), angle)
    arrow(canvas, (u1,v1), angle+math.pi)
    nx, ny = -math.sin(angle), math.cos(angle)
    label_pt = ((u0+u1)/2 + nx*DIM_TEXT_OFF, (v0+v1)/2 + ny*DIM_TEXT_OFF)
    canvas.text(text, label_pt, TH_SM, rotation=math.degrees(angle),
                layer="DIMENSION", color=DIM_COLOR, align="center")


def draw_iso_grid_labels(canvas, joints, xs, zs, y_levels, level_labels):
    base_y = min(y_levels)
    xmin_i, ymin_i, xmax_i, ymax_i = iso_bounds(joints)
    x_labels = axis_labels(0, len(xs))
    z_labels = axis_labels(2, len(zs))
    x_label_z = zs[-1]
    for i, x in enumerate(xs):
        u,v = iso((x, base_y, x_label_z))
        bubble(canvas, u, v-0.28, x_labels[i])

    z_label_x = xs[0]
    for i, z in enumerate(zs):
        u,v = iso((z_label_x, base_y, z))
        bubble(canvas, u-0.25, v-0.20, z_labels[i])

    for i in range(len(xs)-1):
        draw_iso_dim(canvas, (xs[i], base_y, x_label_z), (xs[i+1], base_y, x_label_z),
                     fmt_mm(xs[i+1]-xs[i]), offset=(0.0, -0.14))
    for i in range(len(zs)-1):
        draw_iso_dim(canvas, (z_label_x, base_y, zs[i]), (z_label_x, base_y, zs[i+1]),
                     fmt_mm(zs[i+1]-zs[i]), offset=(-0.13, -0.12))

    label_anchor = (xs[-1], base_y, zs[-1])
    for i, y in enumerate(y_levels):
        start = iso((label_anchor[0], y, label_anchor[2]))
        end = (xmax_i + 0.80, start[1] + 0.22)
        canvas.line(start, end, layer="DIMENSION", color=DIM_COLOR)
        label = level_labels.get(round(y, 3), f"L{i}")
        canvas.text(f"{label} ({fmt_elev(y)})", (end[0]+0.12, end[1]+0.02), TH_SM,
                    rotation=18, layer="DIMENSION", color=DIM_COLOR)

    for i in range(len(y_levels)-1):
        p0 = (xs[0], y_levels[i], zs[0])
        p1 = (xs[0], y_levels[i+1], zs[0])
        draw_iso_dim(canvas, p0, p1, fmt_mm(y_levels[i+1]-y_levels[i]), offset=(-0.55, 0.0))


def draw_tie_callout(canvas, joints, tie_joints):
    if not tie_joints:
        return
    tie_points = [iso(joints[jid]) for jid in tie_joints if jid in joints]
    if not tie_points:
        return
    _, ymin_i, xmax_i, ymax_i = iso_bounds(joints)
    for pt in tie_points:
        draw_tie_marker(canvas, pt, size=TIE_MARK_SZ * 0.9)

    leader_x = xmax_i + 0.55
    text_x = leader_x + 0.35
    label_y = min(max(v for _, v in tie_points) + 0.18, ymax_i + 0.35)
    label_y = max(label_y, ymin_i + 0.75)
    for pt in tie_points:
        elbow = (leader_x, pt[1])
        canvas.line(pt, elbow, layer="TIE", color=TIE_COLOR)
        canvas.line(elbow, (leader_x, label_y), layer="TIE", color=TIE_COLOR)
    canvas.line((leader_x, label_y), (text_x - 0.08, label_y), layer="TIE", color=TIE_COLOR)
    lines = [
        "TRIANGLE = TIE POINT",
        "Tie points to existing",
        "structures as indicated.",
    ]
    for i, line in enumerate(lines):
        canvas.text(line, (text_x, label_y-i*0.13), TH_SM, layer="TIE", color=TIE_COLOR)


# ── isometric / radial elevation (used only when detect_radial_rings fires) ──
def _radial_elevation_window(radial, h_axis):
    """Angles (relative to the plan centre) of the one representative bay facing the
    viewer and its mirror directly behind, for the given elevation's viewing axis --
    e.g. FRONT (h_axis=0, looking along Z) wants the bays straddling angle 0 deg/180
    deg, SIDE (h_axis=2, looking along X) wants the ones straddling 90 deg/270 deg.
    Every ring is built from the same angular grid (see detect_radial_rings), so taking
    only members with both ends inside this one-bay-wide window at either reference
    angle keeps every ring's standards (left and right of centre) while dropping every
    other bay around the circle -- the same "one bay is representative of all of them"
    convention already used for the plan view's dimensions and the live-load workings.
    """
    ref0 = 0.0 if h_axis == 0 else math.pi / 2
    return (ref0, ref0 + math.pi), math.radians(radial["bay_angle_deg"]) / 2.0


def _in_radial_elevation_window(p, cx, cz, refs, half_width):
    angle = math.atan2(p[2] - cz, p[0] - cx)
    for ref in refs:
        d = abs(((angle - ref + math.pi) % (2 * math.pi)) - math.pi)
        if d <= half_width + 1e-6:
            return True
    return False


def draw_radial_elevation(canvas, joints, members, h_axis, y_levels, view_name, radial, ox=0.0, oy=0.0, tol=TOL):
    """A flat projection of every member in a radial tower (72 bays wrapped around a
    circle) overlaps into unreadable spaghetti -- every bay lands on top of every
    other one once Z (or X) is dropped. Instead, draw only the one bay facing the
    viewer and its mirror directly behind (see _radial_elevation_window): since every
    ring repeats around the full circle, that single front-to-back slice already shows
    every ring's standards, levels and bracing -- a true, legible section through the
    tower's centreline, with the plan view carrying the radius / bay-count dimensions.
    """
    y_levels = sorted(y_levels)
    ymin, ymax = y_levels[0], y_levels[-1]
    h_vals_all = [p[h_axis] for p in joints.values()]
    hmin, hmax = min(h_vals_all), max(h_vals_all)
    lie_down = (ymax - ymin) > TALL_ELEVATION_HEIGHT

    cx, cz = radial["center"]
    refs, half_width = _radial_elevation_window(radial, h_axis)

    done = set()
    for _, (a, b) in members.items():
        pa, pb = joints[a], joints[b]
        if not (
            _in_radial_elevation_window(pa, cx, cz, refs, half_width)
            and _in_radial_elevation_window(pb, cx, cz, refs, half_width)
        ):
            continue
        if lie_down:
            p0, p1 = (pa[1], pa[h_axis]), (pb[1], pb[h_axis])
        else:
            p0, p1 = (pa[h_axis], pa[1]), (pb[h_axis], pb[1])
        if abs(p0[0] - p1[0]) < tol and abs(p0[1] - p1[1]) < tol:
            continue
        key = line_key(p0, p1, precision=4)
        if key in done:
            continue
        done.add(key)
        canvas.line((ox + p0[0], oy + p0[1]), (ox + p1[0], oy + p1[1]), layer="PIPES", color=PIPE_COLOR)

    if lie_down:
        dh_y = oy + hmin - 0.38
        for i in range(len(y_levels) - 1):
            dim_h(canvas, ox + y_levels[i], ox + y_levels[i + 1], dh_y, oy + hmin)
        dv_x = ox + ymin - 0.70
        dim_v(canvas, oy + hmin, oy + hmax, dv_x, ox + ymin)
        centre_x = ox + (ymin + ymax) / 2.0
        base_y_text = oy + hmin - 0.75
    else:
        dh_y = oy + ymax + 0.18
        dim_h(canvas, ox + hmin, ox + hmax, dh_y, oy + ymax)
        dv_x = ox + hmin - 0.34
        for i in range(len(y_levels) - 1):
            dim_v(canvas, oy + y_levels[i], oy + y_levels[i + 1], dv_x, ox + ymin)
        centre_x = ox + (hmin + hmax) / 2.0
        base_y_text = oy + ymin - 0.56

    title_block_text(
        canvas, centre_x, base_y_text,
        [
            f"{CONFIG['STRUCTURE_LABEL']} {view_name} VIEW - RADIAL",
            "SECTION THROUGH CENTRELINE - ONE REPRESENTATIVE BAY, FRONT AND BACK",
            "(see plan view for radius / bay dimensions)",
        ],
    )


def draw_gridline_elevation(
    canvas, joints, members, fixed_axis, fixed_value, h_axis, h_vals, h_labels,
    level_list, tie_h_coords, title_lines, ox=0.0, oy=0.0, tol=TOL,
):
    hmin, hmax = h_vals[0], h_vals[-1]
    y_levels = [y for _, y in level_list]
    y_labels = [lab for lab, _ in level_list]
    ymin, ymax = y_levels[0], y_levels[-1]

    done = set()
    for _, (a, b) in members.items():
        pa, pb = joints[a], joints[b]
        if abs(pa[fixed_axis] - fixed_value) > tol or abs(pb[fixed_axis] - fixed_value) > tol:
            continue
        p0 = (pa[h_axis], pa[1])
        p1 = (pb[h_axis], pb[1])
        if abs(p0[0] - p1[0]) < tol and abs(p0[1] - p1[1]) < tol:
            continue
        key = line_key(p0, p1, precision=4)
        if key in done:
            continue
        done.add(key)
        canvas.line((ox + p0[0], oy + p0[1]), (ox + p1[0], oy + p1[1]), layer="PIPES", color=PIPE_COLOR)

    for h in tie_h_coords:
        draw_tie_marker(canvas, (ox + h[0], oy + h[1]))

    bub_top = oy + ymax + 0.34
    for i, hv in enumerate(h_vals):
        bubble(canvas, ox + hv, bub_top, h_labels[i])

    dh_y = oy + ymax + 0.18
    bay_mm = []
    for i in range(len(h_vals) - 1):
        dim_h(canvas, ox + h_vals[i], ox + h_vals[i + 1], dh_y, oy + ymax, text_rotation=90)
        bay_mm.append(h_vals[i + 1] - h_vals[i])
    assert_chain_sum(hmax - hmin, bay_mm, "elevation bay chain")
    if len(h_vals) > 2:
        dim_h(canvas, ox + hmin, ox + hmax, dh_y + DIM_CHAIN, oy + ymax, text_rotation=90)

    dv_x = ox + hmin - 0.34
    lvl_mm = []
    for i in range(len(y_levels) - 1):
        dim_v(canvas, oy + y_levels[i], oy + y_levels[i + 1], dv_x, ox + hmin)
        lvl_mm.append(y_levels[i + 1] - y_levels[i])
    assert_chain_sum(ymax - ymin, lvl_mm, "elevation level chain")
    if len(y_levels) > 2:
        dim_v(canvas, oy + ymin, oy + ymax, dv_x - DIM_CHAIN, ox + hmin)

    # right-side short tick + EL label + signed elevation value, per level
    for i, yv in enumerate(y_levels):
        canvas.line((ox + hmax, oy + yv), (ox + hmax + 0.06, oy + yv), layer="DIMENSION", color=DIM_COLOR)
        canvas.text(f"{y_labels[i]}  {fmt_elev(yv)}", (ox + hmax + 0.10, oy + yv - 0.03), TH_SM,
                    layer="DIMENSION", align="left")

    centre_x = ox + (hmin + hmax) / 2
    title_block_text(canvas, centre_x, oy + ymin - 0.56, title_lines)


def draw_gridline_group(
    canvas, joints, members, group, fixed_axis, h_axis, h_vals, h_labels, level_list,
    view_name, range_label, n_fixed_values, tie_joints, ox=0.0, oy=0.0,
):
    fixed_value = group["refs"][0][1]
    refs = [ref[2] for ref in group["refs"]]
    structure = CONFIG["STRUCTURE_LABEL"]
    face = face_label_for_group(group, n_fixed_values, fixed_axis)
    second_line = format_refs(refs, "GRID LINE", "GRID LINES") + f" ({range_label})"
    if len(refs) > 1:
        second_line = f"TYPICAL {second_line}"
    if face:
        second_line += f" - {face}"
    from_word = CONFIG["FRONT_FROM"] if view_name == "FRONT" else CONFIG["SIDE_FROM"]
    title_lines = [
        f"{structure} {view_name} VIEW",
        second_line,
        viewed_from_line(from_word, CONFIG["COMPASS"]),
    ]

    tol = TOL
    tie_h_coords = []
    for jid in tie_joints:
        pt = joints.get(jid)
        if pt is not None and abs(pt[fixed_axis] - fixed_value) < tol:
            tie_h_coords.append((pt[h_axis], pt[1]))

    draw_gridline_elevation(
        canvas, joints, members, fixed_axis, fixed_value, h_axis, h_vals, h_labels,
        level_list, tie_h_coords, title_lines, ox, oy,
    )


# ── view makers ───────────────────────────────────────────────────────────────
def make_plans(joints, members, xs, zs, lift_levels, level_labels, standard_positions,
               tie_joints, outdir):
    groups = grouped_plan_levels(joints, members, standard_positions, xs, zs, lift_levels)
    radial = detect_radial_rings(joints, members)
    pages = []
    for idx_group in groups:
        canvas = Canvas()
        level_refs = [(level_labels.get(round(lift_levels[i], 3), f"L{i}"), lift_levels[i]) for i in idx_group]
        if radial:
            draw_radial_plan(canvas, joints, members, radial, level_refs, tie_joints, 0.0, 0.0)
        else:
            draw_plan(canvas, joints, members, xs, zs, level_refs, standard_positions,
                      tie_joints, level_labels, 0.0, 0.0)
        pages.append(canvas)
    if not pages:
        pages.append(Canvas())
    path = outdir / "scaffold_grid_plans.dxf"
    save_dxf(pages[0], path)
    return {"pages": pages, "title": "Plan View", "suffix": "PLAN-VIEW"}, groups


def _chunk(seq, size):
    return [seq[i:i + size] for i in range(0, len(seq), size)] or [[]]


def make_front(joints, members, xs, zs, standard_positions, level_list, tie_joints, outdir):
    canvas0 = Canvas()
    pages = []
    radial = detect_radial_rings(joints, members)
    if radial:
        draw_radial_elevation(canvas0, joints, members, 0, [y for _, y in level_list], "FRONT", radial)
        pages = [canvas0]
    else:
        x_labels = axis_labels(0, len(xs))
        standards_on_z = {z for _, z in standard_positions}
        groups = grouped_gridline_views(joints, members, 2, zs, 0, axis_labels(2, len(zs)), standards_on_z)
        for chunk in _chunk(groups, CONFIG["ELEV_PER_SHEET"]):
            canvas = Canvas()
            width = xs[-1] - xs[0] + 1.1
            for k, group in enumerate(chunk):
                draw_gridline_group(
                    canvas, joints, members, group, 2, 0, xs, x_labels, level_list,
                    "FRONT", grid_range_label(x_labels), len(zs), tie_joints,
                    ox=k * (width + 1.0), oy=0.0,
                )
            pages.append(canvas)
    path = outdir / "scaffold_grid_front.dxf"
    save_dxf(pages[0] if pages else canvas0, path)
    return {"pages": pages, "title": "Front View", "suffix": "FRONT-VIEW"}


def make_side(joints, members, xs, zs, standard_positions, level_list, tie_joints, outdir):
    canvas0 = Canvas()
    pages = []
    radial = detect_radial_rings(joints, members)
    if radial:
        draw_radial_elevation(canvas0, joints, members, 2, [y for _, y in level_list], "SIDE", radial)
        pages = [canvas0]
    else:
        z_labels = axis_labels(2, len(zs))
        standards_on_x = {x for x, _ in standard_positions}
        groups = grouped_gridline_views(joints, members, 0, xs, 2, axis_labels(0, len(xs)), standards_on_x)
        for chunk in _chunk(groups, CONFIG["ELEV_PER_SHEET"]):
            canvas = Canvas()
            width = zs[-1] - zs[0] + 1.1
            for k, group in enumerate(chunk):
                draw_gridline_group(
                    canvas, joints, members, group, 0, 2, zs, z_labels, level_list,
                    "SIDE", grid_range_label(z_labels), len(xs), tie_joints,
                    ox=k * (width + 1.0), oy=0.0,
                )
            pages.append(canvas)
    path = outdir / "scaffold_grid_side.dxf"
    save_dxf(pages[0] if pages else canvas0, path)
    return {"pages": pages, "title": "Side View", "suffix": "SIDE-VIEW"}


def make_3d(joints, members, xs, zs, lift_levels, level_labels, tie_joints, outdir):
    canvas = Canvas()
    done = set()
    for _, (a,b) in members.items():
        u0,v0 = iso(joints[a]); u1,v1 = iso(joints[b])
        if abs(u0-u1)<1e-5 and abs(v0-v1)<1e-5: continue
        key = tuple(sorted(((round(u0,4),round(v0,4)),(round(u1,4),round(v1,4)))))
        if key in done: continue
        done.add(key); canvas.line((u0,v0),(u1,v1),layer="PIPES",color=PIPE_COLOR)

    draw_tie_callout(canvas, joints, tie_joints)

    path = outdir / "scaffold_grid_3d.dxf"
    save_dxf(canvas, path)
    return {"canvas": canvas, "title": "3D View", "suffix": "3D-VIEW"}


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    data, source = load_input()
    joints, members, supports = parse_staad(data)
    if not joints:
        print("ERROR: no joints parsed. Check your input file.")
        sys.exit(1)

    standard_positions = find_standard_positions(joints, members)
    xs = grid_axis_values(joints, standard_positions, 0)
    zs = grid_axis_values(joints, standard_positions, 2)
    base_y = compute_base_elevation(joints, supports)
    lift_levels = compute_lift_levels(joints, members)
    level_labels = level_label_map(lift_levels)
    level_list = combined_level_list(base_y, lift_levels, level_labels)
    tie_joints = tie_joints_from_supports(joints, supports)

    OUTPUT_DIR.mkdir(exist_ok=True)

    front_view = make_front(joints, members, xs, zs, standard_positions, level_list, tie_joints, OUTPUT_DIR)
    side_view  = make_side (joints, members, xs, zs, standard_positions, level_list, tie_joints, OUTPUT_DIR)
    plan_view, plan_groups = make_plans(
        joints, members, xs, zs, lift_levels, level_labels, standard_positions, tie_joints, OUTPUT_DIR
    )
    view_3d = make_3d(joints, members, xs, zs, lift_levels, level_labels, tie_joints, OUTPUT_DIR)

    views = [front_view, side_view, plan_view, view_3d]
    pdf_paths = export_engineering_sheet_pdfs(views, root_dir=Path.cwd())

    x_labels = axis_labels(0, len(xs))
    z_labels = axis_labels(2, len(zs))

    # ── self-check report (spec section 11) ──────────────────────────────────
    print(f"Input    : {source}")
    print(f"Joints   : {len(joints)}    Members : {len(members)}")
    print(f"X grid   : {len(xs)} lines  ({x_labels[0]} to {x_labels[-1]})  "
          f"spacing(mm): {[fmt_mm(xs[i+1]-xs[i]) for i in range(len(xs)-1)]}")
    print(f"Z grid   : {len(zs)} lines  ({z_labels[0]} to {z_labels[-1]})  "
          f"spacing(mm): {[fmt_mm(zs[i+1]-zs[i]) for i in range(len(zs)-1)]}")
    print(f"Levels   : BASE {fmt_elev(base_y)}, " +
          ", ".join(f"{lab} {fmt_elev(y)}" for lab, y in level_list[1:]))
    print(f"Supports : {len(supports)}    Tie joints: {', '.join(map(str, tie_joints)) if tie_joints else 'none'}")
    print()
    print("Plan groups (levels sharing one sheet):")
    for g in plan_groups:
        labels = [level_labels.get(round(lift_levels[i], 3), "?") for i in g]
        print(f"  {grid_range_label(labels)}  ({len(g)} level(s))")
    print()
    if not detect_radial_rings(joints, members):
        standards_on_z = {z for _, z in standard_positions}
        standards_on_x = {x for x, _ in standard_positions}
        front_groups = grouped_gridline_views(joints, members, 2, zs, 0, z_labels, standards_on_z)
        side_groups = grouped_gridline_views(joints, members, 0, xs, 2, x_labels, standards_on_x)
        print("Front elevation groups (grid lines sharing one view):")
        for g in front_groups:
            print(f"  {', '.join(r[2] for r in g['refs'])}")
        print("Side elevation groups (grid lines sharing one view):")
        for g in side_groups:
            print(f"  {', '.join(r[2] for r in g['refs'])}")
        print()
    print("DXF output:")
    for p in [OUTPUT_DIR / n for n in
              ("scaffold_grid_front.dxf", "scaffold_grid_side.dxf", "scaffold_grid_plans.dxf", "scaffold_grid_3d.dxf")]:
        print(p)
    print()
    print("PDF output:")
    for p in pdf_paths:
        print(p)


if __name__ == "__main__":
    main()
