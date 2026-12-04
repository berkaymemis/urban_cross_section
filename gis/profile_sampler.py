# -*- coding: utf-8 -*-
"""UrbanCrossSection — Haritadan A-B Kesiti Örnekleme ve Topografya Entegrasyonu (gis/profile_sampler.py).

Qt5 (QGIS 3) ve Qt6 (QGIS 4) tam uyumlu.
Harita üzerindeki A ve B noktaları arasından geçen doğru boyunca:
1. DEM / Sayısal Yükseklik Modeli (Raster) yüksek hassasiyetli örnekleme (CRS dönüşümü dahil).
2. Eğim Rasterı (% eğim) doğrudan sorgulama veya sayısal gradyan hesabı.
3. Eşyükselti Eğrileri (Vektör İzoipsler) geometrik kesişim ve PCHIP monoton kübik enterpolasyon.
4. Bina poligonları (kat adedi ve taban kotu) ve yol kesişimlerinin kentsel profile aktarılması.
"""

import math
import re
from typing import Optional, List, Tuple, Dict, Any

import unicodedata

from qgis.core import (
    NULL,
    QgsProject,
    QgsPointXY,
    QgsGeometry,
    QgsRectangle,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsWkbTypes,
    QgsUnitTypes,
    QgsFeatureRequest,
    QgsCoordinateTransform,
    QgsCoordinateReferenceSystem,
)

GEOM_Z_FIELD = "__GEOM_Z__"

_TR_ASCII_TABLE = str.maketrans({
    "Ç": "c", "ç": "c",
    "Ğ": "g", "ğ": "g",
    "İ": "i", "I": "i", "ı": "i",
    "Ö": "o", "ö": "o",
    "Ş": "s", "ş": "s",
    "Ü": "u", "ü": "u",
})


def _norm_tr_ascii(text: object) -> str:
    """Normalize Turkish and accented strings into lowercase ASCII for fuzzy matching."""
    if text is None:
        return ""
    s = str(text).translate(_TR_ASCII_TABLE)
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower().strip()


def _is_metric_conformal_crs(crs: QgsCoordinateReferenceSystem) -> bool:
    """Return True if *crs* is valid, projected in meters, and not Web Mercator."""
    if not crs or not crs.isValid() or crs.isGeographic():
        return False
    authid = (crs.authid() or "").upper()
    if authid in ("EPSG:3857", "EPSG:900913"):
        return False
    proj_str = (crs.toProj() or "").lower()
    if "+proj=merc" in proj_str or "+proj=webmerc" in proj_str:
        return False
    return crs.mapUnits() == QgsUnitTypes.DistanceUnit.DistanceMeters


class _MetricFrame:
    """Coordinate transformation frame measuring horizontal distance & azimuth in true local meters."""

    def __init__(
        self,
        pt_a: QgsPointXY,
        pt_b: QgsPointXY,
        source_crs: Optional[QgsCoordinateReferenceSystem] = None,
    ):
        proj = QgsProject.instance()
        crs = source_crs if (source_crs and source_crs.isValid()) else proj.crs()
        self.proj = proj
        self.source_crs = crs

        if not crs or not crs.isValid():
            self.metric_crs = crs
            self.to_metric = None
            self.from_metric = None
        elif _is_metric_conformal_crs(crs):
            self.metric_crs = crs
            self.to_metric = None
            self.from_metric = None
        else:
            cx = (pt_a.x() + pt_b.x()) * 0.5
            cy = (pt_a.y() + pt_b.y()) * 0.5
            wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
            if crs != wgs84:
                to_wgs = QgsCoordinateTransform(crs, wgs84, proj)
                center_wgs = to_wgs.transform(QgsPointXY(cx, cy))
                lon0, lat0 = center_wgs.x(), center_wgs.y()
            else:
                lon0, lat0 = cx, cy
            lat0 = max(-85.0, min(85.0, lat0))
            proj_def = (
                f"+proj=tmerc +lat_0={lat0:.8f} +lon_0={lon0:.8f} "
                "+k=1 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs"
            )
            local_crs = QgsCoordinateReferenceSystem.fromProj(proj_def)
            if local_crs.isValid():
                self.metric_crs = local_crs
                self.to_metric = QgsCoordinateTransform(crs, local_crs, proj)
                self.from_metric = QgsCoordinateTransform(local_crs, crs, proj)
            else:
                self.metric_crs = crs
                self.to_metric = None
                self.from_metric = None

        self.pt_a_m = self.point_to_metric(pt_a)
        self.pt_b_m = self.point_to_metric(pt_b)
        self.dx = self.pt_b_m.x() - self.pt_a_m.x()
        self.dy = self.pt_b_m.y() - self.pt_a_m.y()
        self.total_len = math.hypot(self.dx, self.dy)
        if self.total_len > 1e-6:
            self.ux = self.dx / self.total_len
            self.uy = self.dy / self.total_len
        else:
            self.ux = 1.0
            self.uy = 0.0
        self.nx = -self.uy
        self.ny = self.ux

    def point_to_metric(self, pt: QgsPointXY, src_crs: Optional[QgsCoordinateReferenceSystem] = None) -> QgsPointXY:
        if src_crs and src_crs.isValid() and self.metric_crs and self.metric_crs.isValid():
            if src_crs != self.metric_crs:
                ct = QgsCoordinateTransform(src_crs, self.metric_crs, self.proj)
                return ct.transform(pt)
            return QgsPointXY(pt)
        if self.to_metric is not None:
            return self.to_metric.transform(pt)
        return QgsPointXY(pt)

    def point_from_metric(self, pt_m: QgsPointXY, dst_crs: Optional[QgsCoordinateReferenceSystem] = None) -> QgsPointXY:
        if dst_crs and dst_crs.isValid() and self.metric_crs and self.metric_crs.isValid():
            if dst_crs != self.metric_crs:
                ct = QgsCoordinateTransform(self.metric_crs, dst_crs, self.proj)
                return ct.transform(pt_m)
            return QgsPointXY(pt_m)
        if self.from_metric is not None:
            return self.from_metric.transform(pt_m)
        return QgsPointXY(pt_m)

    def layer_to_metric(self, layer_crs: Optional[QgsCoordinateReferenceSystem]) -> Optional[QgsCoordinateTransform]:
        if layer_crs and layer_crs.isValid() and self.metric_crs and self.metric_crs.isValid():
            if layer_crs != self.metric_crs:
                return QgsCoordinateTransform(layer_crs, self.metric_crs, self.proj)
        return None

    def metric_to_layer(self, layer_crs: Optional[QgsCoordinateReferenceSystem]) -> Optional[QgsCoordinateTransform]:
        if layer_crs and layer_crs.isValid() and self.metric_crs and self.metric_crs.isValid():
            if layer_crs != self.metric_crs:
                return QgsCoordinateTransform(self.metric_crs, layer_crs, self.proj)
        return None

    def point_at_s(self, s_m: float) -> QgsPointXY:
        return QgsPointXY(self.pt_a_m.x() + self.ux * s_m, self.pt_a_m.y() + self.uy * s_m)

    def project_point_m(self, pt_m: QgsPointXY) -> Tuple[float, float]:
        rx = pt_m.x() - self.pt_a_m.x()
        ry = pt_m.y() - self.pt_a_m.y()
        along = rx * self.ux + ry * self.uy
        perp = rx * self.nx + ry * self.ny
        return along, perp

    def rect_to_layer(self, rect_m: QgsRectangle, layer_crs: Optional[QgsCoordinateReferenceSystem]) -> Optional[QgsRectangle]:
        ct = self.metric_to_layer(layer_crs)
        if ct is None:
            return rect_m
        # Transform perimeter sample points to avoid RTree antimeridian/singular distortion
        xs = [rect_m.xMinimum(), (rect_m.xMinimum() + rect_m.xMaximum()) * 0.5, rect_m.xMaximum()]
        ys = [rect_m.yMinimum(), (rect_m.yMinimum() + rect_m.yMaximum()) * 0.5, rect_m.yMaximum()]
        pts = []
        for x in xs:
            for y in ys:
                try:
                    tp = ct.transform(QgsPointXY(x, y))
                except (RuntimeError, ValueError):
                    tp = None
                if tp is not None and math.isfinite(tp.x()) and math.isfinite(tp.y()):
                    pts.append(tp)
        if not pts:
            return None
        min_x = min(p.x() for p in pts)
        max_x = max(p.x() for p in pts)
        min_y = min(p.y() for p in pts)
        max_y = max(p.y() for p in pts)
        return QgsRectangle(min_x, min_y, max_x, max_y)

