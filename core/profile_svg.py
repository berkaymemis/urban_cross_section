# -*- coding: utf-8 -*-
"""UrbanCrossSection — 1/1000 Kentsel A-B Kesiti Vektörel SVG Üreteci (core/profile_svg.py).

Saf Python: Hiçbir qgis veya PyQt bağımlılığı içermez.
Jüri paftaları, Illustrator, Photoshop ve CAD için 1/1000 ölçekli mimari SVG dışa aktarımı.
"""

import math
from html import escape
from .profile_model import UrbanProfile
from .i18n import get_language, normalize_lang, tr_text


class SvgUrbanProfileExporter:
    """1/1000 Kentsel Silüet ve Topografya A-B Kesiti SVG Üreteci."""

    def __init__(self, profile: UrbanProfile):
        self.profile = profile

    def render_to_svg(self, width_px: int = 1400, height_px: int = 400) -> str:
        prof = self.profile
        margin_left = 70.0
        margin_right = 50.0
        margin_top = 60.0
        margin_bottom = 70.0

        plot_w = float(width_px) - margin_left - margin_right
        plot_h = float(height_px) - margin_top - margin_bottom

        scale_x = plot_w / max(1.0, prof.total_length)
        v_exag = max(1.0, getattr(prof, "vertical_exaggeration", 1.0))
        datum_z = prof.min_elevation
        eff_span = prof.elevation_span * v_exag + 16.0
        max_screen_z = datum_z + eff_span
        scale_y = plot_h / max(1.0, eff_span + 8.0)

        def to_screen(dist: float, elev: float):
            sx = margin_left + dist * scale_x
            disp_z = datum_z + (elev - datum_z) * v_exag
            sy = margin_top + (max_screen_z - disp_z) * scale_y
            return sx, sy

        base_y = margin_top + plot_h
        lang = normalize_lang(getattr(prof, "language", get_language()))
        is_tr = (lang == "tr")
        is_daylight = (prof.sky_theme == "daylight")
        title_col = "#0f172a" if is_daylight else "#ffffff"
        sub_col = "#0369a1" if is_daylight else "#fcd34d"
        ff = "Arial"

        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width_px} {height_px}" '
            f'width="{width_px}" height="{height_px}">',
            '<defs>',
        ]

        if prof.sky_theme == "sunset":
            lines.extend([
                '  <linearGradient id="skyGrad" x1="0" y1="0" x2="0" y2="1">',
                '    <stop offset="0%" stop-color="#312e81"/>',
                '    <stop offset="35%" stop-color="#4f46e5"/>',
                '    <stop offset="65%" stop-color="#db2777"/>',
                '    <stop offset="85%" stop-color="#ea580c"/>',
                '    <stop offset="100%" stop-color="#fef08a"/>',
                '  </linearGradient>',
            ])
        elif prof.sky_theme == "golden_hour":
            lines.extend([
                '  <linearGradient id="skyGrad" x1="0" y1="0" x2="0" y2="1">',
                '    <stop offset="0%" stop-color="#38bdf8"/>',
                '    <stop offset="50%" stop-color="#fed7aa"/>',
                '    <stop offset="100%" stop-color="#f97316"/>',
                '  </linearGradient>',
            ])
        else:
            lines.extend([
                '  <linearGradient id="skyGrad" x1="0" y1="0" x2="0" y2="1">',
                '    <stop offset="0%" stop-color="#e0f2fe"/>',
                '    <stop offset="60%" stop-color="#f0f9ff"/>',
                '    <stop offset="100%" stop-color="#ffffff"/>',
                '  </linearGradient>',
            ])

        lines.extend([
            '  <pattern id="soilHatch" width="12" height="12" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">',
            '    <line x1="0" y1="0" x2="0" y2="12" stroke="#451a03" stroke-width="0.8" opacity="0.35"/>',
            '  </pattern>',
            '  <filter id="bldgShadow" x="-5%" y="-5%" width="115%" height="115%">',
            '    <feDropShadow dx="2" dy="2" stdDeviation="2" flood-color="#0f172a" flood-opacity="0.25"/>',
            '  </filter>',
            '</defs>',
            '<!-- SKY & DRAFTING FOOTER -->',
            f'<rect x="0" y="0" width="{width_px}" height="{base_y + 4:.1f}" fill="url(#skyGrad)"/>',
            f'<rect x="0" y="{base_y + 4:.1f}" width="{width_px}" height="{height_px - base_y - 4:.1f}" fill="#f8fafc"/>',
        ])

        # Terrain polygon + hatching + surface polyline
        terrain_poly = [f"{to_screen(x_m, z_m)[0]:.1f},{to_screen(x_m, z_m)[1]:.1f}" for x_m, z_m in prof.terrain_points]
        end_sx, _ = to_screen(prof.total_length, 0.0)
        start_sx, _ = to_screen(0.0, 0.0)
        terrain_closed = list(terrain_poly) + [f"{end_sx:.1f},{base_y + 4:.1f}", f"{start_sx:.1f},{base_y + 4:.1f}"]
        pts_str = " ".join(terrain_closed)
        lines.append('<!-- TERRAIN SOIL BODY -->')
        lines.append(f'<polygon points="{pts_str}" fill="#78350f" opacity="0.92"/>')
        lines.append(f'<polygon points="{pts_str}" fill="url(#soilHatch)"/>')
        lines.append(f'<polyline points="{" ".join(terrain_poly)}" fill="none" stroke="#292524" stroke-width="2.5" stroke-linejoin="round"/>')

        # Roads
        for road in prof.roads:
            rx, ry = to_screen(road.center_dist, road.elevation)
            rw = max(6.0, road.width * scale_x)
            lines.append(f'<rect x="{rx - rw / 2:.1f}" y="{ry - 1.5:.1f}" width="{rw:.1f}" height="5" fill="#334155" stroke="#f8fafc" stroke-width="1"/>')
            if rw >= 18.0:
                lines.append(f'<text x="{rx:.1f}" y="{ry + 14:.1f}" font-family="{ff}" font-size="7.5" font-weight="bold" fill="#e2e8f0" text-anchor="middle">{escape(road.name[:16], quote=False)}</text>')

        # Contour crossings
        crossings = getattr(prof, "contour_crossings", [])
        if crossings and prof.source_type == "contours":
            lines.append('<!-- CONTOUR CROSSINGS -->')
            for cx_m, cz_m in crossings:
                csx, csy = to_screen(cx_m, cz_m)
                lines.append(f'<circle cx="{csx:.1f}" cy="{csy:.1f}" r="3.3" fill="#fbbf24" stroke="#78350f" stroke-width="1.2"/>')

        # Building masses (collect bounding boxes for label collision avoidance)
        lines.append('<!-- BUILDING MASSES -->')
        draw_order = sorted(
            prof.buildings,
            key=lambda b: (1 if getattr(b, "is_cut", True) else 0, -getattr(b, "depth_dist", 0.0)),
        )
        floor_tag = "K" if is_tr else "F"
        b_boxes = []
        for b in draw_order:
            is_cut = getattr(b, "is_cut", True)
            bx, by = to_screen(b.start_dist, b.top_elevation)
            z_g_s = prof.get_elevation_at(b.start_dist)
            z_g_e = prof.get_elevation_at(b.end_dist)
            z_anchor = min(b.ground_elevation, getattr(b, "ground_min_elevation", b.ground_elevation), z_g_s, z_g_e)
            _, by_ground_top = to_screen(b.start_dist, b.ground_elevation)
            _, by_ground_bot = to_screen(b.start_dist, z_anchor)
            bw = max(3.0, b.width * scale_x)
            bh_facade = max(6.0, by_ground_top - by)
            bh_total = max(bh_facade, by_ground_bot - by)
            b_boxes.append((bx, by, bx + bw, by + bh_total))

            fill_col = b.facade_color if is_cut else "#f1f5f9"
            stroke_col = b.outline_color if is_cut else "#94a3b8"
            stroke_w = "1.8" if is_cut else "1.0"
            grp_open = '<g filter="url(#bldgShadow)">' if is_cut else '<g opacity="0.65">'

            lines.append(grp_open)
            lines.append(f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh_total:.1f}" fill="{fill_col}" stroke="{stroke_col}" stroke-width="{stroke_w}"/>')
            if by_ground_bot > by_ground_top + 1.5:
                sub_col = "#94a3b8" if is_cut else "#cbd5e1"
                lines.append(f'  <rect x="{bx + 0.8:.1f}" y="{by_ground_top:.1f}" width="{max(1.0, bw - 1.6):.1f}" height="{by_ground_bot - by_ground_top:.1f}" fill="{sub_col}"/>')
            if b.floors > 1 and bh_facade >= 8.0:
                floor_px = bh_facade / float(b.floors)
                for fl in range(1, b.floors):
                    fy = by + fl * floor_px
                    lines.append(f'  <line x1="{bx + 1:.1f}" y1="{fy:.1f}" x2="{bx + bw - 1:.1f}" y2="{fy:.1f}" stroke="#cbd5e1" stroke-width="0.8"/>')
            lines.append(f'  <line x1="{bx - 2:.1f}" y1="{by:.1f}" x2="{bx + bw + 2:.1f}" y2="{by:.1f}" stroke="#0f172a" stroke-width="{2.2 if is_cut else 1.2}"/>')
            if bw >= 18.0:
                lines.append(f'  <text x="{bx + bw / 2:.1f}" y="{by + 11:.1f}" font-family="{ff}" font-size="8" font-weight="bold" fill="#1e293b" text-anchor="middle">{b.floors}{floor_tag}</text>')
            lines.append('</g>')

        # Vegetation
        lines.append('<!-- TREE CLUSTERS -->')
        for v in prof.vegetation:
            vx, vy = to_screen(v.center_dist, v.ground_elevation)
            t_rad = max(5.0, min(9.5, 2.0 * scale_y))
            t_h = max(8.0, v.tree_height * (scale_y / 2.6))
            cy_t = vy - t_h - t_rad * 0.6
            is_bg = getattr(v, "is_background", False)

            if is_bg:
                lines.append('<g opacity="0.45">')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy:.1f}" x2="{vx:.1f}" y2="{vy - t_h:.1f}" stroke="#475569" stroke-width="1.2"/>')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy - t_h * 0.6:.1f}" x2="{vx - 3.5:.1f}" y2="{vy - t_h - 1:.1f}" stroke="#475569" stroke-width="1.0"/>')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy - t_h * 0.6:.1f}" x2="{vx + 3.5:.1f}" y2="{vy - t_h - 1:.1f}" stroke="#475569" stroke-width="1.0"/>')
                lines.append(f'  <ellipse cx="{vx - t_rad * 0.55:.1f}" cy="{cy_t + 2:.1f}" rx="{t_rad * 0.75:.1f}" ry="{t_rad * 0.70:.1f}" fill="#64748b"/>')
                lines.append(f'  <ellipse cx="{vx + t_rad * 0.55:.1f}" cy="{cy_t + 2:.1f}" rx="{t_rad * 0.75:.1f}" ry="{t_rad * 0.70:.1f}" fill="#64748b"/>')
                lines.append(f'  <ellipse cx="{vx:.1f}" cy="{cy_t - 3:.1f}" rx="{t_rad * 0.90:.1f}" ry="{t_rad * 0.85:.1f}" fill="#64748b"/>')
                lines.append('</g>')
            else:
                lines.append('<g opacity="0.95">')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy:.1f}" x2="{vx:.1f}" y2="{vy - t_h:.1f}" stroke="#451a03" stroke-width="1.5"/>')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy - t_h * 0.6:.1f}" x2="{vx - 4:.1f}" y2="{vy - t_h - 1:.1f}" stroke="#451a03" stroke-width="1.2"/>')
                lines.append(f'  <line x1="{vx:.1f}" y1="{vy - t_h * 0.6:.1f}" x2="{vx + 4:.1f}" y2="{vy - t_h - 1:.1f}" stroke="#451a03" stroke-width="1.2"/>')
                lines.append(f'  <ellipse cx="{vx - t_rad * 0.55:.1f}" cy="{cy_t + 2:.1f}" rx="{t_rad * 0.72:.1f}" ry="{t_rad * 0.68:.1f}" fill="#15803d" stroke="#14532d" stroke-width="0.9"/>')
                lines.append(f'  <ellipse cx="{vx + t_rad * 0.55:.1f}" cy="{cy_t + 2:.1f}" rx="{t_rad * 0.72:.1f}" ry="{t_rad * 0.68:.1f}" fill="#16a34a" stroke="#14532d" stroke-width="0.9"/>')
                lines.append(f'  <ellipse cx="{vx:.1f}" cy="{cy_t - 3:.1f}" rx="{t_rad * 0.85:.1f}" ry="{t_rad * 0.80:.1f}" fill="#22c55e" stroke="#14532d" stroke-width="0.9"/>')
                lines.append('</g>')

        # Slope badges (never inside buildings; always legible inside soil or red crit pill)
        lines.append('<!-- SLOPE MARKERS -->')
        for sl in prof.calculate_slopes():
            sx, sy = to_screen(sl["mid_dist"], sl["mid_elev"])
            pct = sl["slope_pct"]
            is_crit = sl.get("is_critical", False) or abs(pct) >= prof.critical_slope_threshold
            bw_p = 76.0 if is_crit else 70.0
            bh_p = 16.0 if is_crit else 14.0
            by_p = sy + 12.0
            for bx1, by1, bx2, by2 in b_boxes:
                if (sx + bw_p * 0.4) >= bx1 and (sx - bw_p * 0.4) <= bx2:
                    if by_p < by2 + 4.0 and (by_p + bh_p) > by1:
                        by_p = max(by_p, by2 + 8.0)
            by_p = min(base_y - bh_p - 4.0, by_p)
            if is_crit:
                txt = escape(tr_text("prof_crit_badge", lang, pct=abs(pct)), quote=False)
                lines.append(f'<rect x="{sx - bw_p / 2:.1f}" y="{by_p:.1f}" width="{bw_p:.1f}" height="{bh_p:.1f}" rx="2" fill="#dc2626"/>')
                lines.append(f'<text x="{sx:.1f}" y="{by_p + 11.5:.1f}" font-family="{ff}" font-size="8.5" font-weight="bold" fill="#ffffff" text-anchor="middle">{txt}</text>')
            elif abs(pct) >= 3.0:
                txt = escape(tr_text("prof_slope_badge", lang, pct=abs(pct)), quote=False)
                lines.append(f'<rect x="{sx - bw_p / 2:.1f}" y="{by_p:.1f}" width="{bw_p:.1f}" height="{bh_p:.1f}" rx="2" fill="#1c1917" fill-opacity="0.7"/>')
                lines.append(f'<text x="{sx:.1f}" y="{by_p + 10.5:.1f}" font-family="{ff}" font-size="8" font-weight="bold" fill="#fef08a" text-anchor="middle">{txt}</text>')

        # Title, Subtitle & Legend
        safe_title = escape(prof.title, quote=False)
        stats = prof.get_statistics()
        l_dir = getattr(prof, "look_direction", "auto")
        look_lbl = tr_text(f"look_short_{l_dir}", lang, d=prof.look_depth)
        sub_text = escape(
            tr_text(
                "prof_sub_line",
                lang,
                src=prof.source_layer_name,
                look=look_lbl,
                ex=v_exag,
                len=prof.total_length,
                ms=stats.get("max_slope_pct", 0.0),
                min_z=stats.get("min_elevation", 0.0),
                max_z=stats.get("max_elevation", 0.0),
            ),
            quote=False,
        )
        lines.append('<!-- TITLE & METADATA -->')
        lines.append(f'<text x="{margin_left + 10:.1f}" y="30" font-family="{ff}" font-size="20" font-weight="bold" fill="{title_col}">{safe_title}</text>')
        lines.append(f'<text x="{margin_left + 12:.1f}" y="49" font-family="{ff}" font-size="9" font-weight="600" fill="{sub_col}">{sub_text}</text>')

        if prof.buildings:
            leg_x = width_px - margin_right - 195
            lines.append(f'<rect x="{leg_x:.1f}" y="12" width="190" height="22" rx="3" fill="#0f172a" fill-opacity="0.58"/>')
            lines.append(f'<rect x="{leg_x + 8:.1f}" y="17" width="10" height="10" fill="#ffffff" stroke="#0f172a" stroke-width="1.2"/>')
            lines.append(f'<text x="{leg_x + 22:.1f}" y="25" font-family="{ff}" font-size="8" font-weight="bold" fill="#f8fafc">{escape(tr_text("prof_legend_cut", lang), quote=False)}</text>')
            lines.append(f'<rect x="{leg_x + 86:.1f}" y="17" width="10" height="10" fill="#cbd5e1" stroke="#64748b" stroke-width="1"/>')
            lines.append(f'<text x="{leg_x + 100:.1f}" y="25" font-family="{ff}" font-size="8" font-weight="bold" fill="#f8fafc">{escape(tr_text("prof_legend_sil", lang), quote=False)}</text>')

        # Elevation Axis + Polyline Turn Badges (A, B, C...) & Fold Lines
        def _fmt_z(val: float, dec: int = 0) -> str:
            fmt = f"{{:.{dec}f}}"
            if abs(val) < (0.05 if dec > 0 else 0.5):
                return f"{fmt.format(0.0)}m"
            prefix = "+" if val > 0 else ""
            return f"{prefix}{fmt.format(val)}m"

        lines.append('<!-- ELEVATION AXIS -->')
        z_step = 20.0 if prof.elevation_span > 60 else 10.0 if prof.elevation_span > 20 else 5.0
        cur_z = math.floor(prof.min_elevation / z_step) * z_step
        while cur_z <= prof.max_elevation + 10.0:
            _, gy = to_screen(0.0, cur_z)
            if margin_top <= gy <= base_y:
                z_lbl = _fmt_z(cur_z, 0)
                lines.append(f'<line x1="{margin_left - 8:.1f}" y1="{gy:.1f}" x2="{width_px - margin_right:.1f}" y2="{gy:.1f}" stroke="#94a3b8" stroke-dasharray="3,4" stroke-width="0.6" opacity="0.45"/>')
                lines.append(f'<text x="{margin_left - 12:.1f}" y="{gy + 3:.1f}" font-family="{ff}" font-size="8" font-weight="bold" fill="{title_col}" text-anchor="end">{z_lbl}</text>')
            cur_z += z_step

        turn_pts = prof.turn_points or [
            (0.0, "A", prof.terrain_points[0][1] if prof.terrain_points else 0.0),
            (prof.total_length, "B", prof.terrain_points[-1][1] if prof.terrain_points else 0.0),
        ]

        lines.append('<!-- TURN POINTS & FOLD LINES -->')
        for t_idx, (t_dist, t_lbl, t_z) in enumerate(turn_pts):
            sx, sy = to_screen(t_dist, t_z)
            is_first = (t_idx == 0)
            is_last = (t_idx == len(turn_pts) - 1)
            is_turn = not is_first and not is_last

            # Intermediate polyline fold line into soil
            if is_turn:
                lines.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{sx:.1f}" y2="{base_y + 8:.1f}" stroke="#38bdf8" stroke-width="1.2" stroke-dasharray="4,3"/>')

            rx = sx - 36.0
            if is_first:
                rx = margin_left + 4
            elif is_last:
                rx = width_px - margin_right - 76
            rx = max(margin_left + 2.0, min(width_px - margin_right - 74.0, rx))

            top_y = sy - 24.0
            for bx1, by1, bx2, by2 in b_boxes:
                if rx + 72 >= bx1 and rx <= bx2 and top_y + 18 >= by1 and top_y <= by2:
                    top_y = min(top_y, by1 - 20.0)
            top_y = max(margin_top + 2.0, top_y)

            if top_y + 16 < sy - 2:
                lines.append(f'<line x1="{sx:.1f}" y1="{top_y + 16:.1f}" x2="{sx:.1f}" y2="{sy:.1f}" stroke="#38bdf8" stroke-width="1" stroke-dasharray="3,2"/>')

            lines.append(f'<rect x="{rx:.1f}" y="{top_y:.1f}" width="72" height="16" rx="2" fill="#0f172a" fill-opacity="0.82"/>')
            lines.append(f'<text x="{rx + 36:.1f}" y="{top_y + 11:.1f}" font-family="{ff}" font-size="8.5" font-weight="bold" fill="#38bdf8" text-anchor="middle">{escape(t_lbl, quote=False)}: {_fmt_z(t_z, 1)}</text>')

            # Distance axis vertex badge
            if is_turn:
                lines.append(f'<line x1="{sx:.1f}" y1="{base_y + 3:.1f}" x2="{sx:.1f}" y2="{base_y + 13:.1f}" stroke="#0284c7" stroke-width="1.6"/>')
                lines.append(f'<text x="{sx:.1f}" y="{base_y + 24:.1f}" font-family="{ff}" font-size="7.5" font-weight="bold" fill="#0284c7" text-anchor="middle">[{escape(t_lbl, quote=False)}]</text>')

        # Distance Axis
        lines.append('<!-- DISTANCE AXIS -->')
        lines.append(f'<line x1="{margin_left:.1f}" y1="{base_y + 10:.1f}" x2="{width_px - margin_right:.1f}" y2="{base_y + 10:.1f}" stroke="#334155" stroke-width="1.5"/>')
        d_step = 200.0 if prof.total_length > 1500 else 100.0 if prof.total_length > 400 else 50.0 if prof.total_length >= 100 else 10.0
        cur_d = 0.0
        while cur_d <= prof.total_length + 0.1:
            dx, _ = to_screen(cur_d, 0.0)
            lines.append(f'<line x1="{dx:.1f}" y1="{base_y + 6:.1f}" x2="{dx:.1f}" y2="{base_y + 14:.1f}" stroke="#334155" stroke-width="1.5"/>')
            lines.append(f'<text x="{dx:.1f}" y="{base_y + 26:.1f}" font-family="{ff}" font-size="8.5" font-weight="bold" fill="#1e293b" text-anchor="middle">{cur_d:.0f}m</text>')
            cur_d += d_step

        lines.append('</svg>')
        return "\n".join(lines)

    def save_to_file(self, filepath: str, width_px: int = 1400, height_px: int = 400) -> str:
        svg_content = self.render_to_svg(width_px, height_px)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(svg_content)
        return filepath
