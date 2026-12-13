

def _resolve_css_vars(html):
    """Inline CSS custom properties - xhtml2pdf does not support var() syntax."""
    subs = {
        'var(--navy)':       '#0A2342',
        'var(--navy-mid)':   '#1B4B82',
        'var(--navy-light)': '#2C5F8A',
        'var(--gold)':       '#C8951A',
        'var(--gold-light)': '#F0C040',
        'var(--bg-row)':     '#EBF2FA',
        'var(--bg-hdr)':     '#D0E4F5',
        'var(--border)':     '#94AFC8',
        'var(--text)':       '#1A1A2E',
        'var(--muted)':      '#4A5568',
        'var(--white)':      '#FFFFFF',
        'var(--pass-bg)':    '#D4EDDA',
        'var(--pass-fg)':    '#155724',
        'var(--fail-bg)':    '#F8D7DA',
        'var(--fail-fg)':    '#721C24',
    }
    for var, val in subs.items():
        html = html.replace(var, val)
    return html


def _try_system_browser(html_path, pdf_path):
    """Use Chrome or Edge already installed on this machine - no extra downloads needed."""
    import subprocess, os
    candidates = [
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        os.path.expandvars(r'%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe'),
        '/usr/bin/google-chrome',
        '/usr/bin/chromium-browser',
        '/usr/bin/chromium',
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ]
    for exe in candidates:
        if exe and os.path.exists(exe):
            try:
                subprocess.run([
                    exe, '--headless', '--disable-gpu', '--no-sandbox',
                    '--disable-software-rasterizer',
                    f'--print-to-pdf={pdf_path}',
                    '--no-pdf-header-footer',
                    f'file:///{html_path.resolve().as_posix()}',
                ], capture_output=True, timeout=30)
                if pdf_path.exists():
                    label = 'Chrome' if 'chrome' in exe.lower() else 'Edge'
                    print(f"  PDF   ->  {pdf_path}  [via system {label}]")
                    return True
            except Exception:
                continue
    return False



"""
General Scaffold Report Generator
Usage:  python generate_report.py
Output: output/<DOC_NO>_Report.html and .pdf when a PDF engine is available
"""
import argparse
import os
import re
import sys
import base64
import math
import subprocess
from pathlib import Path
from datetime import datetime

ROOT     = Path(__file__).parent
INPUTS   = ROOT / 'inputs'
LOGO_DIR = ROOT / 'logo'
IMG_DIR  = ROOT / 'images'
TMPL_DIR = ROOT / 'templates'
OUT_DIR  = ROOT / 'output'
PROJECT_ROOT = ROOT.parent
RENDERER_DIR = PROJECT_ROOT / '3D Renderer'
DRAWING_DIR  = PROJECT_ROOT / '2D_3D_GENERATOR'
SOLE_BOARD_POSTER_PDF = PROJECT_ROOT / 'shared_assets' / 'Sole_Board_Reject_Poster.pdf'

sys.path.insert(0, str(ROOT))
from parsers.staad_parser import StaadParser
from parsers.wind_calc    import WindCalculator
sys.path.insert(0, str(PROJECT_ROOT / 'shared'))
from report_attachments import collect_attachments, place_attachments

# -- Project info --------------------------------------------------------------

DEFAULTS = {
    'DOCUMENT_NO':       'PMS-WA-ARCO-XXX',
    'SCAFFOLD_DRAWING_NO': '',
    'REVISION':          '0',
    'LOCATION':          'TRAIN X',
    'AREA':              'X',
    'SCAFFOLD_TYPE':     'Independent',
    'LOAD_INTENSITY_KN_M2': '',   # optional override — kN/m²; auto-detected from STAAD LL if blank
    'CATEGORY_1_ASSURANCE_NOTE': '',
    'RISK_LEVEL':        'Medium',       # High / Medium / Low
    'PERMIT_NO':         '',
    'ERMT_NO':           '',
    # Optional cover-page callouts — shown once under Brief Description (after the tie
    # display if the project has ties). Leave blank to omit entirely.
    'NOTE':              '',
    'WARNING':           '',
    'DESIGNED_BY_ID':    '',
    'DESIGNED_BY_NAME':  '',
    'VERIFIED_BY_ID':    '',
    'VERIFIED_BY_NAME':  '',
    'CHECKED_BY_ID':     '',
    'CHECKED_BY_NAME':   '',
    'REVIEWED_BY_ID':    '',
    'REVIEWED_BY_NAME':  '',
    'APPROVED_BY_ID':    '',
    'APPROVED_BY_NAME':  '',
    'EQUIPMENT_TAG':     '',
    'EQUIPMENT_NAME':    '',
    'LINE_NUMBER':       '',
    'WORK_ORDER':        '',
    'PURPOSE':           'maintenance activities',
    'STRUCTURE_ABOVE_GROUND_M': '',
    'WIND_CALC_HEIGHT_M': '',
    'DOC_LIFE':          '3 Years',
    'PREPARED_BY_NAME':  '',   # falls back to DESIGNED_BY_NAME if blank
    'AUTO_RENDER_3D_MODEL': 'yes',
    'AUTO_ENGINEERING_DRAWINGS': 'yes',
    'ENGINEERING_DRAWING_FORMAT': 'standard',
}

REPORT_OUTLINE = [
    ("load-summary", "Load Summary"),
    ("general-note", "General Note, Material Properties & Modelling Philosophy"),
    ("load-cases", "Load Cases"),
    ("wind-calc", "Wind Load Calculation"),
    ("load-combs", "Load Combinations"),
    ("uc-summary", "Utilization Ratio Summary"),
    ("connection-check", "Connection Stability Check"),
    ("deflection-check", "Deflection Check Results"),
    ("conclusion", "Conclusion, Recommendations & Installation Notes"),
    ("references-standards", "References & Standards"),
]

def parse_project_info(path):
    info = dict(DEFAULTS)
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if ':' in line and not line.startswith('#'):
                    k, _, v = line.partition(':')
                    info[k.strip()] = v.strip()
    except FileNotFoundError:
        print(f"  [WARN] {path} not found - using defaults")

    if not info['SCAFFOLD_DRAWING_NO']:
        info['SCAFFOLD_DRAWING_NO'] = info['DOCUMENT_NO']
    if not info['PREPARED_BY_NAME']:
        info['PREPARED_BY_NAME'] = info['DESIGNED_BY_NAME']
    return info