from ..core.profile_model import (
    UrbanProfile,
    BuildingMass,
    VegetationCluster,
    RoadIncision,
    pchip_interpolate_series,
)
from ..core.i18n import get_language, normalize_lang, tr_text


def find_dem_raster_layer() -> Optional[QgsRasterLayer]:
    """Projedeki Sayısal Yükseklik Modeli (DEM / DTM / SRTM) raster katmanını bulur."""
    proj = QgsProject.instance()
    best_layer = None
    best_score = -1

    dem_kw = ("dem", "dtm", "dsm", "srtm", "aster", "alos", "yukseklik", "elevation", "elev", "rakim", "topograf")
    exclude_kw = ("egim", "slope", "meyil", "yuzde", "aspect", "baki", "hillshade", "kabartma", "golge", "osm", "ortho", "ortofoto", "uydu", "satellite")
    web_providers = ("wms", "xyz", "wmts", "arcgismapserver", "arcgisfeatureserver")

    for layer in proj.mapLayers().values():
        if not (isinstance(layer, QgsRasterLayer) and layer.isValid()):
            continue
        prov = layer.dataProvider()
        if prov and prov.name().lower() in web_providers:
            continue
        name_n = _norm_tr_ascii(layer.name())
        has_dem = any(k in name_n for k in dem_kw)
        has_excl = any(k in name_n for k in exclude_kw)
        if has_excl and not has_dem:
            continue
        if has_dem:
            score = 100
            if "dem" in name_n or "dtm" in name_n or "yukseklik" in name_n:
                score += 20
        elif layer.bandCount() <= 2:
            score = 10
        else:
            # Skip multi-band RGB orthophotos unless named like DEM
            continue
        if score > best_score:
            best_score = score
            best_layer = layer
    return best_layer


def find_slope_raster_layer() -> Optional[QgsRasterLayer]:
    """Projedeki Eğim (%) raster katmanını bulur."""
    proj = QgsProject.instance()
    for layer in proj.mapLayers().values():
        if isinstance(layer, QgsRasterLayer) and layer.isValid():
            name_n = _norm_tr_ascii(layer.name())
            if any(k in name_n for k in ("egim", "slope", "meyil", "yuzde", "inclination")):
                return layer
    return None


def find_contour_vector_layer() -> Optional[QgsVectorLayer]:
    """Projedeki eşyükselti eğrileri (münhani / izoips / contour) vektör çizgi katmanını bulur."""
    proj = QgsProject.instance()
    strong_kw = (
        "esyukselti", "es_yukselti", "egyukselti", "es_yukseklik", "yukselti",
        "contour", "izoips", "munhani", "tesviye", "kontur",
    )
    weak_kw = ("egri", "kot", "yukseklik", "elev")
    exclude_kw = ("yol", "road", "cadde", "sokak", "street", "ulasim", "kesit", "section", "akarsu", "dere", "sinir", "parsel")

    best_layer = None
    best_score = 0
    for layer in proj.mapLayers().values():
        if not (isinstance(layer, QgsVectorLayer) and layer.isValid()):
            continue
        if layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            continue
        name_n = _norm_tr_ascii(layer.name())
        is_excl = any(k in name_n for k in exclude_kw)
        elev_fld = detect_elevation_field(layer)
        if any(k in name_n for k in strong_kw):
            score = 100
        elif any(k in name_n for k in weak_kw) and not is_excl:
            score = 60
        elif elev_fld is not None and not is_excl:
            score = 40
        else:
            continue
        if elev_fld is not None:
            score += 25
        if score > best_score:
            best_score = score
            best_layer = layer
    return best_layer


def _parse_elevation_value(raw_val: Any) -> Optional[float]:
    """Öznitelik veya 3B geometriden sayısal kot değerini (m) güvenli şekilde okur."""
    if raw_val is None or raw_val == NULL or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        val = float(raw_val)
        return val if math.isfinite(val) else None

    s = str(raw_val).strip()
    if not s:
        return None
    s_norm = _norm_tr_ascii(s)
    if s_norm in ("null", "none", "nan", "yok", "-", "n/a"):
        return None

    m = re.search(r"[-+]?\d[\d.,]*", s)
    if not m:
        return None
    num_tok = m.group(0)
    if "," in num_tok and "." in num_tok:
        if num_tok.rfind(",") > num_tok.rfind("."):
            num_tok = num_tok.replace(".", "").replace(",", ".")
        else:
            num_tok = num_tok.replace(",", "")
    elif "," in num_tok:
        num_tok = num_tok.replace(",", ".")
    try:
        val = float(num_tok)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def detect_elevation_field(layer: QgsVectorLayer) -> Optional[str]:
    """Eşyükselti katmanında kot / yükseklik öznitelik alanını (veya 3B Z) tespit eder."""
    if not layer or not layer.isValid():
        return None
    fields = list(layer.fields())
    ignored_exact = {
        "fid", "gid", "ogc_fid", "objectid", "oid", "id", "uid", "globalid",
        "shape_len", "shape_length", "shape_area", "st_length", "st_area",
        "uzunluk", "length", "len", "alan", "area", "tip", "type", "tur",
        "ad", "isim", "name", "layer", "renk", "color", "kat",
    }
    exact_cands = (
        "kot", "elevation", "elev", "yukseklik", "rakim", "z", "z_val",
        "level", "lvl", "contour", "cont", "kontur", "height", "h", "deger", "val", "alt", "altitude",
    )

    def _is_numeric_field(fld) -> bool:
        return bool(fld.isNumeric())

    def _field_has_values(fld_name: str) -> bool:
        cnt = 0
        for f in layer.getFeatures():
            if _parse_elevation_value(f[fld_name]) is not None:
                return True
            cnt += 1
            if cnt >= 25:
                break
        return False

    has_feats = layer.featureCount() > 0

    # 1. Exact candidate match (prefer numeric fields; skip all-NULL columns when layer has 3D Z)
    for cand in exact_cands:
        num_match = None
        str_match = None
        for fld in fields:
            fn_n = _norm_tr_ascii(fld.name())
            if fn_n == cand and fn_n not in ignored_exact:
                if has_feats and not _field_has_values(fld.name()):
                    continue
                if _is_numeric_field(fld):
                    num_match = fld.name()
                    break
                if str_match is None:
                    str_match = fld.name()
        if num_match is not None:
            return num_match
        if str_match is not None:
            return str_match

    # 2. Substring match while rejecting ID/length fields
    sub_cands = ("kot", "elev", "yuksek", "rakim", "contour", "kontur", "izoips", "munhani", "tesviye", "z_val", "height")
    for sub in sub_cands:
        for fld in fields:
            fn_n = _norm_tr_ascii(fld.name())
            if fn_n in ignored_exact or any(b in fn_n for b in ("objectid", "ogc_fid", "length", "uzunluk", "shape_")):
                continue
            if sub in fn_n:
                if has_feats and not _field_has_values(fld.name()):
                    continue
                return fld.name()

    # 3. 3D LineStringZ geometry fallback (never fall back blindly to FID)
    if QgsWkbTypes.hasZ(layer.wkbType()):
        return GEOM_Z_FIELD
    return None


