# -*- coding: utf-8 -*-
"""UrbanCrossSection — Headless QGIS Duman Testi (tests/qgis_smoke.py).

QGIS 3 (Qt5) ve QGIS 4 (Qt6) dual-runtime ortamlarında tam kapsamlı test.
"""

import os
import sys

# Platform offscreen (başsız testler için)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from qgis.core import (
    QgsApplication,
    QgsProject,
    QgsGeometry,
    QgsPointXY,
    QgsRectangle,
)


def main():
    qgs = QgsApplication([], True)
    qgs.initQgis()
    try:
        plugin_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        parent_dir = os.path.dirname(plugin_root)
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
        if plugin_root not in sys.path:
            sys.path.insert(0, plugin_root)

        # 1. Plugin Sınıfı Testi
        from urban_cross_section.plugin import UrbanCrossSectionPlugin
        plugin = UrbanCrossSectionPlugin(iface=None)
        assert plugin is not None
        plugin.initProcessing()
        assert plugin.provider is not None

        # 2. Processing Provider ve Algoritmaları
        from urban_cross_section.processing_provider.provider import UrbanCrossSectionProvider
        prov = UrbanCrossSectionProvider()
        prov.loadAlgorithms()
        alg_count = len(prov.algorithms())
        assert alg_count >= 2, f"En az 2 algoritma bekleniyordu, {alg_count} bulundu"

        # 3. Main Studio Dialog (Basic Mode + 100% English Default + Advanced + EN/TR Check)
        from urban_cross_section.ui.main_dialog import UrbanCrossSectionDialog
        from urban_cross_section.core.i18n import get_language
        dlg = UrbanCrossSectionDialog(iface=None)
        assert dlg is not None
        assert dlg.canvas is not None
        assert dlg.current_section is not None
        assert dlg.current_section.right_of_way == 15.0
        assert get_language() == "en"
        assert not dlg.is_advanced_mode
        assert dlg.prof_adv_gis_widget.isHidden()
        assert dlg.prof_insp_frame.isHidden()
        assert dlg.utility_drawer.isHidden()
        for ch in "ğüşıöçİĞÜŞÖÇ":
            assert ch not in dlg.windowTitle(), f"Turkish char leaked into EN title: {dlg.windowTitle()}"
            assert ch not in dlg.main_tabs.tabText(0)
            assert ch not in dlg.main_tabs.tabText(1)

        # Switch to Advanced Mode and verify controls expand cleanly
        dlg.set_advanced_mode(True)
        assert dlg.is_advanced_mode
        assert not dlg.prof_adv_gis_widget.isHidden()
        assert not dlg.prof_insp_frame.isHidden()

        # Switch language to TR and back to EN without changing geometry
        prev_row = dlg.current_section.right_of_way
        dlg.set_ui_language("tr")
        assert get_language() == "tr"
        assert dlg.current_section.right_of_way == prev_row
        assert "Sokak" in dlg.main_tabs.tabText(0)
        dlg.set_ui_language("en")
        assert get_language() == "en"
        assert dlg.current_section.right_of_way == prev_row
        dlg.set_advanced_mode(False)

        # Şablon değiştirme testi
        dlg.combo_presets.setCurrentIndex(0)  # 7m
        assert dlg.current_section.right_of_way == 7.0

        # Mod 2: 1/1000 Kentsel Silüet ve Topografya Kesiti Testi
        assert dlg.profile_canvas is not None
        assert dlg.current_profile is not None
        assert "A-A'" in dlg.current_profile.title
        dlg.combo_profile_presets.setCurrentIndex(1)  # B-B'
        assert "B-B'" in dlg.current_profile.title

        # Haritadan A-B örnekleme testi
        from urban_cross_section.gis.profile_sampler import (
            sample_profile_between_points,
            sample_profile_from_dem,
            sample_profile_from_contours,
            parse_floor_count,
        )
        assert parse_floor_count("Z+3") == 4
        assert parse_floor_count("4 Kat") == 4
        assert parse_floor_count("3,0") == 3
        sampled = sample_profile_between_points(
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500600.0, 4200400.0),
            title="1/1000 C-C' KESİT",
        )
        assert sampled is not None
        assert sampled.total_length > 100.0
        assert len(sampled.terrain_points) > 20
        assert len(sampled.buildings) > 0

        # Gerçek Yerel Veri Testi (DEM, Eğim ve Eşyükselti)
        from qgis.core import QgsRasterLayer, QgsVectorLayer
        dem_file = r"c:\qgis_plugin\veri\dem_yukseklik.tif"
        slope_file = r"c:\qgis_plugin\veri\egim_yuzde.tif"
        contour_file = r"c:\qgis_plugin\veri\esyukselti_egrileri.gpkg"

        if os.path.exists(dem_file):
            r_dem = QgsRasterLayer(dem_file, "dem_yukseklik")
            assert r_dem.isValid()
            QgsProject.instance().addMapLayer(r_dem)

            # DEM üzerinden örnekleme
            pt_start = QgsPointXY(560000.0, 4218000.0)
            pt_end = QgsPointXY(560700.0, 4218000.0)
            prof_dem = sample_profile_between_points(
                pt_start,
                pt_end,
                title="1/1000 DEM KESİT",
                source_mode="dem",
                dem_layer=r_dem,
            )
            assert prof_dem is not None
            assert prof_dem.total_length == 700.0
            assert prof_dem.min_elevation > 20.0
            assert prof_dem.max_elevation < 1200.0
            stats_dem = prof_dem.get_statistics()
            assert stats_dem["max_slope_pct"] > 0.0

        if os.path.exists(contour_file):
            v_cnt = QgsVectorLayer(contour_file, "esyukselti_egrileri", "ogr")
            assert v_cnt.isValid()
            QgsProject.instance().addMapLayer(v_cnt)

            prof_cnt = sample_profile_between_points(
                QgsPointXY(560000.0, 4218000.0),
                QgsPointXY(560700.0, 4218000.0),
                title="1/1000 EŞYÜKSELTİ KESİT",
                source_mode="contours",
                contour_layer=v_cnt,
                contour_elev_field="kot",
            )
            assert prof_cnt is not None
            assert len(prof_cnt.terrain_points) > 20

        # Çoklu kırıklı kesit (polyline A-B-C) testi
        from urban_cross_section.gis.profile_sampler import sample_profile_from_polyline
        poly_pts = [
            QgsPointXY(560000.0, 4218000.0),
            QgsPointXY(560300.0, 4218150.0),
            QgsPointXY(560700.0, 4218000.0),
        ]
        prof_poly = sample_profile_from_polyline(
            poly_pts,
            title="1/1000 KIRIKLI POLİGON KESİT",
            source_mode="contours" if os.path.exists(contour_file) else "synthetic",
            contour_layer=v_cnt if os.path.exists(contour_file) else None,
            contour_elev_field="kot" if os.path.exists(contour_file) else None,
        )
        assert prof_poly is not None
        assert prof_poly.turn_points is not None
        assert len(prof_poly.turn_points) == 3
        assert prof_poly.turn_points[0][1] == "A"
        assert prof_poly.turn_points[1][1] == "B"
        assert prof_poly.turn_points[2][1] == "C"
        stats_poly = prof_poly.get_statistics()
        assert stats_poly["is_polyline"] is True
        assert stats_poly["turn_count"] == 1

        # Harita aracı (SectionLineMapTool) poligon/kırık sinyalleri testi
        from qgis.gui import QgsMapCanvas
        canvas = QgsMapCanvas()
        from urban_cross_section.gis.map_tool_section import SectionLineMapTool
        tool = SectionLineMapTool(canvas)
        poly_completed_called = []
        tool.polylineCompleted.connect(lambda pts: poly_completed_called.append(pts))
        tool.add_point(QgsPointXY(100.0, 200.0))
        tool.add_point(QgsPointXY(200.0, 300.0))
        tool.add_point(QgsPointXY(300.0, 250.0))
        assert len(tool.points) == 3
        tool.complete_polyline()
        assert len(poly_completed_called) == 1
        assert len(poly_completed_called[0]) == 3

        # Yol katmanı kesişim ve KeyError güvenliği testi
        from qgis.core import QgsField, QgsFeature
        from qgis.PyQt.QtCore import QVariant
        mem_road = QgsVectorLayer("LineString?crs=epsg:32635", "test_yol", "memory")
        pr = mem_road.dataProvider()
        pr.addAttributes([QgsField("kaplama_turu", QVariant.String)])
        mem_road.updateFields()
        f_rd = QgsFeature(mem_road.fields())
        f_rd.setGeometry(QgsGeometry.fromPolylineXY([
            QgsPointXY(560300.0, 4217900.0),
            QgsPointXY(560300.0, 4218100.0),
        ]))
        f_rd["kaplama_turu"] = "Asfalt"
        pr.addFeatures([f_rd])
        assert mem_road.featureCount() == 1

        prof_road_test = sample_profile_between_points(
            QgsPointXY(560000.0, 4218000.0),
            QgsPointXY(560700.0, 4218000.0),
            title="1/1000 Yol Test",
            road_layer=mem_road,
        )
        assert prof_road_test is not None
        assert len(prof_road_test.roads) >= 1
        assert prof_road_test.roads[0].name == "Street"

        # Sokak Koridoru Bakış Yönü + Gerçek Bina Katmanı (Sahte Bina Yok) Testi
        mem_bldg = QgsVectorLayer("Polygon?crs=epsg:32635", "test_bina", "memory")
        pr_b = mem_bldg.dataProvider()
        pr_b.addAttributes([QgsField("ZEMINUSTUKATSAYISI", QVariant.String)])
        mem_bldg.updateFields()
        f_north = QgsFeature(mem_bldg.fields())
        f_north.setGeometry(QgsGeometry.fromRect(QgsRectangle(560100.0, 4218008.0, 560140.0, 4218022.0)))
        f_north["ZEMINUSTUKATSAYISI"] = "Z+3"
        f_south = QgsFeature(mem_bldg.fields())
        f_south.setGeometry(QgsGeometry.fromRect(QgsRectangle(560220.0, 4217978.0, 560255.0, 4217992.0)))
        f_south["ZEMINUSTUKATSAYISI"] = "2"
        pr_b.addFeatures([f_north, f_south])

        # Sol taraf (kuzey): sadece Z+3 (4 katlı) bina silüete girmeli, hayalî ağaç olmamalı
        prof_left = sample_profile_between_points(
            QgsPointXY(560000.0, 4218000.0),
            QgsPointXY(560350.0, 4218000.0),
            building_layer=mem_bldg,
            building_floors_field="ZEMINUSTUKATSAYISI",
            look_mode="left",
            look_depth=25.0,
            auto_detect_layers=False,
            include_placeholder_trees=False,
        )
        assert len(prof_left.buildings) == 1, f"1 sol cephe binası bekleniyordu, {len(prof_left.buildings)} bulundu"
        assert prof_left.buildings[0].floors == 4
        assert prof_left.buildings[0].is_cut is False
        assert len(prof_left.vegetation) == 0

        # Sadece kesilen modunda sokak ortasındaki çizgi hiç bina kesmez -> 0 bina (sahte kütle yok!)
        prof_cut_only = sample_profile_between_points(
            QgsPointXY(560000.0, 4218000.0),
            QgsPointXY(560350.0, 4218000.0),
            building_layer=mem_bldg,
            building_floors_field="ZEMINUSTUKATSAYISI",
            look_mode="cut_only",
            look_depth=25.0,
            auto_detect_layers=False,
            include_placeholder_trees=False,
        )
        assert len(prof_cut_only.buildings) == 0, "Sadece kesilen modda sokak ortası 0 bina döndürmelidir!"

        # Dialog Topografya Katman Yenileme Testi
        dlg._refresh_topography_layers()
        dlg.combo_exag.setCurrentIndex(1)  # 2x Abartı
        assert dlg.current_profile.vertical_exaggeration == 2.0

        # 4. SVG & 300 DPI PNG Export Tests (Street + Profile Canvas)
        tmp_dir = os.path.join(plugin_root, "tests")
        tmp_svg = os.path.join(tmp_dir, "smoke_test.svg")
        tmp_png = os.path.join(tmp_dir, "smoke_street.png")
        tmp_prof_svg = os.path.join(tmp_dir, "smoke_profile.svg")
        tmp_prof_png = os.path.join(tmp_dir, "smoke_profile.png")
        from urban_cross_section.core.svg_exporter import SvgCrossSectionExporter
        from urban_cross_section.core.profile_svg import SvgUrbanProfileExporter
        exporter = SvgCrossSectionExporter(dlg.current_section)
        exporter.save_to_file(tmp_svg)
        assert os.path.exists(tmp_svg)
        assert os.path.getsize(tmp_svg) > 500
        dlg.canvas.export_to_image(tmp_png, dpi=150)
        assert os.path.exists(tmp_png) and os.path.getsize(tmp_png) > 1000
        SvgUrbanProfileExporter(dlg.current_profile).save_to_file(tmp_prof_svg)
        assert os.path.exists(tmp_prof_svg) and os.path.getsize(tmp_prof_svg) > 500
        dlg.profile_canvas.export_to_image(tmp_prof_png, dpi=150)
        assert os.path.exists(tmp_prof_png) and os.path.getsize(tmp_prof_png) > 1000

        # 5. Perpendicular Map Section Line Tests (Single + Multipart LineString)
        from urban_cross_section.gis.cross_line_gen import add_cross_section_to_map, compute_perpendicular_line
        test_line = QgsGeometry.fromPolylineXY([
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500100.0, 4200000.0),
        ])
        feat = add_cross_section_to_map(
            road_geometry=test_line,
            right_of_way=15.0,
            label="A - A'",
            road_name="Main Avenue",
        )
        assert feat is not None
        assert feat.geometry() is not None
        assert not feat.geometry().isEmpty()
        multi_line = QgsGeometry.fromMultiPolylineXY([
            [QgsPointXY(500000.0, 4200000.0), QgsPointXY(500100.0, 4200000.0)],
            [QgsPointXY(500120.0, 4200000.0), QgsPointXY(500160.0, 4200000.0)],
        ])
        perp_multi = compute_perpendicular_line(multi_line, right_of_way=12.0)
        assert perp_multi is not None and not perp_multi.isEmpty()

        # 6. Processing Toolbox Execution Tests
        from qgis.core import QgsProcessingContext, QgsProcessingFeedback
        mem_proc_road = QgsVectorLayer("LineString?crs=epsg:32635", "proc_road", "memory")
        pr_p = mem_proc_road.dataProvider()
        pr_p.addAttributes([QgsField("width", QVariant.String)])
        mem_proc_road.updateFields()
        f_pr = QgsFeature(mem_proc_road.fields())
        f_pr.setGeometry(QgsGeometry.fromPolylineXY([
            QgsPointXY(560000.0, 4218000.0),
            QgsPointXY(560100.0, 4218000.0),
        ]))
        f_pr["width"] = "15 m"
        pr_p.addFeatures([f_pr])

        p_ctx = QgsProcessingContext()
        p_fb = QgsProcessingFeedback()
        alg_gen = QgsApplication.processingRegistry().algorithmById("urbancrosssection:generate_cross_sections")
        assert alg_gen is not None
        res_gen, ok_gen = alg_gen.run(
            {"INPUT_LAYER": mem_proc_road, "WIDTH_FIELD": "width", "DEFAULT_WIDTH": 15.0, "OUTPUT": "memory:"},
            p_ctx,
            p_fb,
        )
        assert ok_gen and res_gen.get("OUTPUT") is not None

        tmp_batch_dir = os.path.join(tmp_dir, "smoke_batch_svg")
        alg_batch = QgsApplication.processingRegistry().algorithmById("urbancrosssection:batch_export_sections")
        assert alg_batch is not None
        res_batch, ok_batch = alg_batch.run(
            {"INPUT_LAYER": mem_proc_road, "WIDTH_FIELD": "width", "OUTPUT_FOLDER": tmp_batch_dir},
            p_ctx,
            p_fb,
        )
        assert ok_batch and os.path.isdir(tmp_batch_dir)
        batch_svgs = [f for f in os.listdir(tmp_batch_dir) if f.endswith(".svg")]
        assert len(batch_svgs) == 1
        assert batch_svgs[0].endswith("_0m.svg") and not batch_svgs[0].endswith("_svg.svg"), batch_svgs

        # Batch export with omitted WIDTH_FIELD must fall back cleanly to DEFAULT_WIDTH
        import shutil
        tmp_batch_opt = os.path.join(tmp_dir, "smoke_batch_opt")
        res_bopt, ok_bopt = alg_batch.run(
            {"INPUT_LAYER": mem_proc_road, "WIDTH_FIELD": "", "DEFAULT_WIDTH": 12.0, "OUTPUT_FOLDER": tmp_batch_opt},
            p_ctx,
            p_fb,
        )
        assert ok_bopt and len([f for f in os.listdir(tmp_batch_opt) if f.endswith(".svg")]) == 1
        shutil.rmtree(tmp_batch_opt, ignore_errors=True)

        # 7. QGIS Print Layout Insertion Test
        from urban_cross_section.gis.layout_inserter import insert_section_image_to_layout
        pic_item = insert_section_image_to_layout(
            image_path=tmp_svg,
            layout_name="Test Layout",
            x_mm=10.0,
            y_mm=10.0,
            width_mm=150.0,
            height_mm=75.0,
        )
        assert pic_item is not None

        # Cleanup temporary outputs
        import shutil
        for p in (tmp_svg, tmp_png, tmp_prof_svg, tmp_prof_png):
            if os.path.exists(p):
                os.remove(p)
        if os.path.isdir(tmp_batch_dir):
            shutil.rmtree(tmp_batch_dir, ignore_errors=True)

        # 8. Regression Checks: Turkish Diacritics, Units, Outer Contours, LineStringZ, EPSG:4326/3857, MainDialog Auto-Mode
        from qgis.core import QgsCoordinateReferenceSystem
        from urban_cross_section.gis.profile_sampler import (
            GEOM_Z_FIELD,
            find_contour_vector_layer,
            detect_elevation_field,
            sample_profile_from_contours,
            sample_profile_between_points,
        )
        from urban_cross_section.gis.layer_reader import extract_selected_road_info

        reg_proj = QgsProject.instance()
        reg_proj.removeAllMapLayers()
        crs_32635 = QgsCoordinateReferenceSystem("EPSG:32635")
        reg_proj.setCrs(crs_32635)

        # 8a. Turkish contour layer + YÜKSEKLİK + string units + outer brackets + close steep contours
        cnt_tr = QgsVectorLayer("LineString?crs=epsg:32635", "Eşyükselti Eğrileri", "memory")
        pr_c = cnt_tr.dataProvider()
        pr_c.addAttributes([QgsField("YÜKSEKLİK", QVariant.String), QgsField("tip", QVariant.String)])
        cnt_tr.updateFields()
        feats_c = []
        for x_pos, z_str in [(499950.0, "100 m"), (500050.0, "110"), (500050.15, "111,0 m"), (500150.0, "120 m")]:
            fc = QgsFeature(cnt_tr.fields())
            fc.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(x_pos, 4199900.0), QgsPointXY(x_pos, 4200100.0)]))
            fc["YÜKSEKLİK"] = z_str
            fc["tip"] = "ara"
            feats_c.append(fc)
        pr_c.addFeatures(feats_c)
        cnt_tr.updateExtents()
        reg_proj.addMapLayer(cnt_tr)

        assert find_contour_vector_layer() == cnt_tr
        assert detect_elevation_field(cnt_tr) == "YÜKSEKLİK"

        crossings_chk = []
        t_pts, s_pts = sample_profile_from_contours(
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500100.0, 4200000.0),
            cnt_tr,
            elev_field=None,
            step_meters=2.0,
            project_crs=crs_32635,
            out_crossings=crossings_chk,
        )
        # Close distinct contours (0.15m apart: 110 & 111) must both survive
        assert len(crossings_chk) == 2, f"Expected 2 close distinct crossings, got {crossings_chk}"
        # Outer contours at x=499950 (100m) and x=500150 (120m) must give slope at A & B (~105..115m, never flat 110/111)
        assert 102.0 <= t_pts[0][1] <= 108.0, f"Start elevation should interpolate from outer 100m, got {t_pts[0]}"
        assert 113.0 <= t_pts[-1][1] <= 119.0, f"End elevation should interpolate toward outer 120m, got {t_pts[-1]}"
        assert len(s_pts) == len(t_pts)

        # 8b. 3D LineStringZ fallback & no-attribute layer never returning fid
        cnt_z = QgsVectorLayer("LineStringZ?crs=epsg:32635", "izoips_3d", "memory")
        pr_z = cnt_z.dataProvider()
        pr_z.addAttributes([QgsField("fid", QVariant.Int)])
        cnt_z.updateFields()
        from qgis.core import QgsPoint
        fz1 = QgsFeature(cnt_z.fields())
        fz1.setGeometry(QgsGeometry.fromPolyline([QgsPoint(500020.0, 4199950.0, 55.0), QgsPoint(500020.0, 4200050.0, 55.0)]))
        fz1["fid"] = 999
        fz2 = QgsFeature(cnt_z.fields())
        fz2.setGeometry(QgsGeometry.fromPolyline([QgsPoint(500080.0, 4199950.0, 65.0), QgsPoint(500080.0, 4200050.0, 65.0)]))
        fz2["fid"] = 888
        pr_z.addFeatures([fz1, fz2])
        assert detect_elevation_field(cnt_z) == GEOM_Z_FIELD
        t_z, _ = sample_profile_from_contours(
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500100.0, 4200000.0),
            cnt_z,
            elev_field=GEOM_Z_FIELD,
            project_crs=crs_32635,
        )
        assert any(abs(z - 55.0) < 0.1 for _, z in t_z) and all(z < 100.0 for _, z in t_z)

        # 8c. Geographic EPSG:4326 true local metric length & contour intersection against EPSG:32635 contours
        from qgis.core import QgsCoordinateTransform
        crs_4326 = QgsCoordinateReferenceSystem("EPSG:4326")
        reg_proj.setCrs(crs_4326)
        ct_to_4326 = QgsCoordinateTransform(crs_32635, crs_4326, reg_proj)
        pt_a_4326 = ct_to_4326.transform(QgsPointXY(500000.0, 4200000.0))
        pt_b_4326 = ct_to_4326.transform(QgsPointXY(500100.0, 4200000.0))
        prof_4326 = sample_profile_between_points(
            pt_a_4326,
            pt_b_4326,
            source_mode="contours",
            contour_layer=cnt_tr,
            contour_elev_field="YÜKSEKLİK",
            auto_detect_layers=False,
            project_crs=crs_4326,
        )
        assert 99.0 <= prof_4326.total_length <= 101.0, f"4326 total_length mismatch: {prof_4326.total_length}"
        assert len(prof_4326.contour_crossings) == 2

        # 8d. MainDialog auto-switches to 'contours' mode when only contours are present
        from urban_cross_section.ui.main_dialog import UrbanCrossSectionDialog
        dlg_chk = UrbanCrossSectionDialog(iface=None)
        assert dlg_chk.combo_topo_mode.currentData() == "contours"
        dlg_chk.close()

        # 8e. Uppercase WIDTH / AD & Turkish GENİŞLİK road extraction
        road_up = QgsVectorLayer("LineString?crs=epsg:32635", "YOL_UP", "memory")
        pr_ru = road_up.dataProvider()
        pr_ru.addAttributes([QgsField("AD", QVariant.String), QgsField("WIDTH", QVariant.Double)])
        road_up.updateFields()
        fr_u = QgsFeature(road_up.fields())
        fr_u.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(500000.0, 4200000.0), QgsPointXY(500050.0, 4200000.0)]))
        fr_u["AD"] = "Atatürk Bulvarı"
        fr_u["WIDTH"] = 20.0
        pr_ru.addFeatures([fr_u])
        road_up.selectAll()
        info_u = extract_selected_road_info(road_up)
        assert info_u["name"] == "Atatürk Bulvarı" and info_u["width"] == 20.0

        road_tr = QgsVectorLayer("LineString?crs=epsg:32635", "YOL_TR", "memory")
        pr_rt = road_tr.dataProvider()
        pr_rt.addAttributes([QgsField("AD", QVariant.String), QgsField("GENİŞLİK", QVariant.String)])
        road_tr.updateFields()
        fr_t = QgsFeature(road_tr.fields())
        fr_t.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(500000.0, 4200000.0), QgsPointXY(500050.0, 4200000.0)]))
        fr_t["AD"] = "10. Sokak"
        fr_t["GENİŞLİK"] = "18 m"
        pr_rt.addFeatures([fr_t])
        road_tr.selectAll()
        info_t = extract_selected_road_info(road_tr)
        assert info_t["name"] == "10. Sokak" and info_t["width"] == 18.0, f"GENİŞLİK mismatch: {info_t}"

        # 8f. All-NULL contour layer must NOT invent fake sine wave terrain
        cnt_null = QgsVectorLayer("LineString?crs=epsg:32635", "cnt_null", "memory")
        pr_cn = cnt_null.dataProvider()
        pr_cn.addAttributes([QgsField("kot", QVariant.Double)])
        cnt_null.updateFields()
        fc_n = QgsFeature(cnt_null.fields())
        fc_n.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(500020.0, 4199950.0), QgsPointXY(500020.0, 4200050.0)]))
        pr_cn.addFeatures([fc_n])
        prof_null = sample_profile_between_points(
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500100.0, 4200000.0),
            source_mode="contours",
            contour_layer=cnt_null,
            contour_elev_field="kot",
            auto_detect_layers=False,
            project_crs=crs_32635,
        )
        assert all(z == 0.0 for _, z in prof_null.terrain_points), f"All-NULL contour invented terrain: {prof_null.terrain_points[:3]}"

        # 8g. SectionLineMapTool metric preview works cleanly on EPSG:4326 geographic canvas
        from qgis.gui import QgsMapCanvas
        from urban_cross_section.gis.map_tool_section import SectionLineMapTool
        c_geo = QgsMapCanvas()
        c_geo.setDestinationCrs(crs_4326)
        mt_geo = SectionLineMapTool(c_geo, look_mode="left", look_depth=25.0)
        mt_geo._update_preview(pt_a_4326, pt_b_4326)
        assert mt_geo.corridor_band.numberOfVertices() >= 4, "Geographic corridor rubber band must not skip <1 deg lines"
        mt_geo.reset()

        reg_proj.removeAllMapLayers()
        add_cross_section_to_map(
            road_geometry=QgsGeometry.fromPolylineXY([pt_a_4326, pt_b_4326]),
            right_of_way=20.0,
            label="B - B'",
            road_name="Geo Road",
            project=reg_proj,
            source_crs=crs_4326,
        )
        # 8h. Road layer with fid must NEVER be sampled as contour elevation; Esyukseltiler must be auto-selected
        road_fid_lyr = QgsVectorLayer("LineString?crs=epsg:32635", "PLN3113_Tire_Yol_Agi_Master", "memory")
        pr_rf = road_fid_lyr.dataProvider()
        pr_rf.addAttributes([QgsField("fid", QVariant.Int), QgsField("ad", QVariant.String)])
        road_fid_lyr.updateFields()
        f_rf = QgsFeature(road_fid_lyr.fields())
        f_rf.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(500040.0, 4199950.0), QgsPointXY(500040.0, 4200050.0)]))
        f_rf["fid"] = 3522
        f_rf["ad"] = "Ataturk Cd"
        pr_rf.addFeatures([f_rf])

        prof_fid = sample_profile_between_points(
            QgsPointXY(500000.0, 4200000.0),
            QgsPointXY(500100.0, 4200000.0),
            source_mode="contours",
            contour_layer=road_fid_lyr,
            contour_elev_field="fid",
            auto_detect_layers=False,
            project_crs=crs_32635,
        )
        assert all(z == 0.0 for _, z in prof_fid.terrain_points), f"FID was plotted as elevation: {prof_fid.terrain_points[:3]}"

        cnt_real = QgsVectorLayer("LineString?crs=epsg:32635", "Esyukseltiler", "memory")
        pr_cr = cnt_real.dataProvider()
        pr_cr.addAttributes([QgsField("fid", QVariant.Int), QgsField("kot", QVariant.Double)])
        cnt_real.updateFields()
        f_cr = QgsFeature(cnt_real.fields())
        f_cr.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(500050.0, 4199950.0), QgsPointXY(500050.0, 4200050.0)]))
        f_cr["fid"] = 1
        f_cr["kot"] = 145.0
        pr_cr.addFeatures([f_cr])

        reg_proj.removeAllMapLayers()
        reg_proj.addMapLayer(road_fid_lyr)
        dlg._refresh_topography_layers()
        reg_proj.addMapLayer(cnt_real)
        dlg._refresh_topography_layers()
        assert dlg.combo_contour_layer.currentData() == cnt_real.id(), (
            f"Expected Esyukseltiler to override road layer, got {dlg.combo_contour_layer.currentText()}"
        )
        assert dlg.combo_contour_field.currentData() == "kot", (
            f"Expected 'kot' field, got {dlg.combo_contour_field.currentData()}"
        )

        reg_proj.removeAllMapLayers()
        plugin.unload()

        print("URBAN_CROSS_SECTION_SMOKE_OK")
        return 0
    finally:
        qgs.exitQgis()


if __name__ == "__main__":
    sys.exit(main())
