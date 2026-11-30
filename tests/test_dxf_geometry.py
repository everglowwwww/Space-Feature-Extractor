"""Analytic synthetic drawings verify the reviewed geometry contract."""

import copy
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf
from ezdxf.math import Matrix44
from jsonschema.exceptions import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dxf_geometry as geo
import dxf_parser as legacy
from validate_contract import read_json


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "unit.dxf"
        self.doc = ezdxf.new()
        self.doc.units = 6
        self.msp = self.doc.modelspace()

    def polygon(self, points, layer="boundary", layout=None):
        if layer not in self.doc.layers:
            self.doc.layers.new(layer)
        return (layout if layout is not None else self.msp).add_lwpolyline(
            points, close=True, dxfattribs={"layer": layer})

    def rectangle(self, x=0, y=0, w=8, h=5, layer="boundary", layout=None):
        return self.polygon([(x,y),(x+w,y),(x+w,y+h),(x,y+h)], layer, layout)

    def save(self):
        self.doc.saveas(self.path)

    def review(self, roles=None):
        self.save()
        result = geo.analyze(self.path)
        rules = result["review_template"]
        rules["unit"] = {"insunits": self.doc.units, "basis": "Synthetic drawing declared units."}
        for name, rule in rules["layers"].items():
            role = (roles or {}).get(name, name)
            rule.update(role=role, confirmed=True, basis="Synthetic known role.",
                        objects_confirmed=role in geo.FURNITURE)
        rules["furniture_complete"] = {"confirmed": True, "basis": "All synthetic objects supplied."}
        rules["seating_complete"] = {"confirmed": True, "basis": "All synthetic seat symbols supplied."}
        interim = geo.analyze(self.path, rules)
        self.assertEqual(len(interim["boundary_candidates"]), 1)
        rules["boundary"] = {"candidate_id": interim["boundary_candidates"][0]["id"],
                             "fixed_exclusions_complete": True, "basis": "Known synthetic boundary."}
        return rules

    def test_discovery_never_chooses_largest_or_confirms_units(self):
        self.rectangle(layer="墙体")
        self.save()
        result = geo.analyze(self.path)
        self.assertTrue(all(v is None for v in result["features"].values()))
        self.assertFalse(result["_meta"]["units_confirmed"])

    def test_ignored_details_and_points_do_not_block_seating(self):
        self.rectangle()
        self.rectangle(1, 1, .5, .5, 'chair')
        self.rectangle(1.1, 1.1, .3, .3, 'detail')
        self.msp.add_point((2, 2), dxfattribs={'layer': 'detail'})
        r = self.review({'detail': 'ignore'})
        result = geo.analyze(self.path, r)
        self.assertEqual(result['features']['chair_count'], 1)
        self.assertEqual(result['features']['sofa_count'], 0)
        self.assertAlmostEqual(result['features']['furniture_density'], .25 / 40)
        self.assertEqual(len(result['furniture_objects']), 1)
        r['layers']['detail']['confirmed'] = False
        self.assertIsNone(geo.analyze(self.path, r)['features']['chair_count'])

    def test_rotated_rectangle_and_metric_units(self):
        for unit, scale in ((6,1), (4,1000), (1,1/.0254), (2,1/.3048)):
            with self.subTest(unit=unit):
                self.doc = ezdxf.new(); self.doc.units = unit; self.msp = self.doc.modelspace()
                e = self.rectangle(w=8*scale,h=5*scale)
                e.transform(Matrix44.z_rotate(.37))
                result = geo.analyze(self.path, self.review())["features"]
                for key, expected in (("length_m",8), ("width_m",5), ("net_area_m2",40), ("perimeter_m",26)):
                    self.assertAlmostEqual(result[key], expected, places=8)
                self.assertAlmostEqual(result["cv_rectangularity"], 1)
                self.assertEqual(result["chair_count"], 0)
                self.assertEqual(result["furniture_density"], 0)

    def test_concavity_column_and_exterior_only_perimeter(self):
        self.polygon([(0,0),(8,0),(8,2),(3,2),(3,5),(0,5)])
        self.rectangle(1,1,1,1,"column")
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["net_area_m2"],24)
        self.assertAlmostEqual(f["perimeter_m"],26)
        self.assertAlmostEqual(f["cv_rectangularity"],24/40)
        self.assertLess(f["cv_convexity"],1)

    def test_fixed_review_blocks_area_not_dimensions(self):
        self.rectangle(); r=self.review(); r["boundary"]["fixed_exclusions_complete"]=False
        f=geo.analyze(self.path,r)["features"]
        self.assertEqual(f["length_m"],8)
        self.assertEqual(f["perimeter_m"],26)
        self.assertIsNone(f["net_area_m2"])
        self.assertIsNone(f["furniture_density"])

    def test_no_automatic_gap_bridging_or_bbox_area(self):
        for a,b in (((0,0),(8,0)),((8,0),(8,5)),((8,5),(0,5)),((0,5),(0,.001))):
            self.msp.add_line(a,b,dxfattribs={"layer":"boundary"})
        self.save(); r=geo.analyze(self.path)
        self.assertEqual(r["boundary_candidates"],[])
        self.assertIsNone(r["features"]["net_area_m2"])

    def test_glass_dedup_interior_partition_and_open_boundary(self):
        self.rectangle()
        for a,b,layer in (((0,0),(8,0),"glass"),((0,0),(8,0),"wall"),
                          ((8,0),(8,5),"wall"),((8,5),(0,5),"open_boundary"),
                          ((0,5),(0,0),"wall"),((2,1),(2,3),"wall")):
            self.msp.add_line(a,b,dxfattribs={"layer":layer})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["enclosure_ratio"],18/26)

    def test_virtual_excluded_from_numerator_not_perimeter(self):
        self.rectangle()
        for a,b,layer in (((0,0),(8,0),"virtual"),((8,0),(8,5),"glass"),
                          ((8,5),(0,5),"wall"),((0,5),(0,0),"wall")):
            self.msp.add_line(a,b,dxfattribs={"layer":layer})
        result=geo.analyze(self.path,self.review())
        self.assertAlmostEqual(result["features"]["enclosure_ratio"],18/26)
        self.assertEqual(result["features"]["perimeter_m"],26)
        self.assertEqual(result["enclosure"]["physical_length_m"],18)
        self.assertEqual(result["enclosure"]["open_length_m"],8)
        self.assertNotIn("enclosure_unconfirmed",[i["code"] for i in result["review_required"]])

    def test_virtual_does_not_resolve_other_unknown_boundary(self):
        self.rectangle()
        self.msp.add_line((0,0),(8,0),dxfattribs={"layer":"virtual"})
        result=geo.analyze(self.path,self.review())
        f=result["features"]
        self.assertIsNone(f["enclosure_ratio"])
        self.assertEqual(f["net_area_m2"],40)
        self.assertEqual(result["enclosure"]["open_length_m"],8)

    def test_fully_virtual_boundary_has_zero_enclosure(self):
        for a,b in (((0,0),(8,0)),((8,0),(8,5)),((8,5),(0,5)),((0,5),(0,0))):
            self.msp.add_line(a,b,dxfattribs={"layer":"virtual"})
        result=geo.analyze(self.path,self.review())
        self.assertEqual(result["features"]["enclosure_ratio"],0)
        self.assertEqual(result["features"]["perimeter_m"],26)
        self.assertEqual(result["enclosure"]["open_length_m"],26)

    def test_dashed_linetype_alone_does_not_confirm_boundary_semantics(self):
        self.doc.linetypes.new("DASHED",dxfattribs={"pattern":[.4,.2,-.2]})
        self.rectangle().dxf.linetype="DASHED"
        result=geo.analyze(self.path,self.review())
        self.assertIsNone(result["features"]["enclosure_ratio"])
        self.assertEqual(result["enclosure"]["open_length_m"],0)

    def test_unconfirmed_virtual_layer_still_needs_mapping_review(self):
        self.rectangle()
        for a,b in (((0,0),(8,0)),((8,0),(8,5)),((8,5),(0,5)),((0,5),(0,0))):
            self.msp.add_line(a,b,dxfattribs={"layer":"virtual"})
        r=self.review(); r["layers"]["virtual"]["confirmed"]=False
        self.assertIsNone(geo.analyze(self.path,r)["features"]["enclosure_ratio"])

    def test_virtual_and_wall_overlap_is_conflict(self):
        self.rectangle()
        for a,b in (((0,0),(8,0)),((8,0),(8,5)),((8,5),(0,5)),((0,5),(0,0))):
            self.msp.add_line(a,b,dxfattribs={"layer":"wall"})
        self.msp.add_line((0,0),(8,0),dxfattribs={"layer":"virtual"})
        result=geo.analyze(self.path,self.review())
        self.assertIsNone(result["features"]["enclosure_ratio"])
        self.assertIn("enclosure_unconfirmed",[i["code"] for i in result["review_required"]])

    def test_old_virtual_semantics_require_explicit_review_update(self):
        self.rectangle(); r=self.review(); r["schema_version"]="dxf-44-1"
        with self.assertRaises(ValidationError): geo.analyze(self.path,r)

    def test_furniture_union_clipping_and_known_seats(self):
        self.rectangle(); self.rectangle(-1,1,3,1,"table"); self.rectangle(1,1,2,1,"cabinet")
        for i in range(3): self.rectangle(i,3,.4,.4,"chair")
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["furniture_density"],3.48/40)
        self.assertEqual(f["chair_count"],3)
        self.assertEqual(f["sofa_count"],0)

    def test_sofa_is_one_object_not_people_capacity(self):
        self.rectangle(); self.rectangle(1,1,.4,.4,"chair")
        sofa=self.rectangle(3,1,2,1,"sofa")
        r=self.review(); result=geo.analyze(self.path,r)
        self.assertEqual(result["features"]["chair_count"],1)
        self.assertEqual(result["features"]["sofa_count"],1)
        self.assertFalse(result["seating_summary"]["people_capacity_calculated"])
        self.assertEqual(result["field_status"]["chair_count"],"computed")
        self.assertEqual(result["field_status"]["sofa_count"],"computed")
        self.assertIsNotNone(result["features"]["furniture_density"])
        r["objects"]=[{"id":"sofa-1","handles":[sofa.dxf.handle],"role":"sofa",
                       "basis":"One complete sofa; cushion divisions are not objects."}]
        explicit=geo.analyze(self.path,r)
        self.assertEqual(explicit["features"]["chair_count"],1)
        self.assertEqual(explicit["features"]["sofa_count"],1)
        self.assertEqual(explicit["field_status"]["chair_count"],"computed")

    def test_non_chair_seating_is_counted_as_sofa(self):
        self.rectangle()
        seat=self.rectangle(2,2,1.8,.65,"长椅")
        seat.transform(Matrix44.z_rotate(.2))
        result=geo.analyze(self.path,self.review({"长椅":"sofa"}))
        self.assertEqual(result["features"]["chair_count"],0)
        self.assertEqual(result["features"]["sofa_count"],1)
        self.assertGreater(result["features"]["furniture_density"],0)
        self.assertEqual(result["seating_summary"]["classification_policy"],
                         "chair_or_non_chair_seating_as_sofa")

    def test_layer_suggestions_do_not_create_a_third_seating_class(self):
        for name in ("长椅", "bench", "沙发"):
            self.assertEqual(geo.suggested_role(name), "sofa")
        self.assertEqual(geo.suggested_role("椅子"), "seating")
        self.assertNotIn("bench", geo.ROLES)

    def test_separate_bench_review_category_is_rejected(self):
        self.rectangle(); seat=self.rectangle(1,1,2,.6,"sofa"); r=self.review()
        r["objects"]=[{"id":"seat","handles":[seat.dxf.handle],"role":"bench",
                       "basis":"Obsolete separate category."}]
        with self.assertRaises(ValidationError): geo.analyze(self.path,r)
        r["objects"][0].update(role="seating", possible_types=["sofa","bench"])
        with self.assertRaises(ValidationError): geo.analyze(self.path,r)

    def u_sofa(self):
        return self.polygon([(1,1),(1,3),(5,3),(5,1),(4.4,1),(4.4,2.4),(1.6,2.4),(1.6,1)],"sofa")

    def test_u_sofa_counts_one_without_length_estimation(self):
        self.rectangle(); sofa=self.u_sofa(); r=self.review()
        self.assertEqual(geo.analyze(self.path,r)["features"]["sofa_count"],1)
        r["objects"]=[{"id":"u-seat","handles":[sofa.dxf.handle],"role":"sofa",
                       "basis":"One complete U-shaped sofa."}]
        result=geo.analyze(self.path,r)
        self.assertEqual(result["features"]["chair_count"],0)
        self.assertEqual(result["features"]["sofa_count"],1)
        self.assertFalse(result["seating_summary"]["people_capacity_calculated"])

    def test_object_counts_do_not_require_area_or_metric_scale(self):
        self.rectangle(); self.rectangle(1,1,1.8,.65,"sofa"); r=self.review()
        for mutate in (lambda x:x.update(unit=None),lambda x:x.update(boundary=None)):
            changed=copy.deepcopy(r); mutate(changed)
            self.assertEqual(geo.analyze(self.path,changed)["features"]["sofa_count"],1)
        r["seating_complete"]["confirmed"]=False
        self.assertIsNone(geo.analyze(self.path,r)["features"]["sofa_count"])

    def test_sofa_duplicates_and_outside_are_not_summed(self):
        self.rectangle(); self.rectangle(1,1,1.8,.65,"sofa"); self.rectangle(1,1,1.8,.65,"sofa")
        result=geo.analyze(self.path,self.review())
        self.assertIsNone(result["features"]["sofa_count"])
        self.assertEqual(result["features"]["chair_count"],0)
        self.assertIn("duplicate_seating_geometry",[i["code"] for i in result["review_required"]])
        self.msp.delete_entity(list(self.msp)[-1])
        self.rectangle(10,1,1.8,.65,"sofa")
        result=geo.analyze(self.path,self.review())
        self.assertIsNone(result["features"]["sofa_count"])
        self.assertIn("seating_outside_unit",[i["code"] for i in result["review_required"]])

    def test_dimensions_alone_never_classify_mixed_seating(self):
        self.rectangle(); self.rectangle(1,1,.5,.4,"椅子"); self.rectangle(2,1,3,.8,"椅子")
        r=self.review({"椅子":"seating"})
        result=geo.analyze(self.path,r)
        self.assertIsNone(result["features"]["chair_count"])
        self.assertIsNone(result["features"]["sofa_count"])
        self.assertEqual(len(result["seating_summary"]["unclassified_objects"]),2)
        self.assertIsNotNone(result["features"]["furniture_density"])

    def test_unknown_chair_or_non_chair_is_resolved_to_binary_class(self):
        self.rectangle(); chair=self.rectangle(1,1,.4,.4,"椅子")
        long=self.rectangle(2,1,3,.8,"椅子")
        r=self.review({"椅子":"seating"})
        r["objects"]=[{"id":"chair","handles":[chair.dxf.handle],"role":"chair","basis":"DXF and complete PNG show a single chair."},
                      {"id":"long","handles":[long.dxf.handle],"role":"seating",
                       "possible_types":["chair","sofa"],"basis":"Symbol cannot yet be classified as chair or non-chair seating."}]
        result=geo.analyze(self.path,r)
        self.assertIsNone(result["features"]["chair_count"])
        self.assertIsNone(result["features"]["sofa_count"])
        self.assertEqual(result["seating_summary"]["categories"]["chair"]["confirmed_partial"],1)
        self.assertEqual(result["seating_summary"]["categories"]["sofa"]["confirmed_partial"],0)
        r["objects"][1].pop("possible_types")
        r["objects"][1]["role"]="sofa"
        result=geo.analyze(self.path,r)
        self.assertEqual(result["features"]["chair_count"],1)
        self.assertEqual(result["features"]["sofa_count"],1)

    def test_non_seating_furniture_is_not_a_sofa(self):
        self.rectangle(); self.rectangle(1,1,2,1,"table"); self.rectangle(4,1,1,1,"cabinet")
        result=geo.analyze(self.path,self.review())
        self.assertEqual(result["features"]["chair_count"],0)
        self.assertEqual(result["features"]["sofa_count"],0)
        self.assertGreater(result["features"]["furniture_density"],0)

    def test_coincident_different_classes_require_review_of_both(self):
        self.rectangle(); self.rectangle(1,1,.4,.4,"chair"); self.rectangle(1,1,.4,.4,"sofa")
        f=geo.analyze(self.path,self.review())["features"]
        self.assertIsNone(f["chair_count"])
        self.assertIsNone(f["sofa_count"])

    def test_old_capacity_payload_is_rejected_not_silently_converted(self):
        self.rectangle(); r=self.review()
        r["seats_complete"]={"confirmed":True,"basis":"Obsolete capacity semantics."}
        with self.assertRaises(ValidationError): geo.analyze(self.path,r)

    def test_old_seat_policy_cannot_silently_change(self):
        self.rectangle(); r=self.review(); r["schema_version"]="dxf-44-2"
        with self.assertRaises(ValidationError): geo.analyze(self.path,r)

    def test_duplicate_seats_need_grouping(self):
        self.rectangle(); a=self.rectangle(1,1,.4,.4,"chair"); b=self.rectangle(1,1,.4,.4,"chair")
        r=self.review(); self.assertIsNone(geo.analyze(self.path,r)["features"]["chair_count"])
        r["objects"]=[{"id":"one-chair","handles":[a.dxf.handle,b.dxf.handle],
                       "role":"chair","basis":"Duplicate traces of one symbol."}]
        self.assertEqual(geo.analyze(self.path,r)["features"]["chair_count"],1)

    def test_lines_group_to_one_chair_not_four(self):
        self.rectangle(); refs=[]
        for a,b in (((1,1),(2,1)),((2,1),(2,2)),((2,2),(1,2)),((1,2),(1,1))):
            refs.append(self.msp.add_line(a,b,dxfattribs={"layer":"chair"}).dxf.handle)
        r=self.review(); r["layers"]["chair"].update(objects_confirmed=False)
        self.assertIsNone(geo.analyze(self.path,r)["features"]["chair_count"])
        r["objects"]=[{"id":"chair-1","handles":refs,"role":"chair","basis":"One symbol."}]
        f=geo.analyze(self.path,r)["features"]
        self.assertEqual(f["chair_count"],1); self.assertEqual(f["furniture_density"],1/40)

    def test_unsupported_furniture_does_not_block_net_area(self):
        self.rectangle(); self.msp.add_text("symbol",dxfattribs={"layer":"chair"})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertEqual(f["net_area_m2"],40)
        self.assertIsNone(f["chair_count"]); self.assertIsNone(f["furniture_density"])

    def test_circular_and_bulged_footprints(self):
        self.rectangle(); self.msp.add_circle((2,2),1,dxfattribs={"layer":"table"})
        self.msp.add_lwpolyline([(4,2,1),(6,2,1)],format="xyb",close=True,dxfattribs={"layer":"table"})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["furniture_density"],2*math.pi/40,delta=.0002)

    def test_nested_transformed_block_layer_inheritance(self):
        self.rectangle(); child=self.doc.blocks.new("child")
        self.rectangle(0,0,.4,.4,"0",layout=child)
        parent=self.doc.blocks.new("parent"); parent.add_blockref("child",(0,0))
        self.msp.add_blockref("parent",(2,2),dxfattribs={"layer":"chair","rotation":30,"xscale":2,"yscale":2})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertEqual(f["chair_count"],1)
        self.assertAlmostEqual(f["furniture_density"],.64/40)

    def test_multi_insert_not_one_seat(self):
        self.rectangle(); block=self.doc.blocks.new("seat")
        self.rectangle(0,0,.4,.4,"0",layout=block)
        self.msp.add_blockref("seat",(1,1),dxfattribs={"layer":"chair","column_count":2,"column_spacing":1})
        r=self.review(); self.assertIsNone(geo.analyze(self.path,r)["features"]["chair_count"])

    def test_unknown_unit_blocks_geometry_not_reviewed_seats(self):
        self.rectangle(); self.rectangle(1,1,.4,.4,"chair")
        r=self.review(); r["unit"]=None
        f=geo.analyze(self.path,r)["features"]
        self.assertIsNone(f["length_m"]); self.assertEqual(f["chair_count"],1)

    def test_seat_outside_selected_unit_requires_review(self):
        self.rectangle(); self.rectangle(10,1,.4,.4,"chair")
        result=geo.analyze(self.path,self.review())
        self.assertIsNone(result["features"]["chair_count"])
        self.assertIn("seating_outside_unit",[i["code"] for i in result["review_required"]])

    def test_internal_wall_line_requires_fixed_area_review(self):
        self.rectangle()
        self.msp.add_line((2,1),(2,3),dxfattribs={"layer":"wall"})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertIsNone(f["net_area_m2"])
        self.assertEqual(f["perimeter_m"],26)

    def test_fixed_partition_notch_does_not_add_to_exterior_perimeter(self):
        self.rectangle(); self.rectangle(3,0,.2,2,"fixed")
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["net_area_m2"],39.6)
        self.assertEqual(f["perimeter_m"],26)

    def test_fixed_partition_can_split_confirmed_unit_net_area(self):
        self.rectangle(); self.rectangle(3,0,.2,5,"fixed")
        f=geo.analyze(self.path,self.review())["features"]
        self.assertAlmostEqual(f["net_area_m2"],39)
        self.assertEqual(f["perimeter_m"],26)

    def test_same_layer_internal_partition_explicit_role_override(self):
        self.rectangle(); partition=self.rectangle(3,0,.2,2,"wall")
        r=self.review()
        r["boundary"]=None
        r["role_overrides"]={partition.dxf.handle:{"role":"fixed","basis":"Known interior partition."}}
        candidates=geo.analyze(self.path,r)["boundary_candidates"]
        r["boundary"]={"candidate_id":candidates[0]["id"],"fixed_exclusions_complete":True,"basis":"Reviewed outer unit."}
        f=geo.analyze(self.path,r)["features"]
        self.assertAlmostEqual(f["net_area_m2"],39.6)
        self.assertEqual(f["perimeter_m"],26)

    def test_physical_and_open_overlap_is_conflict(self):
        self.rectangle()
        self.rectangle(layer="wall")
        # Closed wall outlines denote footprints, so instead use coincident lines.
        self.msp.delete_entity(list(self.msp)[-1])
        for layer in ("wall","open_boundary"):
            for a,b in (((0,0),(8,0)),((8,0),(8,5)),((8,5),(0,5)),((0,5),(0,0))):
                self.msp.add_line(a,b,dxfattribs={"layer":layer})
        self.assertIsNone(geo.analyze(self.path,self.review())["features"]["enclosure_ratio"])

    def test_wide_polylines_are_not_centerline_footprints(self):
        self.rectangle()
        self.msp.add_lwpolyline([(1,1),(2,1)],dxfattribs={"layer":"table","const_width":.2})
        f=geo.analyze(self.path,self.review())["features"]
        self.assertEqual(f["net_area_m2"],40)
        self.assertIsNone(f["furniture_density"])

    def test_dry_run_writes_neither_json_nor_preview(self):
        self.rectangle(); self.save()
        out=Path(self.tmp.name)/"outside.json"
        preview=out.with_suffix(".png")
        with patch("builtins.print"):
            geo.main(["--dxf",str(self.path),"--out",str(out),"--preview",str(preview),"--dry-run"])
        self.assertFalse(out.exists()); self.assertFalse(preview.exists())

    def test_preview_has_visible_pixels(self):
        import io
        from PIL import Image
        self.rectangle(); self.save()
        image=Image.open(io.BytesIO(geo.preview_bytes(geo.analyze(self.path)))).convert("L")
        lo,hi=image.getextrema()
        self.assertLess(lo,50); self.assertGreater(hi,200)

    def test_review_duplicate_keys_rejected(self):
        review_path=Path(self.tmp.name)/"duplicate.json"
        review_path.write_text('{"schema_version": "dxf-44-1", "schema_version": "old"}')
        with self.assertRaises(ValueError): read_json(review_path)

    def test_review_hash_and_unknown_keys(self):
        self.rectangle(); r=self.review()
        for bad in (dict(r, dxf_sha256="0"*64),dict(r, typo=True)):
            with self.assertRaises((ValueError,ValidationError)): geo.analyze(self.path,bad)

    def test_duplicate_group_handles_rejected(self):
        self.rectangle(); chair=self.rectangle(1,1,.4,.4,"chair"); r=self.review()
        item={"id":"1","handles":[chair.dxf.handle],"role":"chair","basis":"test"}
        r["objects"]=[item,dict(item,id="2")]
        with self.assertRaises(ValueError): geo.analyze(self.path,r)

    def test_3d_and_invalid_polygon_are_not_repaired(self):
        self.polygon([(0,0),(2,2),(0,2),(2,0)],"wall")
        self.msp.add_line((0,0,0),(1,0,1),dxfattribs={"layer":"wall"})
        self.save(); r=geo.analyze(self.path)
        self.assertEqual(len([e for e in r["entities"] if e["error"]]),2)
        self.assertIsNone(r["features"]["net_area_m2"])

    def test_new_json_cannot_enter_legacy_merge(self):
        observations={"_meta":{"schema_version":"44-2026-11-26"},"plan":{}}
        before=copy.deepcopy(observations)
        with self.assertRaises(ValueError): legacy.merge_into_llm(observations,legacy.DxfMetrics())
        self.assertEqual(observations,before)

    def test_cli_routes_new_by_default(self):
        with patch.object(geo,"main",return_value=0) as run:
            legacy.main(["--dxf","drawing.dxf"])
            run.assert_called_once_with(["--dxf","drawing.dxf"])

    def test_save_requires_new_output_path(self):
        root=Path(self.tmp.name)
        with patch.object(geo,"ROOT",root):
            out=root/"output/test.json"
            geo.save_result({"features":{}},out)
            digest=hashlib.sha256(out.read_bytes()).hexdigest()
            with self.assertRaises(ValueError): geo.save_result({},out)
            self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(),digest)
            with self.assertRaises(ValueError): geo.save_result({},root/"input/test.json")
            link=root/"output/link.json"; link.symlink_to(root/"elsewhere.json")
            with self.assertRaises(ValueError): geo.save_result({},link)


if __name__ == "__main__":
    unittest.main()