def _optional_float(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _format_number(value):
    if value is None:
        return ''
    return f"{float(value):g}"


def _cover_callout_font_pt(*texts):
    """Font size (pt) for the cover-page NOTE/WARNING callouts, scaled down by combined
    text length. Computed server-side (not via browser JS) since the cover page's fixed
    height must never push content onto page 2 regardless of which PDF engine renders it —
    a print-time reflow can wrap text differently than an on-screen measurement would."""
    total_chars = sum(len(t or '') for t in texts)
    if total_chars <= 150:
        return 8.5
    if total_chars <= 300:
        return 7.5
    if total_chars <= 500:
        return 6.8
    if total_chars <= 800:
        return 6.2
    return 6.0


# -- Logo / image loading ------------------------------------------------------

def load_logo(name):
    """Return {'src': '...'} - URL takes priority over PNG."""
    url_file = LOGO_DIR / 'logo_url.txt'
    if url_file.exists():
        for line in url_file.read_text().splitlines():
            if line.strip().upper().startswith(f'{name.upper()}_URL:'):
                url = line.split(':', 1)[1].strip()
                if url:
                    return {'src': url}

    for ext in ('.png', '.jpg', '.jpeg'):
        png = LOGO_DIR / f'{name.lower()}_logo{ext}'
        if png.exists():
            b64  = base64.b64encode(png.read_bytes()).decode()
            mime = 'image/jpeg' if ext != '.png' else 'image/png'
            return {'src': f'data:{mime};base64,{b64}'}
    return None


def load_image(name):
    """Return base64 data URI or None (triggers placeholder in template)."""
    for ext in ('.png', '.jpg', '.jpeg'):
        p = IMG_DIR / f'{name}{ext}'
        if p.exists():
            b64  = base64.b64encode(p.read_bytes()).decode()
            mime = 'image/jpeg' if ext != '.png' else 'image/png'
            return f'data:{mime};base64,{b64}'
    return None


def find_image_file(name):
    for ext in ('.png', '.jpg', '.jpeg'):
        p = IMG_DIR / f'{name}{ext}'
        if p.exists():
            return p
    return None


def parse_args():
    ap = argparse.ArgumentParser(description="Generate a scaffold design report.")
    ap.add_argument(
        "--drawing-format",
        choices=("standard", "grid", "none"),
        help="Engineering drawing format to generate and append. Overrides project_info.txt.",
    )
    ap.add_argument(
        "--skip-3d-render",
        action="store_true",
        help="Use the existing images/3d_model image instead of calling the 3D renderer.",
    )
    ap.add_argument(
        "--skip-engineering-drawings",
        action="store_true",
        help="Do not generate or append the four engineering drawing PDFs.",
    )
    return ap.parse_args()


def _bool_setting(value, default=True):
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() in {"1", "yes", "y", "true", "on"}


def _project_value(project, *keys):
    for key in keys:
        value = project.get(key, "")
        if str(value).strip():
            return str(value).strip()
    return ""


def _is_hanging_scaffold(scaffold_type):
    return "HANGING" in str(scaffold_type or "").upper()


LOAD_CLASS_INTENSITIES = {
    "1": 0.75,
    "2": 1.50,
    "3": 2.00,
    "4": 3.00,
    "5": 4.50,
    "6": 6.00,
}


def _extract_first_float(value):
    m = re.search(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', str(value or ""))
    return float(m.group(0)) if m else None


def _normalise_load_class(value):
    m = re.search(r'\b(?:CLASS\s*)?([1-6])\b', str(value or "").upper())
    return m.group(1) if m else ""


def _project_load_intensity(project):
    # Primary key: LOAD_INTENSITY_KN_M2; also accept legacy aliases for backward compatibility
    raw = _project_value(
        project,
        "LOAD_INTENSITY_KN_M2",
        "SERVICE_LOAD_KN_M2",
        "SAFE_WORKING_LOAD_KN_M2",
        "SAFE_WORKING_LOAD",
        "SWL",
    )
    value = _extract_first_float(raw)
    if value is not None:
        return value, "project_info"

    load_class = _normalise_load_class(_project_value(project, "LOAD_CLASS", "SERVICE_LOAD_CLASS"))
    if load_class and load_class in LOAD_CLASS_INTENSITIES:
        return LOAD_CLASS_INTENSITIES[load_class], f"class {load_class}"

    return None, ""


def _format_load_value(value):
    if value is None:
        return ""
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _indefinite_article(text):
    clean = str(text or "").strip()
    return "an" if clean[:1].lower() in {"a", "e", "i", "o", "u"} else "a"


def _minimum_plan_bay_spacing(structural):
    nodes = (structural.get("geometry", {}) or {}).get("nodes", {})
    spacings = []
    for idx in (0, 2):
        vals = sorted(set(round(coord[idx], 3) for coord in nodes.values()))
        spacings.extend(
            round(vals[i + 1] - vals[i], 3)
            for i in range(len(vals) - 1)
            if vals[i + 1] - vals[i] > 0.05
        )
    return min(spacings) if spacings else 0.0


def _default_platform_tributary_width(structural):
    bay_spacing = _minimum_plan_bay_spacing(structural)
    if bay_spacing:
        return round(bay_spacing / 2.0, 3), f"{bay_spacing:.3f} / 2 = {bay_spacing / 2.0:.3f}"
    return 1.0, "1.000"


def _fmt_width(value):
    return f"{float(value):.3f}"


def _load_class_for_intensity(intensity):
    """Return BS EN 12811-1 class string for the given intensity, or '' if unmatched."""
    for cls, cls_int in LOAD_CLASS_INTENSITIES.items():
        if abs(float(intensity or 0.0) - cls_int) < 0.026:
            return cls
    return ""


def _live_member_geometry(member_id, structural):
    members = structural.get("members", {})
    nodes = (structural.get("geometry", {}) or {}).get("nodes", {})
    member = members.get(member_id)
    if not member:
        return None

    p1 = nodes.get(member.get("j1"))
    p2 = nodes.get(member.get("j2"))
    if not p1 or not p2:
        return None

    dx = abs(p2[0] - p1[0])
    dz = abs(p2[2] - p1[2])
    if dx >= dz:
        axis = "X"
        perp_idx = 2
    else:
        axis = "Z"
        perp_idx = 0

    return {
        "axis": axis,
        "y_mid": round((p1[1] + p2[1]) / 2.0, 3),
        # Rounded to 1cm (not 1mm) so members meant to sit at the same design position
        # collapse into the same bucket even when STAAD node coordinates carry sub-mm
        # noise (e.g. 4.00001 instead of 4.0) — avoids splitting one Edge/Interior role
        # into several near-identical tributary-width rows purely from float noise.
        "perp_coord": round((p1[perp_idx] + p2[perp_idx]) / 2.0, 2),
    }


def _assign_tributary_widths(member_entries):
    groups = {}
    for entry in member_entries:
        geom = entry.get("geometry")
        if not geom:
            continue
        key = (entry["load_case"], geom["axis"], geom["y_mid"])
        groups.setdefault(key, set()).add(geom["perp_coord"])

    for entry in member_entries:
        geom = entry.get("geometry")
        if not geom:
            continue

        coords = sorted(groups.get((entry["load_case"], geom["axis"], geom["y_mid"]), []))
        if len(coords) < 2 or geom["perp_coord"] not in coords:
            continue

        idx = coords.index(geom["perp_coord"])
        if idx == 0:
            # Round the bay itself first so two edges that display as the same bay width
            # (e.g. both "1.667") always halve to the same tributary width — otherwise
            # sub-millimetre noise in the underlying node coordinates (STAAD geometry is
            # rarely exact) can round the half up at one edge and down at the other.
            bay = round(coords[1] - coords[0], 3)
            tw = round(bay / 2.0, 3)
            entry["member_role"] = "Edge"
            entry["tributary_width_m"] = tw
            entry["tributary_width_display"] = f"{_fmt_width(bay)} / 2 = {_fmt_width(tw)}"
        elif idx == len(coords) - 1:
            bay = round(coords[-1] - coords[-2], 3)
            tw = round(bay / 2.0, 3)
            entry["member_role"] = "Edge"
            entry["tributary_width_m"] = tw
            entry["tributary_width_display"] = f"{_fmt_width(bay)} / 2 = {_fmt_width(tw)}"
        else:
            left_half = round((coords[idx] - coords[idx - 1]) / 2.0, 3)
            right_half = round((coords[idx + 1] - coords[idx]) / 2.0, 3)
            tw = round(left_half + right_half, 3)
            entry["member_role"] = "Interior"
            entry["tributary_width_m"] = tw
            entry["tributary_width_display"] = (
                f"({_fmt_width(left_half)} + {_fmt_width(right_half)}) = {_fmt_width(tw)}"
            )


def _platform_live_workings(project, structural):
    loads = structural.get("loads", {})
    udls = loads.get("platform_live_udls_kn_m") or []
    if not udls and loads.get("platform_live_udl_kn_m"):
        udls = [loads["platform_live_udl_kn_m"]]

    project_intensity, intensity_source = _project_load_intensity(project)
    configured_tw = _optional_float(_project_value(project, "TRIBUTARY_WIDTH_M", "LIVE_LOAD_TRIBUTARY_WIDTH_M"))
    inferred_tw, inferred_tw_display = _default_platform_tributary_width(structural)

    member_entries = []
    for load in loads.get("platform_live_member_loads", []):
        member_ids = load.get("members") or []
        if not member_ids:
            member_entries.append({
                "load_case": load.get("load_case"),
                "title": load.get("title") or "LL",
                "member_id": None,
                "line_load_kn_m": abs(float(load.get("value", 0.0))),
                "geometry": None,
            })
            continue

        for member_id in member_ids:
            member_entries.append({
                "load_case": load.get("load_case"),
                "title": load.get("title") or "LL",
                "member_id": int(member_id),
                "line_load_kn_m": abs(float(load.get("value", 0.0))),
                "geometry": _live_member_geometry(int(member_id), structural),
            })

    _assign_tributary_widths(member_entries)

    grouped = {}
    for entry in member_entries:
        line_load = entry["line_load_kn_m"]
        tributary_width = entry.get("tributary_width_m")
        tw_display = entry.get("tributary_width_display")
        geom = entry.get("geometry") or {}
        y_mid = round(geom.get("y_mid", 0.0), 3) if geom else 0.0
        axis = geom.get("axis") if geom else None

        if not tributary_width:
            if project_intensity:
                tributary_width = configured_tw if configured_tw and configured_tw > 0 else round(line_load / project_intensity, 3)
                tw_display = _fmt_width(tributary_width)
            elif configured_tw and configured_tw > 0:
                tributary_width = configured_tw
                tw_display = _fmt_width(tributary_width)
            else:
                tributary_width = inferred_tw
                tw_display = inferred_tw_display

        intensity = project_intensity or (line_load / tributary_width if tributary_width else line_load)
        matched_class = _load_class_for_intensity(intensity)
        if matched_class:
            # Snap to the exact BS EN 12811-1 class intensity instead of displaying a noisy
            # back-calculated value (e.g. 1.499/1.501 instead of 1.5) for what is a single
            # design intensity, and let members sharing a role collapse into one table row
            # instead of one row per member.
            intensity = LOAD_CLASS_INTENSITIES[matched_class]
            if tributary_width:
                line_load = round(intensity * tributary_width, 3)
        role = entry.get("member_role") or "Loaded"
        # Group purely by platform level / supporting-member axis / load case / role -
        # members STAAD applies ONE uniform UDL to (e.g. "3493 TO 3523 UNI GY -1.829")
        # must collapse into a single row, even when their individually-computed
        # tributary widths differ by a millimetre or two (real, tiny bay-spacing noise
        # in the STAAD geometry, not a different design condition). Keying on the exact
        # width/intensity/load split one applied UDL into several near-duplicate rows.
        # The governing (largest) tributary width found in the group is kept as the
        # single, conservative representative value shown on that row.
        #
        # `axis` (X or Z — the direction the supporting member runs) is part of the key
        # because two platforms at the SAME Y elevation but with differently-oriented
        # decking (e.g. a main platform and an adjacent landing) must never merge their
        # Edge/Interior rows together: without it, the smaller of the two platforms'
        # values is silently dropped by the "keep the larger tributary width" rule below.
        key = (y_mid, axis, entry.get("load_case"), entry.get("title") or "LL", role)
        candidate = {
            "y_mid": y_mid,
            "axis": axis,
            "load_case": entry.get("load_case"),
            "title": entry.get("title") or "LL",
            "member_role": role,
            "load_intensity_kn_m2": round(float(intensity), 3),
            "tributary_width_m": round(float(tributary_width), 3) if tributary_width else 0.0,
            "tributary_width_display": tw_display,
            "line_load_kn_m": round(float(line_load), 3),
            "load_class": matched_class,
            "intensity_source": intensity_source or "STAAD LL / tributary width",
        }
        existing = grouped.get(key)
        if existing is None or candidate["tributary_width_m"] > existing["tributary_width_m"]:
            grouped[key] = candidate

    all_rows = []
    live_case_count = len(loads.get("platform_live_cases") or [])
    for row in grouped.values():
        member_display = row["member_role"]
        if live_case_count > 1 and row.get("load_case"):
            member_display = f"LC {row['load_case']}: {member_display}"
        row["member_display"] = member_display
        row["working"] = (
            f"{_format_load_value(row['load_intensity_kn_m2'])} × "
            f"{_fmt_width(row['tributary_width_m'])} = {_format_load_value(row['line_load_kn_m'])}"
        )
        all_rows.append(row)

    all_rows.sort(key=lambda item: (
        item.get("y_mid") or 0,
        item.get("load_case") or 0,
        item.get("line_load_kn_m") or 0,
        item.get("tributary_width_m") or 0,
        item.get("member_display") or "",
    ))

    if not all_rows:
        for udl in udls:
            line_load = abs(float(udl))
            if project_intensity:
                tributary_width = configured_tw if configured_tw and configured_tw > 0 else round(line_load / project_intensity, 3)
                intensity = project_intensity
                tw_display = _fmt_width(tributary_width)
            else:
                if configured_tw and configured_tw > 0:
                    tributary_width = configured_tw
                    tw_display = _fmt_width(tributary_width)
                else:
                    tributary_width = inferred_tw
                    tw_display = inferred_tw_display
                intensity = line_load / tributary_width if tributary_width else line_load

            all_rows.append({
                "y_mid": 0.0,
                "member_display": "STAAD LL members",
                "member_role": "Loaded",
                "load_intensity_kn_m2": round(intensity, 3),
                "tributary_width_m": round(tributary_width, 3),
                "tributary_width_display": tw_display,
                "line_load_kn_m": round(line_load, 3),
                "load_class": _load_class_for_intensity(intensity),
                "intensity_source": intensity_source or "STAAD LL / tributary width",
                "working": (
                    f"{_format_load_value(intensity)} × "
                    f"{_fmt_width(tributary_width)} = {_format_load_value(line_load)}"
                ),
            })

    if not all_rows and project_intensity:
        tributary_width = configured_tw if configured_tw and configured_tw > 0 else inferred_tw
        line_load = project_intensity * tributary_width
        all_rows.append({
            "y_mid": 0.0,
            "member_display": "Platform support members",
            "member_role": "Loaded",
            "load_intensity_kn_m2": round(project_intensity, 3),
            "tributary_width_m": tributary_width,
            "tributary_width_display": _fmt_width(tributary_width),
            "line_load_kn_m": round(line_load, 3),
            "load_class": _normalise_load_class(project.get("LOAD_CLASS", "")),
            "intensity_source": intensity_source,
            "working": (
                f"{_format_load_value(project_intensity)} × "
                f"{_format_load_value(tributary_width)} = {_format_load_value(line_load)}"
            ),
        })

    # Group rows into platforms by Y elevation AND supporting-member axis. Two platforms
    # can sit at the identical Y elevation (e.g. a main platform and an adjacent landing)
    # while their decking runs in different directions (X vs Z) -- that axis change is
    # the signal that these are separate platforms, not one, so each gets its own table.
    platform_levels: dict = {}
    for row in all_rows:
        y = row.pop("y_mid", 0.0)
        axis = row.pop("axis", None)
        y_key = round(float(y or 0.0), 2)
        platform_levels.setdefault((y_key, axis), []).append(row)

    platforms = []
    for y_key, axis in sorted(platform_levels.keys(), key=lambda k: (k[0], k[1] or "")):
        p_rows = platform_levels[(y_key, axis)]
        p_intensity = max(r["load_intensity_kn_m2"] for r in p_rows)
        cls = _load_class_for_intensity(p_intensity)
        platforms.append({
            "elevation_m": y_key,
            "load_intensity_kn_m2": round(p_intensity, 3),
            "load_class": cls,
            "platform_label": "",
            "rows": p_rows,
        })

    if len(platforms) > 1:
        for i, p in enumerate(platforms, 1):
            p["platform_label"] = f"Platform {i}"
            if abs(p['elevation_m']) > 0.001:
                p["platform_label"] += f"  —  Elev. {_format_number(p['elevation_m'])} m"

    # Collapse platforms with identical loading patterns into a single displayed table.
    # Signature = load intensity + sorted set of (role, trib_width, line_load) rows.
    seen_sigs: dict = {}
    for p in platforms:
        sig = (
            round(p["load_intensity_kn_m2"], 3),
            tuple(sorted(
                (r["member_role"], round(r["tributary_width_m"], 3), round(r["line_load_kn_m"], 3))
                for r in p["rows"]
            )),
        )
        p["also_applies_at"] = []
        if sig not in seen_sigs:
            seen_sigs[sig] = p
            p["skip"] = False
        else:
            representative = seen_sigs[sig]
            if p["platform_label"]:
                label = p["platform_label"]
            elif abs(p['elevation_m']) > 0.001:
                label = f"Elev. {_format_number(p['elevation_m'])} m"
            else:
                label = "the same platform"
            representative["also_applies_at"].append(label)
            p["skip"] = True

    swl = max((p["load_intensity_kn_m2"] for p in platforms), default=project_intensity or 0.0)
    return platforms, round(swl, 3)


def _load_bearing_distribution_workings(project, structural):
    """Load Distribution table for a Load Bearing scaffold -- mirrors
    _platform_live_workings above, but sourced from the applied Dead Load
    (equipment) member loads instead of Platform Live Load, and driven by the
    design intensity stated directly in LOAD_BEARING_INTENSITY_KN_M2. There is
    no BS EN 12811-1 load class to snap to here (a load-bearing deck carries no
    foot-traffic load class), so the stated intensity is used as-is."""
    loads = structural.get("loads", {})
    project_intensity = _optional_float(project.get('LOAD_BEARING_INTENSITY_KN_M2')) or 0.0

    member_entries = []
    for load in loads.get("applied_dead_member_loads", []):
        for member_id in load.get("members") or []:
            member_entries.append({
                "load_case": load.get("load_case"),
                "member_id": int(member_id),
                "line_load_kn_m": abs(float(load.get("value", 0.0))),
                "geometry": _live_member_geometry(int(member_id), structural),
            })

    _assign_tributary_widths(member_entries)

    grouped = {}
    for entry in member_entries:
        line_load = entry["line_load_kn_m"]
        tributary_width = entry.get("tributary_width_m")
        tw_display = entry.get("tributary_width_display")
        geom = entry.get("geometry") or {}
        y_mid = round(geom.get("y_mid", 0.0), 3) if geom else 0.0
        axis = geom.get("axis") if geom else None

        if not tributary_width:
            tributary_width = round(line_load / project_intensity, 3) if project_intensity else 0.0
            tw_display = _fmt_width(tributary_width)

        intensity = project_intensity or (line_load / tributary_width if tributary_width else line_load)
        role = entry.get("member_role") or "Loaded"
        # Same grouping convention as _platform_live_workings: axis distinguishes two
        # decks at the same elevation running in different directions.
        key = (y_mid, axis, entry.get("load_case"), role)
        candidate = {
            "y_mid": y_mid,
            "axis": axis,
            "load_case": entry.get("load_case"),
            "member_role": role,
            "load_intensity_kn_m2": round(float(intensity), 3),
            "tributary_width_m": round(float(tributary_width), 3) if tributary_width else 0.0,
            "tributary_width_display": tw_display,
            "line_load_kn_m": round(float(line_load), 3),
        }
        existing = grouped.get(key)
        if existing is None or candidate["tributary_width_m"] > existing["tributary_width_m"]:
            grouped[key] = candidate

    all_rows = []
    for row in grouped.values():
        row["member_display"] = row["member_role"]
        row["working"] = (
            f"{_format_load_value(row['load_intensity_kn_m2'])} × "
            f"{_fmt_width(row['tributary_width_m'])} = {_format_load_value(row['line_load_kn_m'])}"
        )
        all_rows.append(row)

    all_rows.sort(key=lambda item: (
        item.get("y_mid") or 0,
        item.get("line_load_kn_m") or 0,
        item.get("tributary_width_m") or 0,
        item.get("member_display") or "",
    ))

    platform_levels: dict = {}
    for row in all_rows:
        y = row.pop("y_mid", 0.0)
        axis = row.pop("axis", None)
        y_key = round(float(y or 0.0), 2)
        platform_levels.setdefault((y_key, axis), []).append(row)

    platforms = []
    for y_key, axis in sorted(platform_levels.keys(), key=lambda k: (k[0], k[1] or "")):
        p_rows = platform_levels[(y_key, axis)]
        p_intensity = max((r["load_intensity_kn_m2"] for r in p_rows), default=project_intensity)
        platforms.append({
            "elevation_m": y_key,
            "load_intensity_kn_m2": round(p_intensity, 3),
            "platform_label": "",
            "rows": p_rows,
        })

    if len(platforms) > 1:
        for i, p in enumerate(platforms, 1):
            p["platform_label"] = f"Platform {i}"
            if abs(p['elevation_m']) > 0.001:
                p["platform_label"] += f"  —  Elev. {_format_number(p['elevation_m'])} m"

    seen_sigs: dict = {}
    for p in platforms:
        sig = (
            round(p["load_intensity_kn_m2"], 3),
            tuple(sorted(
                (r["member_role"], round(r["tributary_width_m"], 3), round(r["line_load_kn_m"], 3))
                for r in p["rows"]
            )),
        )
        p["also_applies_at"] = []
        if sig not in seen_sigs:
            seen_sigs[sig] = p
            p["skip"] = False
        else:
            representative = seen_sigs[sig]
            if p["platform_label"]:
                label = p["platform_label"]
            elif abs(p['elevation_m']) > 0.001:
                label = f"Elev. {_format_number(p['elevation_m'])} m"
            else:
                label = "the same platform"
            representative["also_applies_at"].append(label)
            p["skip"] = True

    return platforms


def _format_member_list_display(members):
    """'Member 42' / 'Members 539–542' (contiguous run) / 'Members 456, 464, 472' --
    mirrors how the member IDs were actually listed in the STAAD CON load line, without
    depending on that raw text (which may itself already use 'TO')."""
    ids = sorted(set(int(m) for m in members or []))
    if not ids:
        return ""
    if len(ids) == 1:
        return f"Member {ids[0]}"
    if ids == list(range(ids[0], ids[-1] + 1)):
        return f"Members {ids[0]}–{ids[-1]}"
    return "Members " + ", ".join(str(i) for i in ids)


def _load_bearing_concentrated_workings(structural):
    """Load Distribution table for a Load Bearing scaffold whose applied Dead Load is
    modelled as concentrated (CON) point loads on specific members rather than a UDL
    over a deck -- e.g. equipment resting on a few skid feet. There is no load intensity
    or tributary width here: each row is simply the point load STAAD already applies,
    grouped exactly as it was entered (same members, value and distance stay together)."""
    con_loads = structural.get("loads", {}).get("applied_dead_con_loads", [])
    rows = []
    for load in con_loads:
        distance = load.get("distance")
        rows.append({
            "member_display": _format_member_list_display(load.get("members")),
            "distance_m": round(float(distance), 3) if distance is not None else None,
            "point_load_kn": round(abs(float(load.get("value", 0.0))), 3),
            "load_case": load.get("load_case"),
            "title": load.get("title") or "DL",
        })
    total_kn = round(sum(
        abs(float(load.get("value", 0.0))) * len(load.get("members") or [1])
        for load in con_loads
    ), 3)
    rows.sort(key=lambda r: (-r["point_load_kn"], r["member_display"]))
    return rows, total_kn


# -- Trapezoidal / triangular live load (radial / tapered platform bays) --------

def _trap_ring_tributary_widths(node_ids, nodes):
    """{node_id: {'tw', 'half_prev', 'half_next'}} for one ring of platform-bay nodes
    (same radius, same elevation) - half the chord distance to each angularly-adjacent
    node in the ring, on both sides. Same left-half + right-half convention as the
    straight-bay tributary width elsewhere in this file (_assign_tributary_widths),
    just applied around a ring instead of along a line; for a uniformly-spaced ring
    both halves are equal, so this reduces to the ring's own node-to-node spacing."""
    distinct = sorted(set(node_ids))
    pts = {n: nodes.get(n) for n in distinct}
    if len(distinct) < 3 or any(p is None for p in pts.values()):
        return {n: {'tw': 0.0, 'half_prev': 0.0, 'half_next': 0.0} for n in node_ids}

    cx = sum(p[0] for p in pts.values()) / len(pts)
    cz = sum(p[2] for p in pts.values()) / len(pts)
    ordered = sorted(distinct, key=lambda n: math.atan2(pts[n][2] - cz, pts[n][0] - cx))
    count = len(ordered)

    def chord(a, b):
        return math.hypot(pts[a][0] - pts[b][0], pts[a][2] - pts[b][2])

    widths = {}
    for i, n in enumerate(ordered):
        prev_n, next_n = ordered[i - 1], ordered[(i + 1) % count]
        half_prev = round(chord(n, prev_n) / 2.0, 4)
        half_next = round(chord(n, next_n) / 2.0, 4)
        widths[n] = {'tw': round(half_prev + half_next, 4), 'half_prev': half_prev, 'half_next': half_next}
    return widths


def _trap_bay_svg(bay):
    """Loading-diagram sketch for one trapezoidal/triangular platform bay: the member
    baseline with its applied load profile drawn above it (tapering between the two
    end values), each end labelled with its tributary width and line load."""
    e1, e2 = bay['end1'], bay['end2']
    navy, gold, muted = '#0A2342', '#C8951A', '#4A5568'
    left_x, right_x, base_y = 90, 530, 118
    max_load = max(e1['line_load_kn_m'], e2['line_load_kn_m']) or 1.0
    h1 = 8 + (e1['line_load_kn_m'] / max_load) * 62
    h2 = 8 + (e2['line_load_kn_m'] / max_load) * 62

    def end_label(end):
        if end.get('is_apex'):
            return 'Apex'
        return 'Ledger' if bay['kind'] == 'triangle' else ('Inner' if end is e1 else 'Outer')

    return f"""
<svg viewBox="0 0 620 220" width="100%" height="190" role="img"
     aria-label="{bay['kind'].title()} bay loading diagram" style="border:1px solid #9bb8d6; background:#fff; margin:4px 0 6px;">
  <polygon points="{left_x},{base_y} {right_x},{base_y} {right_x},{base_y - h2} {left_x},{base_y - h1}"
           fill="#BFD8EE" stroke="{navy}" stroke-width="1.5"/>
  <line x1="{left_x - 25}" y1="{base_y}" x2="{right_x + 25}" y2="{base_y}" stroke="{navy}" stroke-width="4" stroke-linecap="round"/>
  <circle cx="{left_x}" cy="{base_y}" r="5" fill="{navy}"/>
  <circle cx="{right_x}" cy="{base_y}" r="5" fill="{navy}"/>
  <text x="{left_x}" y="{base_y - h1 - 8}" text-anchor="middle" font-size="12.5" font-weight="700" fill="{navy}">{e1['line_load_kn_m']:.3f} kN/m</text>
  <text x="{right_x}" y="{base_y - h2 - 8}" text-anchor="middle" font-size="12.5" font-weight="700" fill="{navy}">{e2['line_load_kn_m']:.3f} kN/m</text>
  <text x="{left_x}" y="{base_y + 20}" text-anchor="middle" font-size="11" fill="{muted}">{end_label(e1)} end</text>
  <text x="{right_x}" y="{base_y + 20}" text-anchor="middle" font-size="11" fill="{muted}">{end_label(e2)} end</text>
  <line x1="{left_x}" y1="{base_y + 30}" x2="{left_x}" y2="{base_y + 48}" stroke="{gold}" stroke-width="1.5"/>
  <line x1="{right_x}" y1="{base_y + 30}" x2="{right_x}" y2="{base_y + 48}" stroke="{gold}" stroke-width="1.5"/>
  <line x1="{left_x}" y1="{base_y + 44}" x2="{right_x}" y2="{base_y + 44}" stroke="{gold}" stroke-width="1" stroke-dasharray="4,3"/>
  <text x="{(left_x + right_x) / 2}" y="{base_y + 62}" text-anchor="middle" font-size="10.5" fill="{muted}">member (transom), length {bay['member_length_m']:.3f} m</text>
  <text x="{left_x}" y="{base_y + 80}" text-anchor="middle" font-size="11" font-weight="700" fill="{navy}">t = {e1['tributary_width_m']:.3f} m</text>
  <text x="{right_x}" y="{base_y + 80}" text-anchor="middle" font-size="11" font-weight="700" fill="{navy}">t = {e2['tributary_width_m']:.3f} m</text>
</svg>
"""


def _radial_outer_diameter(structural):
    """Overall circumscribing diameter (m) of the plan layout, for a radial/circular
    scaffold (e.g. built around a tank) - the length x width bounding-box envelope
    used for an ordinary rectangular scaffold doesn't mean anything for one of these,
    so the brief description reports a diameter instead. Returns None if there's no
    usable geometry."""
    nodes = (structural.get('geometry') or {}).get('nodes', {})
    if len(nodes) < 3:
        return None
    xs = [p[0] for p in nodes.values()]
    zs = [p[2] for p in nodes.values()]
    cx = sum(xs) / len(xs)
    cz = sum(zs) / len(zs)
    outer_r = max(math.hypot(p[0] - cx, p[2] - cz) for p in nodes.values())
    return round(2 * outer_r, 3)


def _platform_live_trap_workings(project, structural):
    """
    Trapezoidal / triangular live load on radial or tapered platform bays (STAAD TRAP
    member loads: a value that varies linearly from v1 at the member's start joint to
    v2 at its end joint) - used where the platform bay width itself varies along the
    member, e.g. the radial transoms of a circular scaffold tower, instead of the
    constant-UDL case _platform_live_workings already handles.

    For each distinct TRAP group, tributary width at a genuine platform-edge ("ring")
    node is the usual half-the-chord-to-each-neighbour value (_trap_ring_tributary_widths).
    An end with v = 0 is the apex of a triangular bay (a single point shared by every
    member in the group - no width there by definition); per the governing engineering
    convention for that corner condition, each transom there only picks up platform
    load from one side, so the OTHER end's width is halved relative to the normal
    (both-sides) ring value a true trapezoid bay would use.

    "Analyse one bay": every member in one TRAP line is geometrically identical by
    symmetry, so only one representative member's working is shown, noting the rest
    of the members it applies to; bays with an identical signature at other elevations
    (or other LL-n load cases) are collapsed the same way platform_live_workings
    collapses repeated platforms, via "also applies at".
    """
    members = structural.get('members', {})
    nodes = (structural.get('geometry') or {}).get('nodes', {})
    load_cases = structural.get('load_cases', [])
    project_intensity, intensity_source = _project_load_intensity(project)

    buckets = []
    for case in load_cases:
        for trap in case.get('member_trap_loads') or []:
            if (trap.get('direction') or '').upper() != 'Y':
                continue
            member_ids = [m for m in trap['members'] if m in members]
            if not member_ids:
                continue

            subgroups: dict = {}
            for mid in member_ids:
                m = members[mid]
                p1, p2 = nodes.get(m['j1']), nodes.get(m['j2'])
                if not p1 or not p2:
                    continue
                subgroups.setdefault(round(p1[1], 2), []).append(mid)

            for elevation, group_members in subgroups.items():
                v1, v2 = trap['v1'], trap['v2']
                v1_apex = abs(v1) < 1e-6
                v2_apex = abs(v2) < 1e-6
                kind = 'triangle' if (v1_apex or v2_apex) else 'trapezoid'

                j1_nodes = [members[mid]['j1'] for mid in group_members]
                j2_nodes = [members[mid]['j2'] for mid in group_members]
                zero_detail = {'tw': 0.0, 'half_prev': 0.0, 'half_next': 0.0, 'full_tw': 0.0}

                def end_detail(node_ids, is_apex, rep_node):
                    if is_apex:
                        return dict(zero_detail)
                    # Same ring-share convention as a trapezoid end, apex or not: every
                    # member here (radial transom or otherwise) converges all of its
                    # neighbours' half-chords in to the apex point, which already
                    # contributes zero width on its own (zero_detail above) - there is
                    # no separate "half the spacing" discount to apply on top of that,
                    # confirmed against real STAAD TRAP values (halving it here used to
                    # make the back-calculated design intensity come out roughly double
                    # the uniform value used everywhere else in the same model).
                    ring = _trap_ring_tributary_widths(node_ids, nodes)
                    d = dict(ring.get(rep_node, {'tw': 0.0, 'half_prev': 0.0, 'half_next': 0.0}))
                    d['full_tw'] = d['tw']
                    return d

                rep = group_members[0]
                rep_m = members[rep]
                end1_detail = end_detail(j1_nodes, v1_apex, rep_m['j1'])
                end2_detail = end_detail(j2_nodes, v2_apex, rep_m['j2'])
                end1_tw, end2_tw = end1_detail['tw'], end2_detail['tw']
                end1_load = abs(v1)
                end2_load = abs(v2)

                q = project_intensity
                q_src = intensity_source or 'project_info'
                if not q:
                    governing_tw = end1_tw if end1_tw else end2_tw
                    governing_load = end1_load if end1_tw else end2_load
                    q = round(governing_load / governing_tw, 3) if governing_tw else 0.0
                    q_src = 'STAAD TRAP load / tributary width'
                q_class = _load_class_for_intensity(q)
                if q_class:
                    q = LOAD_CLASS_INTENSITIES[q_class]

                bay = {
                    'kind': kind,
                    'elevation_m': elevation,
                    'elevation_label': f"Elev. {_format_number(elevation)} m",
                    'members': sorted(group_members),
                    'representative_member': rep,
                    'member_length_m': round(rep_m.get('length_mm', 0.0) / 1000.0, 3),
                    'q_kn_m2': q,
                    'q_class': q_class,
                    'q_source': q_src,
                    'end1': {
                        'node': rep_m['j1'], 'tributary_width_m': end1_tw,
                        'half_prev': end1_detail['half_prev'], 'half_next': end1_detail['half_next'],
                        'full_tributary_width_m': end1_detail['full_tw'],
                        'line_load_kn_m': round(end1_load, 3), 'is_apex': v1_apex,
                    },
                    'end2': {
                        'node': rep_m['j2'], 'tributary_width_m': end2_tw,
                        'half_prev': end2_detail['half_prev'], 'half_next': end2_detail['half_next'],
                        'full_tributary_width_m': end2_detail['full_tw'],
                        'line_load_kn_m': round(end2_load, 3), 'is_apex': v2_apex,
                    },
                }
                buckets.append(bay)

    # Collapse identical bays (same kind + end values) into one worked example, the
    # same "also applies at" convention _platform_live_workings uses for platforms.
    seen: dict = {}
    bays = []
    for bay in sorted(buckets, key=lambda b: (b['elevation_m'], b['representative_member'])):
        sig = (
            bay['kind'],
            round(bay['end1']['tributary_width_m'], 3), round(bay['end1']['line_load_kn_m'], 3),
            round(bay['end2']['tributary_width_m'], 3), round(bay['end2']['line_load_kn_m'], 3),
        )
        if sig not in seen:
            bay['also_applies_at'] = []
            bay['svg'] = _trap_bay_svg(bay)
            seen[sig] = bay
            bays.append(bay)
        else:
            seen[sig]['also_applies_at'].append(bay['elevation_label'])

    swl = max((b['q_kn_m2'] for b in bays), default=0.0)
    return bays, round(swl, 3)


def _radial_inner_support_tower(structural):
    """For a radial/circular scaffold whose top working platform is boarded all the way
    in to the centre (a triangular, apex-converging platform bay - see
    _platform_live_trap_workings - rather than an ordinary annular one with an open
    middle), STAAD needs extra standards marching inward under that full-width deck,
    forming a smaller support tower nested inside the main one. Detected from the
    presence of a triangular bay in trap_live_bays; its envelope is the full reach of
    every bay sharing that bay's elevation (apex to the furthest node any of them
    reaches) - i.e. exactly the area that inner tower exists to hold up. Returns None
    when there's no such bay (an ordinary open-centre platform needs no inner tower).
    """
    bays = structural.get('trap_live_bays') or []
    apex_bay = next((b for b in bays if b.get('kind') == 'triangle'), None)
    if not apex_bay:
        return None

    nodes = (structural.get('geometry') or {}).get('nodes', {})
    if len(nodes) < 3:
        return None
    cx = sum(p[0] for p in nodes.values()) / len(nodes)
    cz = sum(p[2] for p in nodes.values()) / len(nodes)

    elevation = apex_bay['elevation_m']
    max_r = 0.0
    for bay in bays:
        if bay.get('elevation_m') != elevation:
            continue
        for end in (bay['end1'], bay['end2']):
            p = nodes.get(end['node'])
            if p:
                max_r = max(max_r, math.hypot(p[0] - cx, p[2] - cz))
    if max_r <= 0.0:
        return None

    y_min = (structural.get('geometry') or {}).get('y_min', 0.0)
    return {
        'diameter_m': round(2 * max_r, 3),
        'height_m': round(elevation - y_min, 3),
    }


def _brief_description_intro(project):
    """The opening sentence naming the scaffold type and what it's required for -
    this is the one part BRIEF_DESCRIPTION (project_info.txt) overrides; everything
    else (_brief_description_tail) describes the generated structure itself and
    stays auto-generated regardless, since a manual override can't know the
    envelope dimensions/components/inner-tower details until the model is parsed."""
    purpose = str(project.get("PURPOSE") or "the intended work activity").strip()
    scaffold_type = str(project.get("SCAFFOLD_TYPE") or "").strip()
    location_text = str(project.get("LOCATION") or "").strip()

    equipment_bits = []
    if str(project.get("EQUIPMENT_NAME") or "").strip():
        equipment_bits.append(str(project["EQUIPMENT_NAME"]).strip())
    equipment_tag = str(project.get("EQUIPMENT_TAG") or "").strip()
    line_number = str(project.get("LINE_NUMBER") or "").strip()
    if equipment_tag:
        equipment_bits.append(f"equipment tag {equipment_tag}")
    elif line_number:
        equipment_bits.append(f"line number {line_number}")
    equipment_text = ""
    if equipment_bits:
        equipment_text = " of the " + ", ".join(equipment_bits)

    work_order = str(project.get("WORK_ORDER") or "").strip()
    work_order_text = f" under work order {work_order}" if work_order else ""
    location_sentence = f" at {location_text}" if location_text else ""

    if scaffold_type:
        article = _indefinite_article(scaffold_type)
        opening = f"This document describes the structural design of {article} {scaffold_type} scaffold required for "
    else:
        opening = "This document describes the structural design of a scaffold required for "

    return f"{opening}{purpose}{equipment_text}{work_order_text}{location_sentence}."


def _brief_description_tail(structural, structure_above_ground):
    height_sentence = f" The structure is {structure_above_ground}m above ground level." if structure_above_ground else ""

    has_platforms = any(
        c.get('category') == 'platform_live'
        for c in structural.get('load_cases', [])
    )
    has_ties = bool(structural.get('supports', {}).get('tie_nodes'))

    components = ["standards", "ledgers", "transoms", "bracing"]
    if has_platforms:
        components.append("platforms")
    if has_ties:
        components.append("support/tie arrangements")

    if len(components) > 1:
        component_text = ", ".join(components[:-1]) + ", and " + components[-1]
    else:
        component_text = components[0]

    inner_tower = _radial_inner_support_tower(structural)
    inner_tower_sentence = ""
    if inner_tower:
        inner_tower_sentence = (
            f" An inner support tower, approximately {_format_number(inner_tower['diameter_m'])}m diameter x "
            f"{_format_number(inner_tower['height_m'])}m high, is provided at the centre of the scaffold to "
            f"support the fully-boarded platform at the top."
        )

    return (
        f"The scaffold envelope is {structural['dimension_display']} {structural.get('dimension_label', '(length x width x height)')} and "
        f"is configured with {component_text} as indicated on the approved drawing.{height_sentence}{inner_tower_sentence}"
    )


def _brief_description(project, structural, structure_above_ground):
    manual_intro = str(project.get('BRIEF_DESCRIPTION') or '').strip()
    intro = manual_intro or _brief_description_intro(project)
    if intro and not intro.endswith((".", "!", "?")):
        intro += "."
    tail = _brief_description_tail(structural, structure_above_ground)
    return f"{intro} {tail}"


def _connection_class(max_axial):
    axial = abs(float(max_axial or 0.0))
    if axial <= 10.0:
        return {"class": "Class A", "capacity": 10.0, "status": "PASS", "message": "Class A right-angle couplers are adequate."}
    if axial <= 15.0:
        return {"class": "Class B", "capacity": 15.0, "status": "PASS", "message": "Class B right-angle couplers are required."}
    return {"class": "Review required", "capacity": 15.0, "status": "FAIL", "message": "Applied axial load exceeds the Class B slipping resistance in Table C.1."}


def _normalise_drawing_format(value):
    raw = (value or "standard").strip().lower().replace("_", "-")
    aliases = {
        "generate-scaffold-dxf": "standard",
        "generate-scaffold-grid-dxf": "grid",
        "normal": "standard",
        "plain": "standard",
        "off": "none",
        "no": "none",
    }
    return aliases.get(raw, raw if raw in {"standard", "grid", "none"} else "standard")


def _venv_python(project_dir):
    win_py = project_dir / ".venv" / "Scripts" / "python.exe"
    nix_py = project_dir / ".venv" / "bin" / "python"
    if win_py.exists():
        return win_py
    if nix_py.exists():
        return nix_py
    return Path(sys.executable)


def _console_safe(text):
    encoding = sys.stdout.encoding or "utf-8"
    return str(text).encode(encoding, errors="replace").decode(encoding, errors="replace")


def _print_tail(label, text, max_lines=8):
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return
    print(f"  {_console_safe(label)}:")
    for line in lines[-max_lines:]:
        print(f"    {_console_safe(line)}")


def _run_command(label, command, cwd, timeout=300):
    try:
        result = subprocess.run(
            [str(part) for part in command],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except Exception as exc:
        print(f"  [WARN] {label} failed to start: {exc}")
        return False

    if result.returncode != 0:
        print(f"  [WARN] {label} failed with exit code {result.returncode}")
        _print_tail("stdout", result.stdout)
        _print_tail("stderr", result.stderr)
        return False

    _print_tail(label, result.stdout, max_lines=4)
    return True


def _detect_platform_quads(structural, is_load_bearing=False):
    """Detect boarded platform rectangles from LL GY transoms (or, for a Load Bearing
    scaffold, the applied Dead Load GY transoms -- a load-bearing deck has no LL case
    at all, so the area actually carrying the equipment's dead load is the boarded area).

    Each loaded transom defines the full strip it supports.  Z-spanning transoms
    at different X positions that share the same Z-range form one front/back
    strip.  X-spanning transoms at different Z positions sharing the same X-range
    form a side strip.  The bounding rectangle of each group becomes a quad.
    """
    import math
    load_cases = structural.get('load_cases', [])
    members    = structural.get('members', {})
    nodes      = structural.get('geometry', {}).get('nodes', {})

    ll_member_ids = set()
    for case in load_cases:
        is_source_case = (
            case.get('category') == 'dead' and not case.get('is_selfweight')
            if is_load_bearing else case.get('category') == 'platform_live'
        )
        if is_source_case:
            for udl in case.get('member_udls', []):
                if udl.get('direction', '').upper() == 'Y':
                    for mid in udl.get('members', []):
                        ll_member_ids.add(int(mid))

    if not ll_member_ids:
        return []

    # Classify each horizontal LL member by Y-level and span direction
    y_z_strips = {}   # ylevel -> {(z_min, z_max): [x_pos, ...]}  Z-spanning transoms
    y_x_strips = {}   # ylevel -> {(x_min, x_max): [z_pos, ...]}  X-spanning transoms

    for mid in ll_member_ids:
        mem = members.get(mid)
        if not mem:
            continue
        j1, j2 = mem.get('j1'), mem.get('j2')
        c1, c2 = nodes.get(j1), nodes.get(j2)
        if not c1 or not c2:
            continue
        y1, y2 = round(c1[1], 1), round(c2[1], 1)
        if abs(y1 - y2) > 0.1:
            continue
        ylevel = round((y1 + y2) / 2, 1)
        x1, z1, x2, z2 = c1[0], c1[2], c2[0], c2[2]
        dx, dz = abs(x2 - x1), abs(z2 - z1)

        if dz > dx:  # Z-spanning transom
            key = (round(min(z1, z2), 2), round(max(z1, z2), 2))
            y_z_strips.setdefault(ylevel, {}).setdefault(key, []).append(round((x1 + x2) / 2, 2))
        elif dx > dz:  # X-spanning transom
            key = (round(min(x1, x2), 2), round(max(x1, x2), 2))
            y_x_strips.setdefault(ylevel, {}).setdefault(key, []).append(round((z1 + z2) / 2, 2))

    def _merge_contiguous(strip_dict, tol=0.05):
        """Merge touching key-ranges (lo, hi) into single combined runs, unioning their
        position lists. A Load Bearing deck is one continuous equipment-support plate, not
        a set of individually-boarded bays, so its many closely-spaced secondary-beam strips
        should render as one smooth quad instead of a stack of separately-tiled strips."""
        merged = []
        cur_lo = cur_hi = None
        cur_pos = []
        for (lo, hi), positions in sorted(strip_dict.items()):
            if cur_lo is None:
                cur_lo, cur_hi, cur_pos = lo, hi, list(positions)
            elif lo <= cur_hi + tol:
                cur_hi = max(cur_hi, hi)
                cur_pos.extend(positions)
            else:
                merged.append(((cur_lo, cur_hi), cur_pos))
                cur_lo, cur_hi, cur_pos = lo, hi, list(positions)
        if cur_lo is not None:
            merged.append(((cur_lo, cur_hi), cur_pos))
        return merged

    quads = []
    for ylevel in set(y_z_strips) | set(y_x_strips):
        # Node lookup: rounded (x, z) → node id
        node_xz = {}
        for nid, coord in nodes.items():
            if abs(coord[1] - ylevel) < 0.15:
                node_xz[(round(coord[0], 1), round(coord[2], 1))] = nid

        # Z-spanning groups → front/back strips
        z_groups = (y_z_strips.get(ylevel) or {})
        z_items = _merge_contiguous(z_groups) if is_load_bearing else list(z_groups.items())
        for (z_min, z_max), x_positions in z_items:
            x0, x1_ = round(min(x_positions), 1), round(max(x_positions), 1)
            z0, z1_ = round(z_min, 1), round(z_max, 1)
            ns = [node_xz.get((x0, z0)), node_xz.get((x1_, z0)),
                  node_xz.get((x1_, z1_)), node_xz.get((x0, z1_))]
            if all(n is not None for n in ns) and len(set(ns)) == 4:
                quads.append(ns)

        # X-spanning groups → side strips
        x_groups = (y_x_strips.get(ylevel) or {})
        x_items = _merge_contiguous(x_groups) if is_load_bearing else list(x_groups.items())
        for (x_min, x_max), z_positions in x_items:
            z0, z1_ = round(min(z_positions), 1), round(max(z_positions), 1)
            x0, x1_ = round(x_min, 1), round(x_max, 1)
            ns = [node_xz.get((x0, z0)), node_xz.get((x1_, z0)),
                  node_xz.get((x1_, z1_)), node_xz.get((x0, z1_))]
            if all(n is not None for n in ns) and len(set(ns)) == 4:
                quads.append(ns)

    # Sort each quad's nodes CCW by angle from centroid
    ordered = []
    for quad in quads:
        xz = [nodes[n] for n in quad]
        cx = sum(c[0] for c in xz) / 4
        cz = sum(c[2] for c in xz) / 4
        angles = [math.atan2(c[2] - cz, c[0] - cx) for c in xz]
        ordered.append([n for _, n in sorted(zip(angles, quad))])

    return ordered


def _detect_radial_platform_quads(structural, is_load_bearing=False):
    """Boarded-platform polygons for radial/circular platforms (STAAD TRAP member
    loads on radial transoms - see _platform_live_trap_workings) - the quad (or,
    at the apex, triangle) bounded by two angularly-adjacent radial transoms within
    one ring. Complements _detect_platform_quads, which only understands straight
    rectangular bays built from UNI-loaded transoms.

    The renderer's platforms.txt format already accepts any simple polygon with 3+
    corner nodes (PlatformConfig / build_platform_surface), so a triangular apex bay
    needs no special handling there - just the right node list, in perimeter order.

    For a Load Bearing scaffold (no LL case at all), the applied Dead Load TRAP loads
    are used instead, same as _detect_platform_quads.
    """
    members = structural.get('members', {})
    nodes = structural.get('geometry', {}).get('nodes', {})

    polygons = []
    for case in structural.get('load_cases', []):
        is_source_case = (
            case.get('category') == 'dead' and not case.get('is_selfweight')
            if is_load_bearing else case.get('category') == 'platform_live'
        )
        if not is_source_case:
            continue
        for trap in case.get('member_trap_loads') or []:
            if (trap.get('direction') or '').upper() != 'Y':
                continue
            member_ids = [m for m in trap['members'] if m in members]
            if len(member_ids) < 3:
                continue

            subgroups: dict = {}
            for mid in member_ids:
                m = members[mid]
                p1, p2 = nodes.get(m['j1']), nodes.get(m['j2'])
                if not p1 or not p2:
                    continue
                subgroups.setdefault(round(p1[1], 2), []).append(mid)

            v1_apex = abs(trap['v1']) < 1e-6
            v2_apex = abs(trap['v2']) < 1e-6
            ring_attr = 'j2' if v1_apex else 'j1'

            for _, group_members in subgroups.items():
                if len(group_members) < 3:
                    continue
                pts = {mid: nodes.get(members[mid][ring_attr]) for mid in group_members}
                if any(p is None for p in pts.values()):
                    continue
                cx = sum(p[0] for p in pts.values()) / len(pts)
                cz = sum(p[2] for p in pts.values()) / len(pts)
                ordered = sorted(group_members, key=lambda mid: math.atan2(pts[mid][2] - cz, pts[mid][0] - cx))
                count = len(ordered)

                for i in range(count):
                    a, b = members[ordered[i]], members[ordered[(i + 1) % count]]
                    if v1_apex:
                        polygons.append([a['j1'], a['j2'], b['j2']])
                    elif v2_apex:
                        polygons.append([a['j2'], a['j1'], b['j1']])
                    else:
                        polygons.append([a['j1'], a['j2'], b['j2'], b['j1']])

    return polygons


def _write_platforms_txt(structural, is_load_bearing=False):
    quads = _detect_platform_quads(structural, is_load_bearing)
    radial = _detect_radial_platform_quads(structural, is_load_bearing)
    platforms_path = RENDERER_DIR / "platforms.txt"
    all_polygons = quads + radial
    # The same bay can be re-asserted by more than one load case (e.g. a fully-loaded
    # case plus a partial-loading pattern case that both carry a live load on the same
    # outer-ring members) -- _detect_radial_platform_quads/_detect_platform_quads walk
    # every matching case, so without this the same bay polygon is emitted once per
    # case and gets drawn as several exactly-overlapping panels (visible as flicker/
    # z-fighting in the 3D render). Keep one copy per distinct set of corner nodes.
    seen = set()
    deduped = []
    for poly in all_polygons:
        sig = tuple(sorted(poly))
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(poly)
    all_polygons = deduped
    if not all_polygons:
        source = "DL" if is_load_bearing else "LL"
        print(f"  Platforms : no {source} quads detected; keeping existing platforms.txt")
        return
    try:
        lines = ["#BOARDED_PLATFORMS:"] + [','.join(str(n) for n in q) for q in all_polygons]
        platforms_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        if radial:
            print(f"  Platforms : auto-detected {len(quads)} quad(s), {len(radial)} radial bay(s) -> platforms.txt")
        else:
            print(f"  Platforms : auto-detected {len(quads)} quad(s) -> platforms.txt")
    except Exception as exc:
        print(f"  [WARN] Could not write platforms.txt: {exc}")


def _clear_platforms_txt():
    """Empty out platforms.txt so the 3D render draws no boarded decking. Needed (not
    just 'skip writing') because RENDERER_DIR is shared across projects/generators -- a
    stale platforms.txt left behind by an earlier boarded run would otherwise still get
    picked up by auto_render_3d_model()."""
    platforms_path = RENDERER_DIR / "platforms.txt"
    try:
        platforms_path.write_text('', encoding='utf-8')
        print("  Platforms : boarding disabled (SHOW_BOARDED_PLATFORM: no) -> platforms.txt cleared")
    except Exception as exc:
        print(f"  [WARN] Could not clear platforms.txt: {exc}")


def auto_render_3d_model(std_path, show_sole_board=False, show_base_plate=True):
    renderer = RENDERER_DIR / "scaffold_renderer.py"
    if not renderer.exists():
        print(f"  [WARN] 3D renderer not found: {renderer}")
        return None

    output_path = IMG_DIR / "3d_model.png"
    command = [
        _venv_python(RENDERER_DIR),
        renderer,
        std_path.resolve(),
        "--output",
        output_path.resolve(),
        "--no-jpg",
    ]
    if show_sole_board:
        command.append("--sole-board")
    if not show_base_plate:
        command.append("--no-base-plate")

    platforms = RENDERER_DIR / "platforms.txt"
    try:
        has_platforms = platforms.exists() and platforms.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        has_platforms = False
    if has_platforms:
        command.extend(["--platforms", platforms.resolve()])

    print("  3D Render : generating images/3d_model.png from STAAD command")
    if _run_command("3D renderer", command, RENDERER_DIR, timeout=420) and output_path.exists():
        return output_path
    return None


def _read_key_value_file(path):
    values = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw = line.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            values[key.strip().lower()] = value.strip()
    except FileNotFoundError:
        pass
    return values


def _safe_filename(text):
    safe = re.sub(r'[<>:"/\\|?*]+', "-", str(text or "").strip())
    safe = re.sub(r"\s+", " ", safe).strip(" .")
    return safe or "scaffold"


def _latest_pdf_for_suffix(outdir, suffix):
    matches = [p for p in outdir.glob(f"*-{suffix}.pdf") if p.is_file()]
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def collect_engineering_drawings():
    values = _read_key_value_file(DRAWING_DIR / "title_block_values.txt")
    drawing_no = values.get("drawing_number", "scaffold")
    out_folder = Path(values.get("pdf_output_dir", "pdf_output"))
    outdir = out_folder if out_folder.is_absolute() else DRAWING_DIR / out_folder
    drawing_base = _safe_filename(drawing_no)

    items = [
        {"anchor": "drawing-front-view", "title": "Engineering Drawing - Front View", "suffix": "FRONT-VIEW"},
        {"anchor": "drawing-side-view",  "title": "Engineering Drawing - Side View",  "suffix": "SIDE-VIEW"},
        {"anchor": "drawing-plan-view",  "title": "Engineering Drawing - Plan View",  "suffix": "PLAN-VIEW"},
        {"anchor": "drawing-3d-view",    "title": "Engineering Drawing - 3D View",    "suffix": "3D-VIEW"},
    ]

    found = []
    for item in items:
        expected = outdir / f"{drawing_base}-{item['suffix']}.pdf"
        path = expected if expected.exists() else _latest_pdf_for_suffix(outdir, item["suffix"])
        if path and path.exists():
            entry = dict(item)
            entry["path"] = path
            entry["pdf_name"] = path.name
            found.append(entry)
        else:
            print(f"  [WARN] Missing engineering drawing PDF: {expected}")
    return found


def _update_title_block_values(project):
    tbv_path = DRAWING_DIR / "title_block_values.txt"
    try:
        lines = tbv_path.read_text(encoding='utf-8').splitlines() if tbv_path.exists() else []
        overrides = {
            'drawing_number': (project.get('DOCUMENT_NO') or '').strip(),
            'drawing_title':  (project.get('DOCUMENT_NO') or '').strip(),
            'reviewed_by':    (project.get('REVIEWED_BY_NAME') or '').strip(),
            'approved_by':    (project.get('APPROVED_BY_NAME') or '').strip(),
        }
        updated_keys = set()
        new_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('#') or '=' not in stripped:
                new_lines.append(line)
                continue
            key = stripped.partition('=')[0].strip()
            if key in overrides:
                new_lines.append(f"{key} = {overrides[key]}")
                updated_keys.add(key)
            else:
                new_lines.append(line)
        for key, val in overrides.items():
            if key not in updated_keys:
                new_lines.append(f"{key} = {val}")
        tbv_path.write_text('\n'.join(new_lines) + '\n', encoding='utf-8')
    except Exception as exc:
        print(f"  [WARN] Could not update title_block_values.txt: {exc}")


def generate_engineering_drawings(std_path, drawing_format):
    scripts = {
        "standard": "generate_scaffold_dxf.py",
        "grid": "generate_scaffold_grid_dxf.py",
    }
    script_name = scripts.get(drawing_format)
    if not script_name:
        return []

    script = DRAWING_DIR / script_name
    if not script.exists():
        print(f"  [WARN] Drawing generator not found: {script}")
        return []

    print(f"  Drawings  : generating {drawing_format} PDFs from STAAD command")
    command = [_venv_python(DRAWING_DIR), script, std_path.resolve()]
    _run_command("drawing generator", command, DRAWING_DIR, timeout=240)
    drawings = collect_engineering_drawings()
    print(f"  Drawings  : {len(drawings)}/4 PDFs ready")
    return drawings


def _load_pdf_tools():
    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import ArrayObject, NameObject, FloatObject, NullObject
    except ImportError:
        from PyPDF2 import PdfReader, PdfWriter
        from PyPDF2.generic import ArrayObject, NameObject, FloatObject, NullObject
    return PdfReader, PdfWriter, ArrayObject, NameObject, FloatObject, NullObject


def _pdf_anchor_name(target):
    if target is None:
        return None
    return str(target).lstrip("/")


def _pdf_dest_value(value, FloatObject, NullObject):
    return NullObject() if value is None else FloatObject(float(value))


def _pdf_destination(writer, page_num, ArrayObject, NameObject, FloatObject, NullObject, source=None):
    page_ref = writer._pages.get_object()["/Kids"][page_num]
    dest_type = str(getattr(source, "typ", "/Fit") or "/Fit")
    if dest_type == "/XYZ":
        return ArrayObject([
            page_ref,
            NameObject("/XYZ"),
            _pdf_dest_value(getattr(source, "left", None), FloatObject, NullObject),
            _pdf_dest_value(getattr(source, "top", None), FloatObject, NullObject),
            _pdf_dest_value(getattr(source, "zoom", None), FloatObject, NullObject),
        ])
    return ArrayObject([page_ref, NameObject(dest_type)])


def _direct_pdf_link_targets(writer, destinations, ArrayObject, NameObject):
    fixed = 0

    for page in writer.pages:
        for annot_ref in page.get("/Annots", []):
            annot = annot_ref.get_object()
            action = annot.get("/A")

            if action and str(action.get("/S", "/GoTo")) == "/GoTo":
                key = _pdf_anchor_name(action.get("/D"))
                if key in destinations:
                    action[NameObject("/D")] = ArrayObject(list(destinations[key]))
                    fixed += 1
                continue

            key = _pdf_anchor_name(annot.get("/Dest"))
            if key in destinations:
                annot[NameObject("/Dest")] = ArrayObject(list(destinations[key]))
                fixed += 1

    return fixed


def repair_pdf_links(report_pdf):
    try:
        PdfReader, PdfWriter, ArrayObject, NameObject, FloatObject, NullObject = _load_pdf_tools()
    except ImportError:
        return False

    tmp_pdf = report_pdf.with_name(f"{report_pdf.stem}_tmp_links.pdf")
    try:
        reader = PdfReader(str(report_pdf), strict=False)
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)

        page_targets = {}
        destinations = {}
        for name, dest in getattr(reader, "named_destinations", {}).items():
            page_num = reader.get_destination_page_number(dest)
            if page_num is None:
                continue
            writer.add_named_destination(str(name), page_num)
            key = str(name).lstrip("/")
            page_targets[key] = page_num
            destinations[key] = _pdf_destination(
                writer, page_num, ArrayObject, NameObject, FloatObject, NullObject, dest
            )

        for anchor, title in REPORT_OUTLINE:
            page_num = page_targets.get(anchor)
            if page_num is not None:
                writer.add_outline_item(title, page_num)

        fixed = _direct_pdf_link_targets(writer, destinations, ArrayObject, NameObject)
        with open(tmp_pdf, "wb") as fout:
            writer.write(fout)
        tmp_pdf.replace(report_pdf)
        print(f"  PDF   ->  repaired {fixed} internal links")
        return True
    except Exception as exc:
        print(f"  [WARN] Could not repair PDF links: {exc}")
        try:
            tmp_pdf.unlink(missing_ok=True)
        except Exception:
            pass
        return False


def _load_pdf_page_font(size, bold=False):
    from PIL import ImageFont

    names = ["arialbd.ttf", "Arial Bold.ttf"] if bold else ["arial.ttf", "Arial.ttf"]
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def create_landscape_image_pdf(image_path, output_pdf, title):
    try:
        from PIL import Image, ImageDraw, ImageOps
    except ImportError:
        print("  [WARN] Install Pillow to append the large 3D model page: pip install Pillow")
        return False

    page_w, page_h = 1754, 1240  # A4 landscape at 150 dpi
    margin = 70
    header_h = 110
    navy = (9, 43, 74)
    gold = (205, 157, 37)
    border = (126, 160, 196)

    canvas = Image.new("RGB", (page_w, page_h), "white")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, page_w, header_h], fill=navy)
    draw.rectangle([0, header_h - 10, page_w, header_h], fill=gold)

    title_font = _load_pdf_page_font(38, bold=True)
    title_box = draw.textbbox((0, 0), title, font=title_font)
    title_w = title_box[2] - title_box[0]
    title_h = title_box[3] - title_box[1]
    draw.text(((page_w - title_w) / 2, (header_h - title_h) / 2 - 4), title, fill="white", font=title_font)

    with Image.open(image_path) as src:
        src = ImageOps.exif_transpose(src)
        if src.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", src.size, "white")
            bg.paste(src, mask=src.split()[-1])
            src = bg
        else:
            src = src.convert("RGB")

        area_w = page_w - (2 * margin)
        area_h = page_h - header_h - (2 * margin)
        resample = getattr(Image, "Resampling", Image).LANCZOS
        fitted = ImageOps.contain(src, (area_w, area_h), resample)
        x = margin + (area_w - fitted.width) // 2
        y = header_h + margin + (area_h - fitted.height) // 2
        draw.rectangle([margin, header_h + margin, page_w - margin, page_h - margin], outline=border, width=3)
        canvas.paste(fitted, (x, y))

    canvas.save(output_pdf, "PDF", resolution=150.0)
    return True