def _extract_feature_elevation(
    feat: Any,
    geom: QgsGeometry,
    elev_field: Optional[str],
    sample_pt_layer: Optional[QgsPointXY] = None,
) -> Optional[float]:
    """Öznitelik alanından veya 3B geometriden kot değerini çıkarır."""
    if elev_field and elev_field != GEOM_Z_FIELD:
        field_names = feat.fields().names()
        target_name = None
        if elev_field in field_names:
            target_name = elev_field
        else:
            ef_norm = _norm_tr_ascii(elev_field)
            for fn in field_names:
                if _norm_tr_ascii(fn) == ef_norm:
                    target_name = fn
                    break
        if target_name is not None:
            parsed = _parse_elevation_value(feat[target_name])
            if parsed is not None:
                return parsed

    # Fallback or explicit 3D Z extraction
    if (elev_field == GEOM_Z_FIELD or elev_field is None) and geom and QgsWkbTypes.hasZ(geom.wkbType()):
        if sample_pt_layer is not None:
            sq_dist, _min_pt, after_idx, _left = geom.closestSegmentWithContext(sample_pt_layer)
            if math.isfinite(sq_dist) and after_idx >= 1:
                v0 = geom.vertexAt(after_idx - 1)
                v1 = geom.vertexAt(after_idx)
                z0 = v0.z()
                z1 = v1.z()
                if math.isfinite(z0) and math.isfinite(z1):
                    vx = v1.x() - v0.x()
                    vy = v1.y() - v0.y()
                    seg_l2 = vx * vx + vy * vy
                    if seg_l2 > 1e-12:
                        t = max(
                            0.0,
                            min(
                                1.0,
                                ((sample_pt_layer.x() - v0.x()) * vx + (sample_pt_layer.y() - v0.y()) * vy)
                                / seg_l2,
                            ),
                        )
                    else:
                        t = 0.0
                    return float(z0 + t * (z1 - z0))
        z_vals = []
        for v in geom.vertices():
            zv = v.z()
            if math.isfinite(zv):
                z_vals.append(float(zv))
        if z_vals:
            return sum(z_vals) / float(len(z_vals))
    return None


def find_building_polygon_layer() -> Optional[QgsVectorLayer]:
    """Projedeki bina veya yapı poligon katmanını bulur."""
    proj = QgsProject.instance()
    for layer in proj.mapLayers().values():
        if isinstance(layer, QgsVectorLayer) and layer.isValid():
            if layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                name_n = _norm_tr_ascii(layer.name())
                if any(k in name_n for k in ("bina", "yapi", "building", "structure", "konut", "mevcut_durum", "mevcut durum", "footprint")):
                    return layer
    return None


def detect_building_floors_field(layer: QgsVectorLayer) -> Optional[str]:
    """Bina katmanında kat adedi alanını tespit eder (MAKS/TAKBİS/yerel adlar dahil)."""
    if not layer or not layer.isValid():
        return None
    field_names = [f.name() for f in layer.fields()]
    exact_cands = (
        "zeminustukatsayisi",
        "kat_sayisi",
        "katsayisi",
        "ortalama_kat",
        "kat",
        "kat_adedi",
        "katadedi",
        "bina_kat",
        "max_kat",
        "floors",
        "num_floors",
        "n_floors",
        "building_levels",
        "levels",
        "height",
        "yukseklik",
        "h",
    )
    for candidate in exact_cands:
        for fn in field_names:
            if candidate == _norm_tr_ascii(fn):
                return fn
    for fn in field_names:
        fn_n = _norm_tr_ascii(fn)
        if fn_n in ("fid", "id", "objectid", "ada", "parsel", "blok"):
            continue
        if any(tok in fn_n for tok in ("kat", "floor", "level", "storey")):
            return fn
    return None


def parse_floor_count(raw_val: Any) -> Optional[int]:
    """Türkçe öznitelik değerlerinden ('4', '4.0', '3,5', '4 Kat', 'Z+3', 'B+Z+4') net kat sayısını çözer."""
    if raw_val is None or raw_val == NULL or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        if not math.isfinite(float(raw_val)) or float(raw_val) <= 0:
            return None
        return max(1, int(round(float(raw_val))))

    s = _norm_tr_ascii(raw_val).upper()
    if not s or s in ("NULL", "NONE", "YOK", "-", "0"):
        return None

    m_z = re.search(r"Z\s*\+\s*(\d+)", s)
    if m_z:
        return max(1, 1 + int(m_z.group(1)))

    s_num = s.replace(",", ".")
    m_n = re.search(r"(\d+(?:\.\d+)?)", s_num)
    if m_n:
        val_f = float(m_n.group(1))
        if val_f > 0:
            return max(1, int(round(val_f)))
    return None


def find_road_layer() -> Optional[QgsVectorLayer]:
    """Projedeki yol / cadde / imar hattı çizgi veya poligon katmanını bulur."""
    proj = QgsProject.instance()
    exclude_kw = ("esyukselti", "es_yukselti", "contour", "izoips", "munhani", "tesviye", "bina", "yapi", "building")
    for layer in proj.mapLayers().values():
        if isinstance(layer, QgsVectorLayer) and layer.isValid():
            name_n = _norm_tr_ascii(layer.name())
            if any(k in name_n for k in exclude_kw):
                continue
            if any(k in name_n for k in ("yol", "road", "cadde", "sokak", "arter", "street", "ulasim", "bulvar", "network")):
                return layer
    return None


# -----------------------------------------------------------------------------
# 1. DEM RASTER ÖRNEKLEME MOTORU (Yüksek Hassasiyet + CRS Dönüşümü)
# -----------------------------------------------------------------------------

def _sample_raster_bilinear(
    layer: QgsRasterLayer,
    pt: QgsPointXY,
    cache: dict,
    band: int = 1,
    min_valid: float = -1000.0,
    max_valid: float = 1e6,
) -> Optional[float]:
    """Raster katmandan piksel merkezi tabanlı bilineer enterpolasyon ile değer okur."""
    provider = layer.dataProvider()
    if provider is None:
        return None
    ext = layer.extent()
    if ext.isEmpty() or not ext.contains(pt):
        return None

    has_nodata = provider.sourceHasNoDataValue(band)
    nodata_val = provider.sourceNoDataValue(band) if has_nodata else None

    def _read_single(q_pt: QgsPointXY) -> Optional[float]:
        ident = provider.sample(q_pt, band)
        if ident is None:
            return None
        val, ok = ident if isinstance(ident, (tuple, list)) else (ident, True)
        if not ok:
            return None
        fval = float(val)
        if not math.isfinite(fval):
            return None
        if has_nodata and nodata_val is not None and math.isfinite(nodata_val) and abs(fval - nodata_val) <= 1e-6:
            return None
        if fval < min_valid or fval > max_valid:
            return None
        return fval

    w = layer.width()
    h = layer.height()
    if 2 <= w <= 500000 and 2 <= h <= 500000 and ext.width() > 0.0 and ext.height() > 0.0:
        px_w = ext.width() / float(w)
        px_h = ext.height() / float(h)
        u = (pt.x() - ext.xMinimum()) / px_w - 0.5
        v = (ext.yMaximum() - pt.y()) / px_h - 0.5
        c0 = max(0, min(w - 1, math.floor(u)))
        c1 = max(0, min(w - 1, c0 + 1))
        r0 = max(0, min(h - 1, math.floor(v)))
        r1 = max(0, min(h - 1, r0 + 1))
        tx = max(0.0, min(1.0, u - c0)) if c1 != c0 else 0.0
        ty = max(0.0, min(1.0, v - r0)) if r1 != r0 else 0.0

        def _pix(col: int, row: int) -> Optional[float]:
            key = (col, row)
            if key not in cache:
                cx = ext.xMinimum() + (col + 0.5) * px_w
                cy = ext.yMaximum() - (row + 0.5) * px_h
                cache[key] = _read_single(QgsPointXY(cx, cy))
            return cache[key]

        corners = [
            (_pix(c0, r0), (1.0 - tx) * (1.0 - ty)),
            (_pix(c1, r0), tx * (1.0 - ty)),
            (_pix(c0, r1), (1.0 - tx) * ty),
            (_pix(c1, r1), tx * ty),
        ]
        w_sum = 0.0
        v_sum = 0.0
        for c_val, wt in corners:
            if c_val is not None and wt > 0.0:
                v_sum += c_val * wt
                w_sum += wt
        if w_sum > 1e-9:
            return v_sum / w_sum

    return _read_single(pt)


