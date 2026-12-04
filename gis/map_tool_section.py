# -*- coding: utf-8 -*-
"""UrbanCrossSection — Haritada A-B Kesit Çizgisi Çizme Etkileşimli Aracı (gis/map_tool_section.py).

Qt5 (QGIS 3) ve Qt6 (QGIS 4) tam uyumlu.
Kullanıcının QGIS harita tuvalinde A ve B noktalarını tıklayarak canlı kesit hattı çizmesini sağlar.
"""

import math
from qgis.PyQt.QtCore import pyqtSignal, Qt
from qgis.PyQt.QtGui import QColor

try:
    from qgis.gui import QgsMapTool, QgsRubberBand
    from qgis.core import QgsPointXY, QgsGeometry, QgsWkbTypes
except ImportError:
    QgsMapTool = object
    QgsRubberBand = None
    QgsGeometry = None

from .profile_sampler import _MetricFrame


class SectionLineMapTool(QgsMapTool):
    """Haritada A ve B noktalarına (veya kırıklı A-B-C... hattına) tıklayarak kesit çizgisi çeken interaktif harita aracı."""

    polylineCompleted = pyqtSignal(object)  # (points: List[QgsPointXY])
    sectionLineCompleted = pyqtSignal(object, object)  # (pt_a: QgsPointXY, pt_b: QgsPointXY)
    firstPointPicked = pyqtSignal(object)  # (pt_a: QgsPointXY)
    vertexPicked = pyqtSignal(int, object)  # (count: int, pt: QgsPointXY)

    def __init__(self, canvas, look_mode: str = "auto", look_depth: float = 25.0):
        super().__init__(canvas)
        self.canvas = canvas
        self.points: list = []
        self._last_hover = None
        self.look_mode = look_mode
        self.look_depth = max(0.0, float(look_depth))

        self.rubber_band = None
        self.corridor_band = None
        self.arrow_band = None

        if self.canvas and QgsRubberBand:
            self.corridor_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
            self.corridor_band.setFillColor(QColor(37, 99, 235, 38))
            self.corridor_band.setStrokeColor(QColor(37, 99, 235, 160))
            self.corridor_band.setWidth(1)

            self.rubber_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
            self.rubber_band.setColor(QColor("#dc2626"))
            self.rubber_band.setWidth(2)

            self.arrow_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
            self.arrow_band.setColor(QColor("#1d4ed8"))
            self.arrow_band.setWidth(2)

    @property
    def pt_a(self):
        return self.points[0] if self.points else None

    @property
    def pt_b(self):
        return self.points[-1] if len(self.points) >= 2 else None

    def set_look_options(self, look_mode: str, look_depth: float):
        self.look_mode = look_mode
        self.look_depth = max(0.0, float(look_depth))
        if self.points and self._last_hover is not None:
            self._update_polyline_preview(self._last_hover)

    def _update_preview(self, pt_a: QgsPointXY, pt_b: QgsPointXY):
        """Iki noktali onizleme uyumluluk metodu."""
        self.points = [pt_a]
        self._last_hover = pt_b
        self._update_polyline_preview(pt_b)

    def _update_polyline_preview(self, hover_pt=None):
        if not self.rubber_band:
            return

        all_pts = list(self.points)
        if hover_pt is not None:
            all_pts.append(hover_pt)

        self.rubber_band.reset(QgsWkbTypes.GeometryType.LineGeometry)
        for pt in all_pts:
            self.rubber_band.addPoint(pt)

        if self.corridor_band:
            self.corridor_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if self.arrow_band:
            self.arrow_band.reset(QgsWkbTypes.GeometryType.LineGeometry)

        if len(all_pts) < 2 or self.look_mode == "cut_only" or self.look_depth <= 0.5:
            return

        map_crs = None
        if self.canvas is not None and hasattr(self.canvas, "mapSettings"):
            map_crs = self.canvas.mapSettings().destinationCrs()

        sides = []
        if self.look_mode in ("left", "auto"):
            sides = [1.0]
        elif self.look_mode == "right":
            sides = [-1.0]
        elif self.look_mode == "both":
            sides = [1.0, -1.0]

        if not sides or not QgsGeometry:
            return

        all_arrow_parts = []
        for i in range(len(all_pts) - 1):
            p0 = all_pts[i]
            p1 = all_pts[i + 1]
            frame = _MetricFrame(p0, p1, map_crs)
            length = frame.total_len
            if length < 1.0:
                continue

            pa_m = frame.pt_a_m
            pb_m = frame.pt_b_m
            ux, uy = frame.ux, frame.uy
            nx, ny = frame.nx, frame.ny

            # Bakış koridoru poligonu
            if self.corridor_band:
                if len(sides) == 2:
                    la = frame.point_from_metric(QgsPointXY(pa_m.x() + nx * self.look_depth, pa_m.y() + ny * self.look_depth))
                    lb = frame.point_from_metric(QgsPointXY(pb_m.x() + nx * self.look_depth, pb_m.y() + ny * self.look_depth))
                    rb = frame.point_from_metric(QgsPointXY(pb_m.x() - nx * self.look_depth, pb_m.y() - ny * self.look_depth))
                    ra = frame.point_from_metric(QgsPointXY(pa_m.x() - nx * self.look_depth, pa_m.y() - ny * self.look_depth))
                    ring = [la, lb, rb, ra, la]
                else:
                    sgn = sides[0]
                    pa_e = frame.point_from_metric(QgsPointXY(pa_m.x() + sgn * nx * self.look_depth, pa_m.y() + sgn * ny * self.look_depth))
                    pb_e = frame.point_from_metric(QgsPointXY(pb_m.x() + sgn * nx * self.look_depth, pb_m.y() + sgn * ny * self.look_depth))
                    ring = [p0, p1, pb_e, pa_e, p0]
                self.corridor_band.addGeometry(QgsGeometry.fromPolygonXY([ring]), None)

            # Bakış Yönü Okları (segmentin orta ve uç kısımlarında)
            if self.arrow_band:
                arrow_len = max(8.0, min(self.look_depth * 0.75, length * 0.16))
                head_len = arrow_len * 0.36
                for sgn in sides:
                    ax, ay = nx * sgn, ny * sgn
                    tip_m = QgsPointXY(pb_m.x() + ax * arrow_len, pb_m.y() + ay * arrow_len)
                    w1_m = QgsPointXY(tip_m.x() - ax * head_len + ux * head_len * 0.6, tip_m.y() - ay * head_len + uy * head_len * 0.6)
                    w2_m = QgsPointXY(tip_m.x() - ax * head_len - ux * head_len * 0.6, tip_m.y() - ay * head_len - uy * head_len * 0.6)
                    tip = frame.point_from_metric(tip_m)
                    w1 = frame.point_from_metric(w1_m)
                    w2 = frame.point_from_metric(w2_m)
                    all_arrow_parts.append([p1, tip])
                    all_arrow_parts.append([w1, tip, w2])

        if self.arrow_band and all_arrow_parts and QgsGeometry:
            self.arrow_band.setToGeometry(QgsGeometry.fromMultiPolylineXY(all_arrow_parts), None)

    def add_point(self, pt: QgsPointXY):
        """Programatik veya GUI uzerinden kesit hattina nokta ekler."""
        if not self.points:
            self.points.append(pt)
            self._last_hover = pt
            if self.rubber_band:
                self.rubber_band.reset(QgsWkbTypes.GeometryType.LineGeometry)
                self.rubber_band.addPoint(pt)
            self.firstPointPicked.emit(pt)
        else:
            last_pt = self.points[-1]
            if math.hypot(pt.x() - last_pt.x(), pt.y() - last_pt.y()) > 1e-4:
                self.points.append(pt)
                self._last_hover = pt
                self.vertexPicked.emit(len(self.points), pt)
                self._update_polyline_preview(pt)

    def complete_polyline(self):
        """Kirikli kesit cizimini sonlandirir ve sinyalleri tetikler."""
        self._finish()

    def _finish(self):
        if len(self.points) >= 2:
            pts = list(self.points)
            self.reset()
            self.polylineCompleted.emit(pts)
            self.sectionLineCompleted.emit(pts[0], pts[-1])

    def canvasPressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            click_pt = self.toMapCoordinates(event.pos())
            self.add_point(click_pt)
        elif event.button() == Qt.MouseButton.RightButton:
            if len(self.points) >= 2:
                self._finish()
            else:
                self.reset()

    def canvasDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and len(self.points) >= 2:
            self._finish()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if len(self.points) >= 2:
                self._finish()
        elif event.key() == Qt.Key.Key_Escape:
            self.reset()

    def canvasMoveEvent(self, event):
        if self.points:
            curr_pt = self.toMapCoordinates(event.pos())
            self._last_hover = curr_pt
            self._update_polyline_preview(curr_pt)

    def deactivate(self):
        self.reset()
        if hasattr(super(), "deactivate"):
            super().deactivate()

    def reset(self):
        self.points.clear()
        self._last_hover = None
        if self.rubber_band:
            self.rubber_band.reset(QgsWkbTypes.GeometryType.LineGeometry)
        if self.corridor_band:
            self.corridor_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if self.arrow_band:
            self.arrow_band.reset(QgsWkbTypes.GeometryType.LineGeometry)