def append_engineering_drawings(report_pdf, drawings, model_image_path=None, poster_pdf_path=None):
    valid = [d for d in drawings if Path(d.get("path", "")).exists()]
    if not valid and not model_image_path and not poster_pdf_path:
        return False

    try:
        PdfReader, PdfWriter, ArrayObject, NameObject, FloatObject, NullObject = _load_pdf_tools()
    except ImportError:
        print("  [WARN] Install pypdf to append drawing PDFs automatically: pip install pypdf")
        return False

    tmp_pdf = report_pdf.with_name(f"{report_pdf.stem}_tmp_with_drawings.pdf")
    model_page_pdf = report_pdf.with_name(f"{report_pdf.stem}_tmp_3d_model_page.pdf")
    model_appended = False
    try:
        writer = PdfWriter()
        base_reader = PdfReader(str(report_pdf), strict=False)
        for page in base_reader.pages:
            writer.add_page(page)

        page_targets = {}
        destinations = {}
        for name, dest in getattr(base_reader, "named_destinations", {}).items():
            if str(name).lstrip("/").startswith("drawing-"):
                continue
            page_num = base_reader.get_destination_page_number(dest)
            if page_num is None:
                continue
            writer.add_named_destination(str(name), page_num)
            key = str(name).lstrip("/")
            page_targets[key] = page_num
            destinations[key] = _pdf_destination(
                writer, page_num, ArrayObject, NameObject, FloatObject, NullObject, dest
            )

        for anchor, title in REPORT_OUTLINE:
            page_num = page_targets.get(anchor)
            if page_num is not None:
                writer.add_outline_item(title, page_num)

        for drawing in valid:
            start_page = len(writer.pages)
            reader = PdfReader(str(drawing["path"]), strict=False)
            for page in reader.pages:
                writer.add_page(page)
            writer.add_named_destination(f"/{drawing['anchor']}", start_page)
            writer.add_outline_item(drawing["title"], start_page)
            page_targets[drawing["anchor"]] = start_page
            destinations[drawing["anchor"]] = _pdf_destination(
                writer, start_page, ArrayObject, NameObject, FloatObject, NullObject
            )

        if model_image_path and Path(model_image_path).exists():
            if create_landscape_image_pdf(model_image_path, model_page_pdf, "3D Isometric View"):
                start_page = len(writer.pages)
                model_reader = PdfReader(str(model_page_pdf), strict=False)
                for page in model_reader.pages:
                    writer.add_page(page)
                writer.add_named_destination("/large-3d-model", start_page)
                writer.add_outline_item("3D Isometric View - Large", start_page)
                model_appended = True

        poster_appended = False
        if poster_pdf_path and Path(poster_pdf_path).exists():
            start_page = len(writer.pages)
            poster_reader = PdfReader(str(poster_pdf_path), strict=False)
            for page in poster_reader.pages:
                writer.add_page(page)
            writer.add_named_destination("/sole-board-poster", start_page)
            writer.add_outline_item("Sole Board Safety Poster", start_page)
            poster_appended = True

        fixed = _direct_pdf_link_targets(writer, destinations, ArrayObject, NameObject)

        with open(tmp_pdf, "wb") as fout:
            writer.write(fout)
        tmp_pdf.replace(report_pdf)
        try:
            model_page_pdf.unlink(missing_ok=True)
        except Exception:
            pass
        model_msg = "; appended large 3D model page" if model_appended else ""
        poster_msg = "; appended sole board safety poster" if poster_appended else ""
        print(f"  PDF   ->  appended {len(valid)} engineering drawing PDFs{model_msg}{poster_msg}; repaired {fixed} internal links")
        return True
    except Exception as exc:
        print(f"  [WARN] Could not append engineering drawings: {exc}")
        try:
            tmp_pdf.unlink(missing_ok=True)
            model_page_pdf.unlink(missing_ok=True)
        except Exception:
            pass
        return False