def _compute_slope_series(terrain_pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Düzgünleştirilmiş merkezî sonlu farklarla (%) eğim serisi üretir."""
    n = len(terrain_pts)
    if n < 2:
        return [(terrain_pts[0][0], 0.0)] if n == 1 else []
    slope_pts: List[Tuple[float, float]] = []
    for i in range(n):
        dist_i, z_i = terrain_pts[i]
        # Prefer >= 0.5m symmetric span so dense contour vertices never cause slope spikes
        li = i
        while li > 0 and (dist_i - terrain_pts[li][0]) < 0.5:
            li -= 1
        ri = i
        while ri < n - 1 and (terrain_pts[ri][0] - dist_i) < 0.5:
            ri += 1
        if ri == li:
            slope_pts.append((dist_i, 0.0))
            continue
        ds = terrain_pts[ri][0] - terrain_pts[li][0]
        if ds <= 1e-4:
            slope_pts.append((dist_i, 0.0))
        else:
            slp = abs(terrain_pts[ri][1] - terrain_pts[li][1]) / ds * 100.0
            slope_pts.append((dist_i, round(slp, 2)))
    return slope_pts


def sample_profile_from_dem(
    pt_a: QgsPointXY,
    pt_b: QgsPointXY,
    dem_layer: QgsRasterLayer,
    slope_layer: Optional[QgsRasterLayer] = None,
    step_meters: float = 2.0,
    project_crs: Optional[QgsCoordinateReferenceSystem] = None,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Sayısal Yükseklik Modeli (DEM) rasterından A-B kesiti boyunca gerçek metrik kot ve eğim örnekler."""
    if not dem_layer or not dem_layer.isValid():
        return [], []

    frame = _MetricFrame(pt_a, pt_b, project_crs)
    total_len = frame.total_len
    if total_len < 0.5:
        return [], []

    num_samples = max(2, int(math.ceil(total_len / max(0.5, step_meters))) + 1)
    actual_step = total_len / float(num_samples - 1)

    dem_crs = dem_layer.crs()
    dem_cache: dict = {}
    slope_cache: dict = {}
    has_slope_layer = bool(slope_layer and slope_layer.isValid())
    sl_crs = slope_layer.crs() if has_slope_layer else None

    dists: List[float] = []
    raw_elevs: List[Optional[float]] = []
    raw_slopes: List[Optional[float]] = []

    for i in range(num_samples):
        cur_dist = i * actual_step
        map_pt_m = frame.point_at_s(cur_dist)
        dem_pt = frame.point_from_metric(map_pt_m, dem_crs)
        elev = _sample_raster_bilinear(dem_layer, dem_pt, dem_cache, band=1, min_valid=-1000.0, max_valid=100000.0)
        dists.append(cur_dist)
        raw_elevs.append(elev)

        if has_slope_layer:
            sl_pt = frame.point_from_metric(map_pt_m, sl_crs)
            sl_val = _sample_raster_bilinear(slope_layer, sl_pt, slope_cache, band=1, min_valid=0.0, max_valid=1000.0)
            raw_slopes.append(sl_val)

    # Gap-fill leading, interior, and trailing NODATA cells; abort only if zero valid DEM samples exist
    valid_indices = [idx for idx, val in enumerate(raw_elevs) if val is not None]
    if not valid_indices:
        return [], []

    first_valid = valid_indices[0]
    for idx in range(first_valid):
        raw_elevs[idx] = raw_elevs[first_valid]
    last_valid = valid_indices[-1]
    for idx in range(last_valid + 1, num_samples):
        raw_elevs[idx] = raw_elevs[last_valid]
    for k_idx in range(len(valid_indices) - 1):
        i0 = valid_indices[k_idx]
        i1 = valid_indices[k_idx + 1]
        if i1 - i0 > 1:
            z0 = raw_elevs[i0]
            z1 = raw_elevs[i1]
            span = float(dists[i1] - dists[i0]) or 1.0
            for idx in range(i0 + 1, i1):
                frac = (dists[idx] - dists[i0]) / span
                raw_elevs[idx] = z0 + frac * (z1 - z0)

    terrain_pts = [(round(dists[idx], 2), round(float(raw_elevs[idx]), 2)) for idx in range(num_samples)]

    slope_pts: List[Tuple[float, float]] = []
    if has_slope_layer:
        sl_valid = [idx for idx, val in enumerate(raw_slopes) if val is not None]
        if sl_valid:
            for idx in range(sl_valid[0]):
                raw_slopes[idx] = raw_slopes[sl_valid[0]]
            for idx in range(sl_valid[-1] + 1, num_samples):
                raw_slopes[idx] = raw_slopes[sl_valid[-1]]
            for k_idx in range(len(sl_valid) - 1):
                i0 = sl_valid[k_idx]
                i1 = sl_valid[k_idx + 1]
                if i1 - i0 > 1:
                    s0 = raw_slopes[i0]
                    s1 = raw_slopes[i1]
                    span = float(dists[i1] - dists[i0]) or 1.0
                    for idx in range(i0 + 1, i1):
                        frac = (dists[idx] - dists[i0]) / span
                        raw_slopes[idx] = s0 + frac * (s1 - s0)
            slope_pts = [(round(dists[idx], 2), round(float(raw_slopes[idx]), 2)) for idx in range(num_samples)]

    if not slope_pts:
        slope_pts = _compute_slope_series(terrain_pts)

    return terrain_pts, slope_pts


# -----------------------------------------------------------------------------
# 2. EŞYÜKSELTİ EĞRİLERİ (VEKTÖR İZOİPS) ÖRNEKLEME MOTORU (PCHIP ENTERPOLASYON)
# -----------------------------------------------------------------------------

def _dedupe_crossings(pts: List[Tuple[float, float]], same_z_tol: float = 0.25) -> List[Tuple[float, float]]:
    """Sıralı kesişimlerde yalnızca aynı kottaki yakın düğümleri tekilleştirir; farklı kotlu dik yamaçları korur."""
    if not pts:
        return []
    out = [pts[0]]
    for d_m, z_v in pts[1:]:
        prev_d, prev_z = out[-1]
        if abs(d_m - prev_d) <= same_z_tol and abs(z_v - prev_z) < 1e-3:
            continue
        # Ensure strictly increasing X for PCHIP when two different-elevation lines overlap numerically
        if d_m <= prev_d + 1e-4:
            d_m = prev_d + 0.01
        out.append((d_m, z_v))
    return out


def sample_profile_from_contours(
    pt_a: QgsPointXY,
    pt_b: QgsPointXY,
    contour_layer: QgsVectorLayer,
    elev_field: Optional[str] = "kot",
    step_meters: float = 2.0,
    project_crs: Optional[QgsCoordinateReferenceSystem] = None,
    out_crossings: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Eşyükselti eğrileri vektör katmanını genişletilmiş ışınla kesiştirip PCHIP ile pürüzsüz profil üretir."""
    if not contour_layer or not contour_layer.isValid():
        if out_crossings is not None:
            out_crossings.clear()
        return [], []

    frame = _MetricFrame(pt_a, pt_b, project_crs)
    total_len = frame.total_len
    if total_len < 0.5:
        if out_crossings is not None:
            out_crossings.clear()
        return [], []

    # Resolve elevation field if missing, ambiguous, or an ID column (never plot FID as elevation!)
    id_blocklist = {"fid", "gid", "ogc_fid", "objectid", "oid", "id", "uid", "globalid"}
    if not elev_field or _norm_tr_ascii(elev_field) in id_blocklist:
        elev_field = detect_elevation_field(contour_layer)
    elif elev_field != GEOM_Z_FIELD:
        fnames = [f.name() for f in contour_layer.fields()]
        if elev_field not in fnames:
            ef_n = _norm_tr_ascii(elev_field)
            matched = next((fn for fn in fnames if _norm_tr_ascii(fn) == ef_n), None)
            elev_field = matched or detect_elevation_field(contour_layer)

    if elev_field is None:
        if out_crossings is not None:
            out_crossings.clear()
        return [], []

    vec_crs = contour_layer.crs()
    xform_to_vec = frame.metric_to_layer(vec_crs)
    xform_back = frame.layer_to_metric(vec_crs)

    # Build densified extended search ray beyond A (-ext) and B (+ext) to catch outer bounding contours
    ext_m = max(300.0, total_len * 0.75)
    ray_pts_m = []
    num_seg = 24
    for i in range(num_seg + 1):
        s_val = -ext_m + (total_len + 2.0 * ext_m) * (i / float(num_seg))
        ray_pts_m.append(frame.point_at_s(s_val))
    ray_geom_m = QgsGeometry.fromPolylineXY(ray_pts_m)

    if xform_to_vec is not None:
        ray_geom_vec = QgsGeometry(ray_geom_m)
        ray_geom_vec.transform(xform_to_vec)
    else:
        ray_geom_vec = ray_geom_m

    perp_tol = max(1.0, total_len * 0.01)
    all_crossings: List[Tuple[float, float]] = []

    req = QgsFeatureRequest().setFilterRect(ray_geom_vec.boundingBox())
    for feat in contour_layer.getFeatures(req):
        geom = feat.geometry()
        if not geom or geom.isEmpty():
            continue
        if geom.intersects(ray_geom_vec):
            # Bind intersection geometry to a variable so PyQGIS keeps ownership during vertex iteration
            inter = geom.intersection(ray_geom_vec)
            if not inter or inter.isEmpty():
                continue

            pts_vec = [QgsPointXY(v) for v in inter.vertices()]
            for p_vec in pts_vec:
                elev_val = _extract_feature_elevation(feat, geom, elev_field, sample_pt_layer=p_vec)
                if elev_val is None:
                    continue
                map_p = xform_back.transform(p_vec) if xform_back else p_vec
                s_m, perp_m = frame.project_point_m(map_p)
                if abs(perp_m) <= perp_tol and (-ext_m - 1.0) <= s_m <= (total_len + ext_m + 1.0):
                    all_crossings.append((s_m, elev_val))

    all_crossings.sort(key=lambda item: (item[0], item[1]))
    all_crossings = _dedupe_crossings(all_crossings, same_z_tol=0.25)

    inside_raw: List[Tuple[float, float]] = []
    left_outer: List[Tuple[float, float]] = []
    right_outer: List[Tuple[float, float]] = []
    for s_m, z_v in all_crossings:
        if -0.1 <= s_m <= total_len + 0.1:
            clamped = round(max(0.0, min(total_len, s_m)), 2)
            inside_raw.append((clamped, round(z_v, 3)))
        elif s_m < -0.1:
            left_outer.append((round(s_m, 2), round(z_v, 3)))
        else:
            right_outer.append((round(s_m, 2), round(z_v, 3)))

    inside_pts = _dedupe_crossings(inside_raw, same_z_tol=0.25)

    if out_crossings is not None:
        out_crossings.clear()
        out_crossings.extend(inside_pts)

    # Assemble interpolation anchors using bracketed outer crossings when available
    anchors: List[Tuple[float, float]] = []
    if left_outer:
        anchors.append(left_outer[-1])
    anchors.extend(inside_pts)
    if right_outer:
        anchors.append(right_outer[0])

    if not anchors:
        # Spatial nearest-contour fallback if extended ray had zero intersections
        search_box_m = ray_geom_m.boundingBox()
        search_box_m.grow(max(200.0, total_len))
        search_box_vec = frame.rect_to_layer(search_box_m, vec_crs) or contour_layer.extent()
        sec_geom_vec = QgsGeometry.fromPolylineXY([frame.point_at_s(0.0), frame.point_at_s(total_len)])
        if xform_to_vec is not None:
            sec_geom_vec.transform(xform_to_vec)
        best_dist = float("inf")
        fallback_elev = None
        for f in contour_layer.getFeatures(QgsFeatureRequest().setFilterRect(search_box_vec)):
            fg = f.geometry()
            if not fg or fg.isEmpty():
                continue
            d_near = fg.distance(sec_geom_vec)
            if d_near < best_dist:
                ev = _extract_feature_elevation(f, fg, elev_field)
                if ev is not None:
                    best_dist = d_near
                    fallback_elev = ev
        if fallback_elev is None:
            return [], []
        anchors = [(0.0, round(fallback_elev, 3)), (round(total_len, 2), round(fallback_elev, 3))]

    # Bounded linear boundary extrapolation only if dataset was clipped before outer contour
    dz_steps = [
        abs(anchors[idx + 1][1] - anchors[idx][1])
        for idx in range(len(anchors) - 1)
        if abs(anchors[idx + 1][1] - anchors[idx][1]) > 0.05
    ]
    contour_step = min(dz_steps) if dz_steps else 10.0

    if anchors[0][0] > 0.05:
        if len(anchors) >= 2:
            ds0 = anchors[1][0] - anchors[0][0]
            slope0 = (anchors[1][1] - anchors[0][1]) / ds0 if abs(ds0) > 1e-4 else 0.0
            delta0 = max(-0.85 * contour_step, min(0.85 * contour_step, -slope0 * anchors[0][0]))
            z_start = round(anchors[0][1] + delta0, 3)
        else:
            z_start = anchors[0][1]
        anchors.insert(0, (0.0, z_start))

    if anchors[-1][0] < total_len - 0.05:
        if len(anchors) >= 2:
            dse = anchors[-1][0] - anchors[-2][0]
            slopee = (anchors[-1][1] - anchors[-2][1]) / dse if abs(dse) > 1e-4 else 0.0
            deltae = max(-0.85 * contour_step, min(0.85 * contour_step, slopee * (total_len - anchors[-1][0])))
            z_end = round(anchors[-1][1] + deltae, 3)
        else:
            z_end = anchors[-1][1]
        anchors.append((round(total_len, 2), z_end))

    # Build regular grid merged with exact interior crossing positions
    num_eval = max(2, int(math.ceil(total_len / max(0.5, step_meters))) + 1)
    eval_step = total_len / float(num_eval - 1)
    eval_raw = [round(i * eval_step, 3) for i in range(num_eval)]
    for cx, _ in inside_pts:
        eval_raw.append(round(cx, 3))
    eval_raw.sort()
    eval_x: List[float] = []
    for xv in eval_raw:
        if not eval_x or abs(xv - eval_x[-1]) > 1e-3:
            eval_x.append(xv)

    terrain_pts = pchip_interpolate_series(anchors, eval_x)
    slope_pts = _compute_slope_series(terrain_pts)
    return terrain_pts, slope_pts


# -----------------------------------------------------------------------------
# 3. MASTER KOMBİNE PROFİL ÖRNEKLEYİCİ
# -----------------------------------------------------------------------------

def _extract_feature_floors(feat, primary_field: Optional[str]) -> int:
    """Bina katmanından güvenilir şekilde kat adedi çeker."""
    fnames = feat.fields().names()
    if primary_field and primary_field in fnames:
        parsed = parse_floor_count(feat[primary_field])
        if parsed is not None:
            return parsed

    for fn_cand in (
        "zeminustukatsayisi",
        "kat_sayisi",
        "katsayisi",
        "ortalama_kat",
        "kat",
        "kat_adedi",
        "katadedi",
        "floors",
        "num_floors",
        "building_levels",
        "height",
        "yukseklik",
    ):
        for fn in fnames:
            if _norm_tr_ascii(fn) == fn_cand:
                parsed = parse_floor_count(feat[fn])
                if parsed is not None:
                    return parsed
    return 3


def _extract_feature_label(feat, lang: Optional[str] = None) -> str:
    """Read optional building usage or name from feature attributes."""
    fnames = feat.fields().names()
    for cand in ("arazi_kullanim_tanimi", "kullanim", "fonksiyon", "ad", "isim", "name", "tucbs_sinifi", "use", "building"):
        for fn in fnames:
            if _norm_tr_ascii(fn) == cand:
                v = feat[fn]
                if v not in (None, "") and v != NULL:
                    txt = str(v).strip()
                    if txt and txt.upper() not in ("NULL", "NONE"):
                        return txt[:18]
    return tr_text("default_bldg_label", lang)


def _densified_metric_line(frame: "_MetricFrame", s0: float, s1: float, segments: int = 16) -> QgsGeometry:
    """Metrik eksen boyunca (s0..s1) eğriselliği koruyan yoğunlaştırılmış çizgi geometrisi üretir."""
    pts = [frame.point_at_s(s0 + (s1 - s0) * (i / float(segments))) for i in range(segments + 1)]
    return QgsGeometry.fromPolylineXY(pts)


def sample_profile_from_polyline(
    points: List[QgsPointXY],
    title: Optional[str] = None,
    source_mode: str = "auto",  # "auto", "dem", "contours", "dem_slope", "preset"
    step_meters: float = 2.0,
    vertical_exaggeration: float = 1.0,
    dem_layer: Optional[QgsRasterLayer] = None,
    slope_layer: Optional[QgsRasterLayer] = None,
    contour_layer: Optional[QgsVectorLayer] = None,
    contour_elev_field: Optional[str] = None,
    building_layer: Optional[QgsVectorLayer] = None,
    building_floors_field: Optional[str] = None,
    road_layer: Optional[QgsVectorLayer] = None,
    look_mode: str = "auto",  # "auto", "left", "right", "both", "cut_only"
    look_depth: float = 25.0,
    auto_detect_layers: bool = True,
    include_placeholder_trees: bool = False,
    language: Optional[str] = None,
    project_crs: Optional[QgsCoordinateReferenceSystem] = None,
) -> UrbanProfile:
    """Kırıklı (çok noktalı A-B-C...) veya 2 noktalı (A-B) kesit çizgisi boyunca topografya, binalar ve yolları örnekler."""
    use_lang = normalize_lang(language or get_language())
    if title is None:
        title = tr_text("default_profile_title", use_lang)

    # 1. Ardışık mükerrer noktaları filtrele ve en az 2 geçerli nokta garanti et
    pts_clean: List[QgsPointXY] = []
    for p in (points or []):
        if not pts_clean or math.hypot(p.x() - pts_clean[-1].x(), p.y() - pts_clean[-1].y()) > 1e-4:
            pts_clean.append(QgsPointXY(p.x(), p.y()))
    if len(pts_clean) < 2:
        if len(pts_clean) == 1:
            pts_clean.append(QgsPointXY(pts_clean[0].x() + 500.0, pts_clean[0].y()))
        else:
            pts_clean = [QgsPointXY(0.0, 0.0), QgsPointXY(500.0, 0.0)]

    # 2. Segment metrik çerçeveleri ve kümülatif mesafe zinciri (Stationing / Chainage)
    num_segs = len(pts_clean) - 1
    seg_frames = []
    cum_stations: List[float] = [0.0]
    total_len = 0.0
    for i in range(num_segs):
        p0 = pts_clean[i]
        p1 = pts_clean[i + 1]
        fr = _MetricFrame(p0, p1, project_crs)
        seg_l = max(0.5, fr.total_len)
        s_start = total_len
        s_end = total_len + seg_l
        total_len = s_end
        seg_frames.append((p0, p1, fr, seg_l, s_start, s_end))
        cum_stations.append(round(total_len, 2))

    # Otomatik katman tespiti (sadece UI dışından/programatik çağrıda istenirse)
    if auto_detect_layers:
        if source_mode in ("auto", "dem", "dem_slope") and dem_layer is None:
            dem_layer = find_dem_raster_layer()
        if source_mode in ("auto", "dem_slope") and slope_layer is None:
            slope_layer = find_slope_raster_layer()
        if source_mode in ("auto", "contours") and contour_layer is None:
            contour_layer = find_contour_vector_layer()
        if building_layer is None:
            building_layer = find_building_polygon_layer()
        if road_layer is None:
            road_layer = find_road_layer()

    if contour_layer and not contour_elev_field:
        contour_elev_field = detect_elevation_field(contour_layer)
    if building_layer and not building_floors_field:
        building_floors_field = detect_building_floors_field(building_layer)

    # 3. Zemin ve Eğim Profili Örnekleme (Tüm Kırık Segmentleri Üzerinde)
    terrain_pts: List[Tuple[float, float]] = []
    slope_pts: List[Tuple[float, float]] = []
    contour_crossings: List[Tuple[float, float]] = []
    source_name = tr_text("preset_source_fallback", use_lang)
    actual_source_type = "preset"

    has_valid_dem = bool(dem_layer and dem_layer.isValid())
    has_valid_cnt = bool(contour_layer and contour_layer.isValid())
    use_contours = (
        source_mode == "contours"
        or (source_mode in ("auto", "dem", "dem_slope") and has_valid_cnt and not has_valid_dem)
    )
    use_dem = (
        source_mode in ("dem", "dem_slope")
        or (source_mode == "auto" and has_valid_dem)
    )

    eff_slope_layer = (
        slope_layer
        if (source_mode in ("dem_slope", "auto") and slope_layer and slope_layer.isValid())
        else None
    )

    if use_contours and has_valid_cnt:
        all_crossings: List[Tuple[float, float]] = []
        for i, (p0, p1, fr, seg_l, s_start, s_end) in enumerate(seg_frames):
            seg_crossings: List[Tuple[float, float]] = []
            seg_terrain, _ = sample_profile_from_contours(
                pt_a=p0,
                pt_b=p1,
                contour_layer=contour_layer,
                elev_field=contour_elev_field,
                step_meters=step_meters,
                project_crs=fr.source_crs,
                out_crossings=seg_crossings,
            )
            for cx, cz in seg_crossings:
                all_crossings.append((round(s_start + cx, 2), cz))
            for tx, tz in seg_terrain:
                gx = round(s_start + tx, 2)
                if not terrain_pts or gx > terrain_pts[-1][0] + 0.01:
                    terrain_pts.append((gx, tz))

        contour_crossings = _dedupe_crossings(all_crossings, same_z_tol=0.25)
        if not terrain_pts and contour_crossings:
            eval_x = [round(i * (total_len / 100.0), 2) for i in range(101)]
            terrain_pts = pchip_interpolate_series(contour_crossings, eval_x)
        slope_pts = _compute_slope_series(terrain_pts)

        fld_display = (
            tr_text("item_geom_z", use_lang)
            if contour_elev_field == GEOM_Z_FIELD
            else (contour_elev_field or tr_text("item_none", use_lang))
        )
        source_name = tr_text(
            "contours_source_fmt",
            use_lang,
            name=contour_layer.name(),
            field=fld_display,
            cnt=len(contour_crossings),
        )
        actual_source_type = "contours"

    elif use_dem and has_valid_dem:
        for i, (p0, p1, fr, seg_l, s_start, s_end) in enumerate(seg_frames):
            seg_terrain, _ = sample_profile_from_dem(
                pt_a=p0,
                pt_b=p1,
                dem_layer=dem_layer,
                slope_layer=eff_slope_layer,
                step_meters=step_meters,
                project_crs=fr.source_crs,
            )
            for tx, tz in seg_terrain:
                gx = round(s_start + tx, 2)
                if not terrain_pts or gx > terrain_pts[-1][0] + 0.01:
                    terrain_pts.append((gx, tz))

        slope_pts = _compute_slope_series(terrain_pts)
        if eff_slope_layer:
            source_name = tr_text(
                "dem_slope_source_fmt", use_lang, dem=dem_layer.name(), slope=eff_slope_layer.name()
            )
        else:
            source_name = tr_text("dem_source_fmt", use_lang, name=dem_layer.name())
        actual_source_type = "dem_slope" if eff_slope_layer else "dem"

    else:
        num_s = max(30, int(total_len / max(1.0, step_meters)))
        dx_m = total_len / float(num_s - 1)
        for i in range(num_s):
            x = i * dx_m
            t = x / total_len
            z = 120.0 + 35.0 * math.sin(t * math.pi * 1.5) + 10.0 * math.cos(t * 4.0)
            terrain_pts.append((round(x, 2), round(z, 2)))
        slope_pts = _compute_slope_series(terrain_pts)
        source_name = tr_text("preset_source_fallback", use_lang)
        actual_source_type = "preset"

    if actual_source_type != "preset" and not terrain_pts:
        terrain_pts = [(0.0, 0.0), (round(total_len, 2), 0.0)]
        slope_pts = [(0.0, 0.0), (round(total_len, 2), 0.0)]

    # 4. Kırıklı Kesit Köşe / Dönüş Noktaları (Turn points: A, B, C, D...)
    turn_pts: List[Tuple[float, str, float]] = []
    for k, st in enumerate(cum_stations):
        lbl = chr(65 + k) if k < 26 else f"P{k + 1}"
        # Z kotunu terrain_points'ten enterpole et
        z_k = terrain_pts[-1][1] if terrain_pts else 100.0
        for idx in range(len(terrain_pts) - 1):
            x0, z0 = terrain_pts[idx]
            x1, z1 = terrain_pts[idx + 1]
            if x0 <= st <= x1:
                t = (st - x0) / max(0.001, (x1 - x0))
                z_k = z0 + t * (z1 - z0)
                break
        turn_pts.append((round(st, 2), lbl, round(z_k, 2)))

    resolved_look_dir = look_mode
    prof = UrbanProfile(
        title=title,
        scale_label="1/1000",
        total_length=total_len,
        terrain_points=terrain_pts,
        slope_points=slope_pts,
        sky_theme="sunset",
        earth_style="soil_hatch",
        vertical_exaggeration=vertical_exaggeration,
        source_layer_name=source_name,
        source_type=actual_source_type,
        look_direction=resolved_look_dir,
        look_depth=look_depth,
        contour_crossings=contour_crossings,
        turn_points=turn_pts,
        language=use_lang,
    )

    # 5. Binaları Kesiştir & Bakış Yönü Silüetini Çıkar (Tüm Segmentler Üzerinde)
    if building_layer and building_layer.isValid():
        b_crs = building_layer.crs()
        cut_feat_ids = set()
        sil_feat_ids = set()

        for (p0, p1, fr, seg_l, s_start, s_end) in seg_frames:
            xform_bldg = fr.metric_to_layer(b_crs)
            xform_back = fr.layer_to_metric(b_crs)
            sec_geom_m = _densified_metric_line(fr, 0.0, seg_l, segments=16)
            sec_geom_bldg = QgsGeometry(sec_geom_m)
            if xform_bldg is not None:
                sec_geom_bldg.transform(xform_bldg)

            # A) Doğrudan Kesilen Binalar
            req_cut = QgsFeatureRequest().setFilterRect(sec_geom_bldg.boundingBox())
            for feat in building_layer.getFeatures(req_cut):
                if feat.id() in cut_feat_ids:
                    continue
                geom = feat.geometry()
                if not geom or geom.isEmpty() or not geom.intersects(sec_geom_bldg):
                    continue
                inter = geom.intersection(sec_geom_bldg)
                if inter.isEmpty():
                    continue
                floors = _extract_feature_floors(feat, building_floors_field)
                b_lbl = _extract_feature_label(feat, use_lang)

                for part in inter.asGeometryCollection():
                    pts_p = [
                        xform_back.transform(QgsPointXY(v)) if xform_back else QgsPointXY(v)
                        for v in part.vertices()
                    ]
                    if not pts_p:
                        continue
                    ts = [fr.project_point_m(pt)[0] for pt in pts_p]
                    b_start = max(0.0, min(ts))
                    b_end = min(seg_l, max(ts))
                    if b_end - b_start < 0.8:
                        continue
                    g_start = s_start + b_start
                    g_end = s_start + b_end
                    b_mid = (g_start + g_end) / 2.0
                    z_s = prof.get_elevation_at(g_start)
                    z_m = prof.get_elevation_at(b_mid)
                    z_e = prof.get_elevation_at(g_end)
                    prof.add_building(BuildingMass(
                        start_dist=g_start,
                        end_dist=g_end,
                        ground_elevation=z_m,
                        ground_min_elevation=min(z_s, z_m, z_e),
                        floors=floors,
                        label=b_lbl,
                        is_cut=True,
                        depth_dist=0.0,
                    ))
                    cut_feat_ids.add(feat.id())

            # B) Bakış Yönü Silüeti Koridoru
            if look_depth > 0.5 and look_mode != "cut_only":
                sides = [1.0] if look_mode in ("left", "auto") else [-1.0] if look_mode == "right" else [1.0, -1.0]
                pa_m = fr.pt_a_m
                pb_m = QgsPointXY(pa_m.x() + fr.ux * seg_l, pa_m.y() + fr.uy * seg_l)
                corridor_rings = []
                for sgn in sides:
                    pa_e = QgsPointXY(pa_m.x() + sgn * fr.nx * look_depth, pa_m.y() + sgn * fr.ny * look_depth)
                    pb_e = QgsPointXY(pb_m.x() + sgn * fr.nx * look_depth, pb_m.y() + sgn * fr.ny * look_depth)
                    corridor_rings.append([pa_m, pb_m, pb_e, pa_e, pa_m])

                for ring in corridor_rings:
                    c_geom_m = QgsGeometry.fromPolygonXY([ring])
                    c_geom_b = QgsGeometry(c_geom_m)
                    if xform_bldg is not None:
                        c_geom_b.transform(xform_bldg)

                    req_sil = QgsFeatureRequest().setFilterRect(c_geom_b.boundingBox())
                    for feat in building_layer.getFeatures(req_sil):
                        if feat.id() in cut_feat_ids or feat.id() in sil_feat_ids:
                            continue
                        geom = feat.geometry()
                        if not geom or geom.isEmpty() or not geom.intersects(c_geom_b):
                            continue
                        clip = geom.intersection(c_geom_b)
                        if clip.isEmpty():
                            continue
                        floors = _extract_feature_floors(feat, building_floors_field)
                        b_lbl = _extract_feature_label(feat, use_lang)

                        for part in clip.asGeometryCollection():
                            pts_p = [
                                xform_back.transform(QgsPointXY(v)) if xform_back else QgsPointXY(v)
                                for v in part.vertices()
                            ]
                            if not pts_p:
                                continue
                            proj_res = [fr.project_point_m(pt) for pt in pts_p]
                            ts = [r[0] for r in proj_res]
                            ss = [abs(r[1]) for r in proj_res]
                            b_start = max(0.0, min(ts))
                            b_end = min(seg_l, max(ts))
                            if b_end - b_start < 1.0:
                                continue
                            depth_d = min(ss) if ss else look_depth * 0.5
                            g_start = s_start + b_start
                            g_end = s_start + b_end
                            b_mid = (g_start + g_end) / 2.0
                            z_s = prof.get_elevation_at(g_start)
                            z_m = prof.get_elevation_at(b_mid)
                            z_e = prof.get_elevation_at(g_end)
                            prof.add_building(BuildingMass(
                                start_dist=g_start,
                                end_dist=g_end,
                                ground_elevation=z_m,
                                ground_min_elevation=min(z_s, z_m, z_e),
                                floors=floors,
                                label=b_lbl,
                                facade_color="#e2e8f0",
                                outline_color="#64748b",
                                is_cut=False,
                                depth_dist=depth_d,
                            ))
                            sil_feat_ids.add(feat.id())

    elif actual_source_type == "preset":
        step_bldg = total_len / 7.0
        for b_idx in range(1, 6):
            b_center = b_idx * step_bldg
            b_w = 20.0
            fl = 3 if b_idx % 2 == 0 else 4
            prof.add_building(BuildingMass(
                start_dist=b_center - b_w / 2,
                end_dist=b_center + b_w / 2,
                ground_elevation=prof.get_elevation_at(b_center),
                floors=fl,
                label=tr_text("default_bldg_label", use_lang),
            ))

    if prof.buildings and prof.total_length > 800.0:
        prof.cluster_buildings(
            max_gap=max(16.0, prof.total_length / 140.0),
            min_width=max(22.0, prof.total_length / 100.0),
        )

    # 6. Yolları Kesiştir (Tüm Segmentler Üzerinde)
    if road_layer and road_layer.isValid():
        r_crs = road_layer.crs()
        road_feat_ids = set()

        for (p0, p1, fr, seg_l, s_start, s_end) in seg_frames:
            xform_road = fr.metric_to_layer(r_crs)
            xform_r_back = fr.layer_to_metric(r_crs)
            sec_geom_road = QgsGeometry(_densified_metric_line(fr, 0.0, seg_l, segments=16))
            if xform_road is not None:
                sec_geom_road.transform(xform_road)

            req = QgsFeatureRequest().setFilterRect(sec_geom_road.boundingBox())
            for feat in road_layer.getFeatures(req):
                if feat.id() in road_feat_ids:
                    continue
                geom = feat.geometry()
                if not geom or geom.isEmpty() or not geom.intersects(sec_geom_road):
                    continue
                inter = geom.intersection(sec_geom_road)
                if inter.isEmpty():
                    continue
                pts_r = [
                    xform_r_back.transform(QgsPointXY(v)) if xform_r_back else QgsPointXY(v)
                    for v in inter.vertices()
                ]
                if not pts_r:
                    continue
                ts_r = [fr.project_point_m(pt)[0] for pt in pts_r]
                d_road_loc = max(0.0, min(seg_l, sum(ts_r) / len(ts_r)))
                d_road_glob = s_start + d_road_loc

                r_name = tr_text("default_road_name", use_lang)
                field_names = [f.name() for f in feat.fields()]
                for cand_fn in ("ad", "isim", "name", "yol_adi", "cadde_sokak", "yol_tanimi", "tanim", "tip", "layer"):
                    found = False
                    for fn in field_names:
                        if cand_fn == _norm_tr_ascii(fn):
                            val = feat[fn]
                            if val not in (None, "") and val != NULL:
                                r_name = str(val).strip()
                                found = True
                                break
                    if found:
                        break

                r_width = 12.0
                for w_cand in ("genislik", "width", "kirmizi_cizgi", "yol_genisligi"):
                    found_w = False
                    for fn in field_names:
                        if w_cand == _norm_tr_ascii(fn):
                            w_val = _parse_elevation_value(feat[fn])
                            if w_val is not None and 3.0 <= w_val <= 60.0:
                                r_width = w_val
                                found_w = True
                                break
                    if found_w:
                        break

                prof.add_road(RoadIncision(
                    center_dist=d_road_glob,
                    width=r_width,
                    elevation=prof.get_elevation_at(d_road_glob),
                    name=r_name,
                ))
                road_feat_ids.add(feat.id())

    # 7. Ağaç ve Botanik Silüet Kümeleri (Ön Plan + Arka Plan Silik Ağaçlar)
    has_real_bldg = bool(building_layer and building_layer.isValid())
    has_real_road = bool(road_layer and road_layer.isValid())
    if include_placeholder_trees or (actual_source_type == "preset" and not has_real_bldg and not has_real_road):
        veg_spacing = total_len / 10.0
        for v_idx in range(1, 10):
            vx = v_idx * veg_spacing + (v_idx % 2 * 8 - 4)
            is_bg = (v_idx % 2 == 0)
            if not any(abs(vx - b.center_dist) < b.width / 2 + 4 for b in prof.buildings if getattr(b, "is_cut", True)):
                prof.add_vegetation(VegetationCluster(
                    center_dist=vx,
                    ground_elevation=prof.get_elevation_at(vx),
                    width=18.0 if is_bg else 14.0,
                    tree_count=4 if is_bg else 3,
                    is_background=is_bg,
                    depth_dist=18.0 if is_bg else 0.0,
                ))

    return prof


def sample_profile_between_points(
    pt_a: QgsPointXY,
    pt_b: QgsPointXY,
    title: Optional[str] = None,
    source_mode: str = "auto",  # "auto", "dem", "contours", "dem_slope", "preset"
    step_meters: float = 2.0,
    vertical_exaggeration: float = 1.0,
    dem_layer: Optional[QgsRasterLayer] = None,
    slope_layer: Optional[QgsRasterLayer] = None,
    contour_layer: Optional[QgsVectorLayer] = None,
    contour_elev_field: Optional[str] = None,
    building_layer: Optional[QgsVectorLayer] = None,
    building_floors_field: Optional[str] = None,
    road_layer: Optional[QgsVectorLayer] = None,
    look_mode: str = "auto",  # "auto", "left", "right", "both", "cut_only"
    look_depth: float = 25.0,
    auto_detect_layers: bool = True,
    include_placeholder_trees: bool = False,
    language: Optional[str] = None,
    project_crs: Optional[QgsCoordinateReferenceSystem] = None,
) -> UrbanProfile:
    """İki nokta (A -> B) arasındaki kesit profilini örnekler (sample_profile_from_polyline sarmalayıcısı)."""
    return sample_profile_from_polyline(
        points=[pt_a, pt_b],
        title=title,
        source_mode=source_mode,
        step_meters=step_meters,
        vertical_exaggeration=vertical_exaggeration,
        dem_layer=dem_layer,
        slope_layer=slope_layer,
        contour_layer=contour_layer,
        contour_elev_field=contour_elev_field,
        building_layer=building_layer,
        building_floors_field=building_floors_field,
        road_layer=road_layer,
        look_mode=look_mode,
        look_depth=look_depth,
        auto_detect_layers=auto_detect_layers,
        include_placeholder_trees=include_placeholder_trees,
        language=language,
        project_crs=project_crs,
    )