# -- Installation note generator -----------------------------------------------


def make_install_notes(structural, project=None):
    project = project or {}
    g  = structural['geometry']
    s  = structural['supports']
    W, D, H = g['width'], g['depth'], g['height']
    kicker  = g['kicker_lift']
    mids    = g['mid_lifts']
    tie_h   = s.get('tie_heights', [H])
    tie_n   = s.get('tie_nodes', [])
    scaffold_type = str(project.get('SCAFFOLD_TYPE', 'scaffold')).strip()
    scaffold_key = scaffold_type.upper()
    purpose = str(project.get('PURPOSE', 'the approved task')).strip() or 'the approved task'
    hanging = _is_hanging_scaffold(scaffold_type)
    cantilever = 'CANTILEVER' in scaffold_key
    birdcage = 'BIRDCAGE' in scaffold_key
    tower = 'TOWER' in scaffold_key
    composite = 'COMPOSITE' in scaffold_key
    scaffold_config_text = f"the {scaffold_type} scaffold" if scaffold_type else "the scaffold"

    notes = [
        "The scaffold working drawings and purpose of the scaffold must be reviewed and "
        "discussed by all personnel involved prior to execution.",
        f"Confirm that {scaffold_config_text} configuration matches the approved drawing "
        f"and is suitable for {purpose}.",
        "The work vicinity must be barricaded and appropriate signage placed at all access points.",
        "All scaffolders must wear complete PPE in accordance with NLNG work-at-height regulations.",
        "A valid work permit must be obtained, discussed, and signed before erection commences.",
        "Scaffold erection must be carried out in strict accordance with NASC guidance and site "
        "safety procedures.",
    ]

    if hanging:
        notes += [
            "Verify all suspension points, support steelwork, clamps, anchors, and hangers against "
            "the approved drawing before any scaffold load is applied.",
            f"Assemble the hanging scaffold support frame and platform zone to the approximate "
            f"overall envelope of {W:.1f}m x {D:.1f}m x {H:.1f}m shown on the drawing.",
            "Install hangers, ledgers, transoms, platform boards, guardrails, toe boards, and "
            "bracing progressively from the secured suspension/support points.",
            "Do not load the platform until all suspension connections and secondary restraints "
            "have been inspected and signed off.",
        ]
    elif cantilever:
        notes += [
            "Install and secure cantilever support members, needles, anchors, ties, and back-span "
            "restraints exactly as shown on the approved drawing before building the working platform.",
            f"Build the scaffold frame to the approved envelope of {W:.1f}m x {D:.1f}m x {H:.1f}m, "
            "checking level, plumb, and cantilever projection at each lift.",
            "Install bracing, ledgers, transoms, platform boards, guardrails, and toe boards "
            "progressively, maintaining all specified ties and restraints.",
        ]
    else:
        if composite:
            notes.append(
                "Set out each scaffold zone shown on the composite drawing and confirm interface "
                "points between the combined scaffold types before erection proceeds."
            )
        elif birdcage:
            notes.append(
                "Set out the birdcage grid, base plates, standards, and bay spacing in both plan "
                "directions in accordance with the approved working drawing."
            )
        elif tower:
            notes.append(
                "Set out and level the tower scaffold base plates/outriggers as required by the "
                "approved working drawing before erecting the first lift."
            )
        else:
            notes.append(
                "Set out and level the scaffold base plates and sole boards in accordance with "
                "the approved working drawing."
            )

        notes += [
            f"Confirm the scaffold footprint/envelope is approximately {W:.1f}m x {D:.1f}m x {H:.1f}m "
            "or as otherwise dimensioned on the approved drawing.",
            f"Erect scaffold tube standards (48.3 x 3.6 mm), ledgers, and transoms progressively "
            f"from the base, checking plumb and level in both axes before proceeding to the next lift.",
            f"Install the lower horizontal ledgers and transoms at the kicker lift height "
            f"({kicker:.3f}m) to form the first stable frame.",
        ]

    if mids:
        notes.append(
            "Install mid-level horizontal ledgers and transoms in accordance with the working drawing."
        )

    notes += [
        "Install all plan, face, and longitudinal bracing shown on the approved drawing to provide "
        "sway resistance in both principal directions.",
        "Install platform boards, guardrails, mid-rails, toe boards, access arrangements, and any "
        "handrail load-resisting members required by the design.",
        "Tighten and torque-check all load-bearing couplers and support connections before the "
        "scaffold is released for inspection.",
    ]

    if tie_n:
        tie_str = ' and '.join(f'{h:.1f}m' for h in tie_h)
        notes.append(
            f"Gravlock or box-tie the scaffold structure to the existing structure at all "
            f"indicated tie points at {tie_str} height as shown on the working drawing."
        )

    notes += [
        "The scaffold structure must be inspected and tagged by a competent advance scaffold "
        "inspector after erection and before use.",
        "The load intensity stated on the design report must not be exceeded at any "
        "time during operations.",
        "All modifications made after erection must be carried out by a competent scaffold team "
        "with the approval of the scaffold engineer. End-user or third-party modification "
        "of this scaffold structure is strictly prohibited.",
        "For dismantling, perform the erection steps in reverse order.",
    ]
    return notes


# -- Main ----------------------------------------------------------------------

def main():
    from jinja2 import Environment, FileSystemLoader

    args = parse_args()
    OUT_DIR.mkdir(exist_ok=True)

    print("=== Scaffold Report Generator ===\n")

    # -- 1. Project info -------------------------------------------------------
    project = parse_project_info(INPUTS / 'project_info.txt')
    print(f"  Project : {project['DOCUMENT_NO']}")
    is_load_bearing = 'LOAD BEARING' in str(project.get('SCAFFOLD_TYPE') or '').upper()

    structure_above_ground = _optional_float(project.get('STRUCTURE_ABOVE_GROUND_M'))
    if project.get('STRUCTURE_ABOVE_GROUND_M', '').strip() and structure_above_ground is None:
        print("  [WARN] STRUCTURE_ABOVE_GROUND_M is not numeric; cover sentence skipped")

    # -- 2. STAAD parsing ------------------------------------------------------
    std_path = INPUTS / 'staad_command.txt'
    out_path = INPUTS / 'staad_output.txt'

    for p in (std_path, out_path):
        if not p.exists():
            print(f"  [ERROR] Missing: {p}")
            print("  Copy your STAAD .std/.out file contents into inputs/")
            sys.exit(1)

    print("  Parsing STAAD files ...")
    parser     = StaadParser(str(std_path), str(out_path))
    structural = parser.parse()
    g          = structural['geometry']

    drawing_format = _normalise_drawing_format(
        args.drawing_format or project.get("ENGINEERING_DRAWING_FORMAT")
    )

    if not args.skip_3d_render and _bool_setting(project.get("AUTO_RENDER_3D_MODEL"), True):
        if _bool_setting(project.get("SHOW_BOARDED_PLATFORM"), True):
            _write_platforms_txt(structural, is_load_bearing)
        else:
            _clear_platforms_txt()
        auto_render_3d_model(
            std_path,
            show_sole_board=_bool_setting(project.get("SHOW_SOLE_BOARD"), False),
            show_base_plate=_bool_setting(project.get("SHOW_BASE_PLATE"), True),
        )

    engineering_drawings = []
    if (
        not args.skip_engineering_drawings
        and _bool_setting(project.get("AUTO_ENGINEERING_DRAWINGS"), True)
        and drawing_format != "none"
    ):
        _update_title_block_values(project)
        engineering_drawings = generate_engineering_drawings(std_path, drawing_format)
    print(f"  Scaffold  : {g['width']:.1f}m W x {g['depth']:.1f}m D x {g['height']:.1f}m H")

    # -- 3. Wind calculation ---------------------------------------------------
    wind_height_override = _optional_float(project.get('WIND_CALC_HEIGHT_M'))
    if project.get('WIND_CALC_HEIGHT_M', '').strip() and wind_height_override is None:
        print("  [WARN] WIND_CALC_HEIGHT_M is not numeric; falling back to STAAD height")
    wind_height = wind_height_override if wind_height_override is not None else g['height']
    print(f"  Wind calc : z = {_format_number(wind_height)}m ...")
    wind = WindCalculator(wind_height).calculate()
    wind['z_default'] = g['height']
    print(f"             qp = {wind['qp_nm2']:.2f} N/m2  |  UDL = {wind['wind_udl']:.6f} kN/m")

    # -- 4. Logos & images -----------------------------------------------------
    nlng_logo    = load_logo('nlng')
    company_logo = load_logo('company')
    site_photo = load_image('site_photo')   # no placeholder if missing - intentional
    images = {k: load_image(k) for k in [
        '3d_model',
        'load_wind_x', 'load_wind_z',
        'connection_table',
        'deflection_vertical_table', 'deflection_horizontal_table',
    ]}

    # One diagram per LL / handrail load case: LL, LL-1, LL-2 ... (image files
    # load_platform_live.png, load_platform_live_1.png, load_platform_live_2.png ...)
    # A Load Bearing scaffold has no LL or handrail case at all -- its diagrams are just
    # the applied Dead Load (the equipment's own weight) plus wind X/Z (added separately,
    # below, only when the model actually has wind load cases).
    load_diagrams = []
    diagram_defs = (
        ('dead', 'load_dead_load', 'Dead Load', 'Dead Load (DL)'),
    ) if is_load_bearing else (
        ('platform_live', 'load_platform_live', 'Platform Live Load', 'Live Load (LL)'),
        ('handrail_x',    'load_handrail_x',    'Handrail X',         'Handrail Load X (HLX)'),
        ('handrail_z',    'load_handrail_z',    'Handrail Z',         'Handrail Load Z (HLZ)'),
    )
    for category, base, name, caption in diagram_defs:
        if category == 'dead':
            count = sum(
                1 for c in structural['load_cases']
                if c['category'] == 'dead' and not c.get('is_selfweight')
            )
        else:
            count = sum(1 for c in structural['load_cases'] if c['category'] == category)
        if category in ('platform_live', 'dead'):
            count = max(1, count)
        for i in range(count):
            key = base if i == 0 else f'{base}_{i}'
            suffix = '' if i == 0 else f'-{i}'
            images[key] = load_image(key)
            load_diagrams.append({
                'image': images[key], 'file': key + '.png',
                'name': name + suffix, 'caption': caption + suffix,
                'category': category,
            })
    loaded = sum(1 for v in images.values() if v)
    print(f"  Images    : {loaded}/{len(images)} found")

    # PDFs dropped in attachments/ are placed in the report before the conclusion
    attachments = collect_attachments(ROOT / 'attachments')
    if attachments:
        at = next(i for i, (anchor, _) in enumerate(REPORT_OUTLINE) if anchor == 'conclusion')
        REPORT_OUTLINE[at:at] = [
            (a['anchor'], a['title']) for a in attachments
        ]
        print(f"  Attachments: {len(attachments)} PDF(s), "
              f"{sum(a['pages'] for a in attachments)} page(s)")

    # -- 5. Derived values -----------------------------------------------------
    wl   = structural['wind_loads']
    ld   = structural['loads']
    hl   = structural.get('handrail_loads', {})
    geom = structural['geometry']
    plan_length = max(geom['width'], geom['depth'])
    plan_width = min(geom['width'], geom['depth'])
    structural['dimension_display'] = (
        f"{_format_number(plan_length)}m x {_format_number(plan_width)}m x {_format_number(geom['height'])}m"
    )
    platform_live_workings, swl_kn_m2 = _platform_live_workings(project, structural)
    trap_live_bays, trap_swl_kn_m2 = _platform_live_trap_workings(project, structural)
    structural['platform_live_workings'] = platform_live_workings
    structural['trap_live_bays'] = trap_live_bays

    # Load Bearing: the applied Dead Load can be modelled either as a UDL over a deck
    # (uniform) or as point loads on specific members (concentrated, e.g. equipment
    # resting on a few skid feet) -- auto-detected from which kind of member load the
    # STAAD model actually carries, overridable via LOAD_BEARING_LOAD_TYPE ("uniform" /
    # "concentrated") if that can't be trusted.
    load_type_override = str(project.get('LOAD_BEARING_LOAD_TYPE') or '').strip().upper()
    is_load_bearing_concentrated = False
    load_bearing_concentrated_loads = []
    load_bearing_concentrated_total_kn = 0.0
    if is_load_bearing:
        has_con = bool(ld.get('applied_dead_con_loads'))
        has_udl = bool(ld.get('applied_dead_member_loads'))
        if load_type_override.startswith('CONC'):
            is_load_bearing_concentrated = True
        elif load_type_override.startswith('UNIF'):
            is_load_bearing_concentrated = False
        else:
            is_load_bearing_concentrated = has_con and not has_udl
        if is_load_bearing_concentrated:
            load_bearing_concentrated_loads, load_bearing_concentrated_total_kn = (
                _load_bearing_concentrated_workings(structural)
            )

    structural['load_bearing_distribution'] = (
        _load_bearing_distribution_workings(project, structural)
        if is_load_bearing and not is_load_bearing_concentrated else []
    )
    structural['load_bearing_concentrated_loads'] = load_bearing_concentrated_loads
    structural['load_bearing_concentrated_total_kn'] = load_bearing_concentrated_total_kn
    if trap_live_bays:
        diameter = _radial_outer_diameter(structural)
        if diameter:
            structural['dimension_display'] = f"{_format_number(diameter)}m dia. x {_format_number(geom['height'])}m"
            structural['dimension_label'] = "(diameter x height)"
    swl_kn_m2 = max(swl_kn_m2, trap_swl_kn_m2)

    # Load Bearing: supports a fixed piece of equipment, not foot traffic, so there is no
    # BS EN 12811-1 load class to auto-detect from LL -- the engineer states the design
    # load intensity directly in project_info.txt. The Safe Working Load (kN, shown on
    # the cover page directly under Load Intensity) is auto-computed as the total applied
    # Dead Load (the equipment's own weight on the structure), excluding the scaffold's
    # own SELFWEIGHT case -- overridable via LOAD_BEARING_SWL_KN if that can't be trusted.
    load_bearing_swl_kn = None
    load_bearing_swl_kg = None
    load_bearing_static_weight_kn = None
    load_bearing_static_weight_kg = None
    if is_load_bearing:
        swl_kn_m2 = _optional_float(project.get('LOAD_BEARING_INTENSITY_KN_M2')) or 0.0
        override_swl = _optional_float(project.get('LOAD_BEARING_SWL_KN'))
        load_bearing_swl_kn = round(
            override_swl if override_swl is not None else ld.get('applied_dead_load_total_kn', 0.0), 3
        )
        load_bearing_swl_kg = round(load_bearing_swl_kn * 1000 / 9.81, 0)
        # The applied Dead Load already carries a 25% allowance (same convention as the
        # Hanging-scaffold chain hoist load) -- back-calculate the static weight it came from.
        load_bearing_static_weight_kn = round(load_bearing_swl_kn / 1.25, 3)
        load_bearing_static_weight_kg = round(load_bearing_static_weight_kn * 1000 / 9.81, 0)

    structural['swl_kn_m2'] = swl_kn_m2
    structural['swl_display'] = _format_load_value(swl_kn_m2)
    structural['swl_load_class'] = None if is_load_bearing else _load_class_for_intensity(swl_kn_m2)
    structural['brief_description'] = _brief_description(
        project,
        structural,
        _format_number(structure_above_ground),
    )
    show_assurance_note = _bool_setting(
        _project_value(project, 'CATEGORY_1_ASSURANCE_NOTE', 'SHOW_CATEGORY_1_NOTE', 'ASSURANCE_NOTE'),
        False
    )
    # Signature table: a role row only appears when it has a name, and the ID
    # column only appears at all when at least one of the rows actually being
    # shown has an ID to display.
    signatory_rows = [
        (role, pid, name)
        for role, pid, name in (
            ('DESIGNED BY', project.get('DESIGNED_BY_ID'), project.get('DESIGNED_BY_NAME')),
            ('VERIFIED BY', project.get('VERIFIED_BY_ID'), project.get('VERIFIED_BY_NAME')),
            ('CHECKED BY',  project.get('CHECKED_BY_ID'),  project.get('CHECKED_BY_NAME')),
            ('REVIEWED BY', project.get('REVIEWED_BY_ID'), project.get('REVIEWED_BY_NAME')),
            ('APPROVED BY', project.get('APPROVED_BY_ID'), project.get('APPROVED_BY_NAME')),
        )
        if str(name or '').strip()
    ]
    has_any_signatory_id = any(str(pid or '').strip() for _, pid, _ in signatory_rows)
    # Frictional resistance only means something when the model actually has a
    # KFX/KFZ spring base support ("FIXED BUT MX MY MZ KFX ... KFZ ..."); when
    # every support is a plain, fully-fixed support (no friction spring defined),
    # the calc would just be showing the parser's meaningless fallback default -
    # so hide it regardless of SCAFFOLD_TYPE.
    show_frictional_resistance = bool(structural.get('supports', {}).get('has_springs'))
    has_scaffold_type = bool(str(project.get('SCAFFOLD_TYPE') or '').strip())
    has_handrail = bool(hl.get('has_x') or hl.get('has_z'))
    has_ties = bool(structural.get('supports', {}).get('tie_nodes'))
    has_wind = bool(wl.get('has_wind'))
    show_tie_reactions = _bool_setting(project.get('SHOW_TIE_REACTIONS'), False)

    # Cover page tie force one-liners: the ULS-governing value for each direction
    # (ULS is the design-driving basis for tie bracket/clamp/anchor capacity).
    # FX and FZ are each independently governed — see net_global.governing_fx/fz.
    sr = structural.get('support_reactions', {})
    governing_fx = sr.get('net_global', {}).get('governing_fx', {})
    governing_fz = sr.get('net_global', {}).get('governing_fz', {})
    gov_fx_uls = governing_fx.get('ULS')
    gov_fz_uls = governing_fz.get('ULS')
    tie_sum_fx = gov_fx_uls['total_x'] if gov_fx_uls else None
    tie_sum_fz = gov_fz_uls['total_z'] if gov_fz_uls else None

    # STAAD-output source tags: TIE_FORCE_FX/FZ/FY are a manual design override (per the
    # project_info.txt comment), so once set the cover-page value no longer represents a
    # direct STAAD .out reading and must not be tagged as such.
    tie_fx_from_out = _optional_float(project.get('TIE_FORCE_FX')) is None
    tie_fz_from_out = _optional_float(project.get('TIE_FORCE_FZ')) is None
    tie_fy_from_out = _optional_float(project.get('TIE_FORCE_FY')) is None

    if _optional_float(project.get('TIE_FORCE_FX')) is not None:
        tie_sum_fx = _optional_float(project.get('TIE_FORCE_FX'))
    if _optional_float(project.get('TIE_FORCE_FZ')) is not None:
        tie_sum_fz = _optional_float(project.get('TIE_FORCE_FZ'))

    is_hanging = 'HANGING' in str(project.get('SCAFFOLD_TYPE') or '').upper()
    # A plain FIXED support (as opposed to "FIXED BUT ...") always carries a vertical (FY)
    # reaction, so the Total Vertical Load display applies whenever the STAAD model has one
    # — not just for Hanging scaffolds.
    has_fixed_supports = bool(structural.get('supports', {}).get('fixed_nodes'))
    # Ordinary ground-standing base plates ("FIXED BUT MX MY MZ") also carry a vertical
    # reaction, but nearly every project has these, so showing this by default would clutter
    # most reports — only wired in when explicitly requested.
    show_base_fy = _bool_setting(project.get('SHOW_BASE_FY'), False)
    tie_sum_fy = None
    if is_hanging or has_fixed_supports:
        gov_fy_uls = sr.get('net_fy_at_fixed', {}).get('governing_fy', {}).get('ULS')
        if gov_fy_uls:
            tie_sum_fy = gov_fy_uls['total_y']
    elif show_base_fy:
        gov_fy_base_uls = sr.get('net_fy_at_base', {}).get('governing_fy', {}).get('ULS')
        if gov_fy_base_uls:
            tie_sum_fy = gov_fy_base_uls['total_y']
    if _optional_float(project.get('TIE_FORCE_FY')) is not None:
        tie_sum_fy = _optional_float(project.get('TIE_FORCE_FY'))

    # -- Deflection L: look up member length from STAAD geometry -----------------
    members_dict = structural.get('members', {})
    d  = structural['displacements']
    # Primary auto-computed source (STAAD "MEMBER SECTION DISPLACEMENTS" / the
    # GUI's "Max Displacement" tool, SLS-filtered, local chord-relative resultant
    # -- see _parse_section_displacements). Falls back to the joint-based
    # MAXIMUM DISPLACEMENTS table (d) when a project has no section-displacement
    # output. project_info.txt's MAX_VERT_DISP_MM/MAX_HORIZ_DISP_MM remain the
    # manual override on top of either source.
    sd = structural.get('section_displacements', {})

    def _span_from_node_auto(node_id, fallback_mm):
        """Longest member connected to the critical-displacement node."""
        if node_id:
            lengths = [m['length_mm'] for m in members_dict.values()
                       if m.get('j1') == node_id or m.get('j2') == node_id]
            if lengths:
                return max(lengths)
        return fallback_mm

    def _member_length_mm(member_key, auto_member, fallback_mm):
        try:
            mid = int(project.get(member_key, 0) or 0)
            if mid and mid in members_dict:
                return members_dict[mid]['length_mm']
        except (ValueError, TypeError):
            pass
        if auto_member and auto_member in members_dict:
            return members_dict[auto_member]['length_mm']
        return fallback_mm

    vert_span_mm  = _member_length_mm('MAX_VERT_MEMBER', sd.get('max_vertical_member'),
                        _span_from_node_auto(d.get('max_vertical_node'),  geom['width'] * 1000))
    horiz_span_mm = _member_length_mm('MAX_HORIZ_MEMBER', sd.get('max_horizontal_member'),
                        _span_from_node_auto(d.get('max_horizontal_node'), geom['depth'] * 1000))
    vert_allow    = round(vert_span_mm  / 100, 1)
    horiz_allow   = round(horiz_span_mm / 200, 1)

    # Member details for report display
    def _member_info(member_key, auto_member=None, auto_node=None):
        try:
            mid = int(project.get(member_key, 0) or 0)
            if mid and mid in members_dict:
                return {'id': mid, 'length_mm': members_dict[mid]['length_mm']}
        except:
            pass
        if auto_member and auto_member in members_dict:
            return {'id': auto_member, 'length_mm': members_dict[auto_member]['length_mm']}
        if auto_node:
            connected = [(mid, m['length_mm']) for mid, m in members_dict.items()
                         if m.get('j1') == auto_node or m.get('j2') == auto_node]
            if connected:
                best_mid, best_len = max(connected, key=lambda x: x[1])
                return {'id': best_mid, 'length_mm': best_len}
        return None

    vert_member_info  = _member_info('MAX_VERT_MEMBER',  sd.get('max_vertical_member'),
                                      d.get('max_vertical_node'))
    horiz_member_info = _member_info('MAX_HORIZ_MEMBER', sd.get('max_horizontal_member'),
                                      d.get('max_horizontal_node'))

    total_horiz_x = round(wl.get('total_x', 0.0) + (hl.get('total_x', 0.0) if has_handrail else 0.0), 3)
    total_horiz_z = round(wl.get('total_z', 0.0) + (hl.get('total_z', 0.0) if has_handrail else 0.0), 3)
    vertical_live_rows = ld.get('platform_live_case_totals', [])
    vertical_live_total = round(max((row.get('total_y', 0.0) for row in vertical_live_rows), default=0.0), 3)

    # -- Connection stability: max axial in HORIZONTAL members only (coupler slipping) --
    def _float(val, fallback):
        try: return float(val) if val else fallback
        except: return fallback

    nodes_coord = structural.get('geometry', {}).get('nodes', {})

    def _is_horizontal(member_id):
        """True when member runs primarily in X-Z plane (ledger/transom), not Y (standard)."""
        m = members_dict.get(member_id)
        if not m:
            return True
        n1, n2 = nodes_coord.get(m['j1']), nodes_coord.get(m['j2'])
        if not n1 or not n2:
            return True
        dy = abs(n2[1] - n1[1])
        dx, dz = abs(n2[0] - n1[0]), abs(n2[2] - n1[2])
        return (dx * dx + dz * dz) > dy * dy

    # Real per-member, per-load-case axial force, from a STAAD 'PRINT MEMBER FORCES'
    # table (not the steel code-check block: the code-check axial is tied to whichever
    # load case governs that member's bending/combined-stress UC ratio, not necessarily
    # the load case with the largest raw axial force - which is what actually matters
    # for a coupler slipping check).
    member_forces = structural.get('member_forces') or {}
    combos = structural.get('load_combinations', [])

    def _combo_basis(combo):
        """ULS if the combo title says so, else SLS; falls back to inspecting the load
        factors (ULS combos here are always 1.5x, SLS combos always 1.0x) for projects
        whose combo titles don't carry an explicit ULS/SLS prefix."""
        title = str(combo.get('title', '')).strip().upper()
        if title.startswith('ULS'):
            return 'ULS'
        if title.startswith('SLS'):
            return 'SLS'
        factors = combo.get('factors', [])
        if factors and all(abs(abs(f) - 1.0) < 0.01 for _, f in factors):
            return 'SLS'
        return 'ULS'

    uls_lc_numbers = {c['number'] for c in combos if _combo_basis(c) == 'ULS'}
    sls_lc_numbers = {c['number'] for c in combos if _combo_basis(c) == 'SLS'}

    def _peak_axial(per_load, lc_numbers):
        """(abs_axial, signed_axial, node, load_case) of the largest-magnitude axial
        among the given load cases, or None if none apply."""
        candidates = [(abs(v[0]), v[0], v[1], lc) for lc, v in per_load.items() if lc in lc_numbers]
        return max(candidates, key=lambda t: t[0]) if candidates else None

    axial_source = 'member_forces'
    uls_rows = []
    for mid, per_load in member_forces.items():
        if not _is_horizontal(mid):
            continue
        peak = _peak_axial(per_load, uls_lc_numbers)
        if peak is None:
            continue
        abs_v, signed_v, node, lc = peak
        uls_rows.append({'member': mid, 'axial': round(abs_v, 3), 'node': node, 'lc': lc})
    uls_rows.sort(key=lambda r: r['axial'], reverse=True)

    # Manual override (mirrors the deflection-check pattern): auto-computed above from
    # the STAAD output; override only if that computation can't be trusted for a project.
    override_axial = _optional_float(project.get('MAX_AXIAL_KN'))

    if not uls_rows and override_axial is None:
        print("  [ERROR] Connection Stability Check: no per-member axial forces found in")
        print("          the STAAD output file, so the coupler check can't be auto-computed.")
        if not member_forces:
            print("          'MEMBER END FORCES' results are missing entirely -- the STAAD")
            print("          analysis commands need 'PRINT MEMBER FORCES ALL' (or similar)")
            print("          before PERFORM ANALYSIS, then re-run STAAD and update staad_output.txt.")
        else:
            print("          No horizontal member had a result under a ULS load combination.")
        print("          Alternatively, fill in MAX_AXIAL_KN (and MAX_AXIAL_MEMBER /")
        print("          MAX_AXIAL_NODE / MAX_AXIAL_LC) directly in project_info.txt.")
        sys.exit(1)

    if uls_rows:
        best = uls_rows[0]
        auto_axial, auto_axial_member = best['axial'], best['member']
        top_axial_members = uls_rows[:30]
    else:
        auto_axial, auto_axial_member = 0.0, None
        top_axial_members = []
    if override_axial is not None:
        auto_axial        = override_axial
        override_member   = _optional_float(project.get('MAX_AXIAL_MEMBER'))
        auto_axial_member = int(override_member) if override_member is not None else auto_axial_member
        axial_source      = 'manual'
        top_axial_members = [{
            'member': auto_axial_member, 'node': project.get('MAX_AXIAL_NODE') or '',
            'axial': round(override_axial, 3), 'lc': project.get('MAX_AXIAL_LC') or '',
        }]

    # Check ULS first; if the coupler class fails under ULS, fall back to SLS (unfactored,
    # gamma=1.0 — see Load Combinations legend). This is a fallback verification basis, not
    # a substitute UC check — the Status/Clause/UC Ratio columns are ULS-specific and are
    # not shown for the SLS view.
    connection_basis = 'ULS'
    max_axial        = auto_axial
    max_axial_member = str(auto_axial_member or '')
    connection_class = _connection_class(max_axial)

    override_sls_axial = _optional_float(project.get('MAX_AXIAL_SLS_KN'))
    if connection_class['status'] == 'FAIL':
        connection_basis = 'SLS'
        if override_sls_axial is not None:
            override_sls_member = _optional_float(project.get('MAX_AXIAL_SLS_MEMBER'))
            max_axial        = round(override_sls_axial, 3)
            max_axial_member = str(int(override_sls_member) if override_sls_member is not None else (auto_axial_member or ''))
            sls_lc           = project.get('MAX_AXIAL_SLS_LC') or (top_axial_members[0]['lc'] if top_axial_members else '')
            sls_node         = project.get('MAX_AXIAL_SLS_NODE') or (top_axial_members[0].get('node', '') if top_axial_members else '')
            axial_source     = 'manual'
            top_axial_members = [{
                'member': max_axial_member, 'node': sls_node,
                'axial': max_axial, 'lc': sls_lc,
            }]
        elif axial_source == 'member_forces':
            # Look up the SAME governing member's real SLS-combo axial directly - exact,
            # no unfactoring needed.
            peak = _peak_axial(member_forces.get(auto_axial_member, {}), sls_lc_numbers)
            if peak is not None:
                abs_v, signed_v, node, lc = peak
                max_axial = round(abs_v, 3)

            sls_rows = []
            for row in top_axial_members:
                peak = _peak_axial(member_forces.get(row['member'], {}), sls_lc_numbers)
                if peak is not None:
                    abs_v, signed_v, node, lc = peak
                    sls_rows.append({'member': row['member'], 'axial': round(abs_v, 3),
                                      'node': node, 'lc': lc})
                else:
                    sls_rows.append({**row, 'axial': round(row['axial'] / 1.5, 3)})
            sls_rows.sort(key=lambda r: r['axial'], reverse=True)
            top_axial_members = sls_rows
        else:
            # Manual-override fallback (no MAX_AXIAL_SLS_KN given): approximate SLS force
            # as ULS force / 1.5, since every ULS combo here is the same SLS combo at 1.5x.
            max_axial = round(auto_axial / 1.5, 3)
            top_axial_members = [
                {**m, 'axial': round(m['axial'] / 1.5, 3)}
                for m in top_axial_members
            ]
        connection_class = _connection_class(max_axial)

    # -- Deflection values (auto from .out file; project_info keys are optional overrides) --
    auto_vert_mm   = sd.get('max_vertical_mm')   if sd.get('max_vertical_lc')   else d['max_vertical_mm']
    auto_vert_lc   = sd.get('max_vertical_lc')   if sd.get('max_vertical_lc')   else d['max_vertical_lc']
    auto_horiz_mm  = sd.get('max_horizontal_mm') if sd.get('max_horizontal_lc') else d['max_horizontal_mm']
    auto_horiz_lc  = sd.get('max_horizontal_lc') if sd.get('max_horizontal_lc') else d['max_horizontal_lc']
    max_vert_mm   = _float(project.get('MAX_VERT_DISP_MM'),  auto_vert_mm)
    max_vert_lc   = project.get('MAX_VERT_DISP_LC',  '')  or str(auto_vert_lc)
    max_horiz_mm  = _float(project.get('MAX_HORIZ_DISP_MM'), auto_horiz_mm)
    max_horiz_lc  = project.get('MAX_HORIZ_DISP_LC', '')  or str(auto_horiz_lc)

    # Top-15 member lists for the deflection tables (mirrors the Member Axial Force
    # Summary's top-30 list). Auto from the section-displacement scan; a manual
    # MAX_VERT_DISP_MM/MAX_HORIZ_DISP_MM override collapses this to its single row.
    if _optional_float(project.get('MAX_VERT_DISP_MM')) is not None:
        top_vert_members = [{'member': vert_member_info['id'] if vert_member_info else '',
                              'lc': max_vert_lc, 'mm': max_vert_mm}]
    else:
        top_vert_members = sd.get('vert_rows', [])[:15]
    if _optional_float(project.get('MAX_HORIZ_DISP_MM')) is not None:
        top_horiz_members = [{'member': horiz_member_info['id'] if horiz_member_info else '',
                               'lc': max_horiz_lc, 'mm': max_horiz_mm}]
    else:
        top_horiz_members = sd.get('horiz_rows', [])[:15]

    install_notes = make_install_notes(structural, project)
    date_gen = datetime.now().strftime('%d-%b-%Y')

    # -- 6. Render template ----------------------------------------------------
    env = Environment(loader=FileSystemLoader(str(TMPL_DIR)))
    env.globals.update({
        'round': round,
        'abs':   abs,
    })

    cover_callout_font_pt = _cover_callout_font_pt(project.get('NOTE'), project.get('WARNING'))

    template = env.get_template('report.html')
    html = template.render(
        project       = project,
        structural    = structural,
        wind          = wind,
        nlng_logo     = nlng_logo,
        company_logo  = company_logo,
        images        = images,
        load_diagrams = load_diagrams,
        attachments   = attachments,
        vert_allow    = vert_allow,
        horiz_allow   = horiz_allow,
        total_horiz_x = total_horiz_x,
        total_horiz_z = total_horiz_z,
        cover_callout_font_pt = cover_callout_font_pt,
        vertical_live_total = vertical_live_total,
        has_handrail = has_handrail,
        has_ties = has_ties,
        has_wind = has_wind,
        has_scaffold_type = has_scaffold_type,
        show_assurance_note = show_assurance_note,
        signatory_rows = signatory_rows,
        has_any_signatory_id = has_any_signatory_id,
        show_frictional_resistance = show_frictional_resistance,
        is_load_bearing     = is_load_bearing,
        is_load_bearing_concentrated = is_load_bearing_concentrated,
        load_bearing_swl_kn = load_bearing_swl_kn,
        load_bearing_swl_kg = load_bearing_swl_kg,
        load_bearing_static_weight_kn = load_bearing_static_weight_kn,
        load_bearing_static_weight_kg = load_bearing_static_weight_kg,
        show_tie_reactions = show_tie_reactions,
        tie_sum_fx        = tie_sum_fx,
        tie_sum_fz        = tie_sum_fz,
        tie_sum_fy        = tie_sum_fy,
        tie_fx_from_out   = tie_fx_from_out,
        tie_fz_from_out   = tie_fz_from_out,
        tie_fy_from_out   = tie_fy_from_out,
        is_hanging        = is_hanging,
        has_fixed_supports = has_fixed_supports,
        show_base_fy       = show_base_fy,
        install_notes = install_notes,
        date_gen      = date_gen,
        max_axial        = max_axial,
        max_axial_member = max_axial_member,
        connection_class  = connection_class,
        connection_basis  = connection_basis,
        axial_source      = axial_source,
        top_axial_members = top_axial_members,
        max_vert_mm      = max_vert_mm,
        max_vert_lc      = max_vert_lc,
        max_horiz_mm     = max_horiz_mm,
        max_horiz_lc     = max_horiz_lc,
        top_vert_members  = top_vert_members,
        top_horiz_members = top_horiz_members,
        vert_span_mm      = vert_span_mm,
        vert_member_info  = vert_member_info,
        horiz_span_mm     = horiz_span_mm,
        horiz_member_info = horiz_member_info,
        site_photo       = site_photo,
        engineering_drawings = engineering_drawings,
        drawing_format   = drawing_format,
        structure_above_ground_m = _format_number(structure_above_ground),
    )

    # -- 7. Save HTML ----------------------------------------------------------
    doc = project['DOCUMENT_NO'].replace('/', '_')
    html_path = OUT_DIR / f'{doc}_Report.html'
    html_path.write_text(html, encoding='utf-8')
    print(f"\n  HTML  ->  {html_path}")

    # -- 8. PDF generation - 3 engines in order -------------------------------
    pdf_path = OUT_DIR / f'{doc}_Report.pdf'
    _ok = False

    # Engine 1: Playwright (if chromium was previously downloaded)
    if not _ok:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                br   = pw.chromium.launch()
                page = br.new_page()
                page.goto(f'file:///{html_path.resolve().as_posix()}')
                page.wait_for_load_state('networkidle')
                page.pdf(path=str(pdf_path), format='A4',
                         print_background=True,
                         display_header_footer=False,
                         margin={'top':'0mm','bottom':'0mm',
                                 'left':'0mm','right':'0mm'})
                br.close()
            print(f"  PDF   ->  {pdf_path}  [via Playwright]")
            _ok = True
        except Exception:
            pass

    # Engine 2: System Chrome / Edge (no install needed)
    if not _ok:
        _ok = _try_system_browser(html_path, pdf_path)

    # Engine 3: xhtml2pdf (pip install xhtml2pdf - pure Python, no binary)
    if not _ok:
        try:
            from xhtml2pdf import pisa
            resolved = _resolve_css_vars(html_path.read_text(encoding='utf-8'))
            with open(pdf_path, 'wb') as fout:
                pisa.CreatePDF(resolved, dest=fout)
            print(f"  PDF   ->  {pdf_path}  [via xhtml2pdf]")
            _ok = True
        except ImportError:
            pass
        except Exception as e:
            print(f"  [WARN] xhtml2pdf error: {e}")

    if not _ok:
        print("\n  HTML saved. To get a PDF, choose one:")
        print("  A) pip install xhtml2pdf        (pure Python, no extra downloads)")
        print("  B) playwright install chromium   (best quality, one-time ~150 MB)")
        print("  C) Open HTML in Chrome/Edge -> Ctrl+P -> Save as PDF")
    else:
        place_attachments(pdf_path, attachments)
        show_3d_iso = _bool_setting(project.get("SHOW_3D_ISOMETRIC_PAGE"), True)
        model_img = find_image_file('3d_model') if show_3d_iso else None
        show_sole_board_poster = _bool_setting(project.get("SHOW_SOLE_BOARD_POSTER"), True)
        poster_pdf = SOLE_BOARD_POSTER_PDF if (show_sole_board_poster and SOLE_BOARD_POSTER_PDF.exists()) else None
        if engineering_drawings or model_img or poster_pdf:
            append_engineering_drawings(pdf_path, engineering_drawings, model_img, poster_pdf)
        else:
            repair_pdf_links(pdf_path)

    print("\nDone.\n")


if __name__ == '__main__':
    main()
