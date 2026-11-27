#!/usr/bin/env python3
"""Reviewed DXF geometry for the 44-field contract, separate from observations.

Discovery never promotes inferred layer semantics or a largest face to fact.
Review records are bound to the DXF hash. See the DXF reference for the input
contract and the distinction between drawing coordinates and measured scale.
"""

import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
from ezdxf.path import make_path
from ezdxf.units import conversion_factor
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from shapely import get_coordinates
from shapely.geometry import LineString, MultiPoint, Polygon, mapping, shape
from shapely.ops import polygonize, snap, unary_union

from validate_contract import load_contracts, read_json

ROOT = Path(__file__).resolve().parents[1]
VERSION = "dxf-44-2"
ALGORITHM_VERSION = "dxf-topology-2026-11-27"
NUMERICAL_TOLERANCE_M = 1e-9
FIELDS = (
    "length_m", "width_m", "net_area_m2", "perimeter_m", "length_width_ratio",
    "cv_compactness", "cv_rectangularity", "cv_convexity", "enclosure_ratio",
    "total_seats", "furniture_density", "seating_density_per_m2",
)
FURNITURE = {"table", "chair", "sofa", "bench", "cabinet"}
SEATING = {"chair", "sofa", "bench"}
BOUNDARY = {"wall", "glass", "virtual", "open_boundary", "boundary"}
SOLIDS = {"wall", "glass", "column", "fixed"}
ROLES = sorted(FURNITURE | BOUNDARY | SOLIDS | {"unknown", "ignore"})


def obj(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


TEXT = {"type": "string", "minLength": 1, "pattern": r"\S"}
BOOL = {"type": "boolean"}
SEATS = {"type": ["integer", "null"], "minimum": 0}
CONFIRMATION = obj({"confirmed": BOOL, "basis": {"type": "string"}})
LAYER_SCHEMA = obj({
    "role": {"enum": ROLES},
    "confirmed": BOOL,
    "objects_confirmed": BOOL,
    "seats_per_object": SEATS,
    "basis": {"type": "string"},
})
REVIEW_SCHEMA = obj({
    "schema_version": {"const": VERSION},
    "dxf_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    "unit": {"anyOf": [{"type": "null"}, obj({
        "insunits": {"type": "integer", "minimum": 1, "maximum": 24}, "basis": TEXT})]},
    "curve_tolerance_m": {"type": "number", "exclusiveMinimum": 0, "maximum": 0.01},
    "layers": {"type": "object", "additionalProperties": LAYER_SCHEMA},
    "boundary": {"anyOf": [{"type": "null"}, obj({
        "candidate_id": TEXT, "fixed_exclusions_complete": BOOL, "basis": TEXT})]},
    "objects": {"type": "array", "items": obj({
        "id": TEXT,
        "handles": {"type": "array", "minItems": 1, "uniqueItems": True, "items": TEXT},
        "role": {"enum": sorted(FURNITURE | {"ignore"})},
        "seats": SEATS,
        "basis": TEXT,
    })},
    "furniture_complete": CONFIRMATION,
    "seats_complete": CONFIRMATION,
})
# Optional for drawings that mix exterior walls and fixed interior partitions
# on one layer. Each override refers to one complete top-level entity.
REVIEW_SCHEMA["properties"]["role_overrides"] = {
    "type": "object", "additionalProperties": obj({
        "role": {"enum": [role for role in ROLES if role != "unknown"]}, "basis": TEXT})}
REVIEW_SCHEMA["properties"]["boundary_bands"] = {
    "type": "array", "items": obj({
        "id": TEXT,
        "handles": {"type": "array", "minItems": 1, "uniqueItems": True, "items": TEXT},
        "basis": TEXT,
    })}


def suggested_role(name):
    for word, role in (("玻璃", "glass"), ("虚", "virtual"), ("墙", "wall"),
                       ("柱", "column"), ("沙发", "sofa"), ("长椅", "bench"),
                       ("椅", "chair"), ("桌", "table"), ("柜", "cabinet")):
        if word in name:
            return role
    return "unknown"


def review_template(digest, layer_names):
    return {
        "schema_version": VERSION,
        "dxf_sha256": digest,
        "unit": None,
        "curve_tolerance_m": 0.001,
        "layers": {name: {"role": suggested_role(name), "confirmed": False,
                          "objects_confirmed": False, "seats_per_object": None, "basis": ""}
                   for name in sorted(layer_names)},
        "boundary": None,
        "objects": [],
        "role_overrides": {},
        "boundary_bands": [],
        "furniture_complete": {"confirmed": False, "basis": ""},
        "seats_complete": {"confirmed": False, "basis": ""},
    }


def validate_review(review, digest, layer_names, handles):
    Draft202012Validator(REVIEW_SCHEMA).validate(review)
    # jsonschema accepts some non-finite Python floats; JSON writes must not.
    json.dumps(review, allow_nan=False)
    if review["dxf_sha256"] != digest:
        raise ValueError("Review belongs to a different DXF hash; review the changed drawing.")
    if set(review["layers"]) != set(layer_names):
        raise ValueError("Review must list every used layer exactly once.")
    if not set(review.get("role_overrides", {})) <= set(handles):
        raise ValueError("Role override contains a missing top-level handle.")
    band_ids, band_handles = set(), set()
    furniture_handles = {h for item in review["objects"] for h in item["handles"]}
    for band in review.get("boundary_bands", []):
        refs = set(band["handles"])
        if (band["id"] in band_ids or band_handles.intersection(refs)
                or furniture_handles.intersection(refs) or not refs <= set(handles)):
            raise ValueError("Boundary bands require unique IDs and existing, non-overlapping handles.")
        band_ids.add(band["id"])
        band_handles.update(refs)
    for name, rule in review["layers"].items():
        if rule["confirmed"] and (rule["role"] == "unknown" or not rule["basis"].strip()):
            raise ValueError(f"Layer {name}: confirmed mapping requires a known role and basis.")
        if rule["objects_confirmed"] and not (rule["confirmed"] and rule["role"] in FURNITURE):
            raise ValueError(f"Layer {name}: object confirmation requires a confirmed furniture role.")
        if rule["seats_per_object"] is not None and not (
                rule["objects_confirmed"] and rule["role"] in SEATING):
            raise ValueError(f"Layer {name}: seats require confirmed complete seating objects.")
    seen, ids = set(), set()
    for item in review["objects"]:
        if item["id"] in ids or seen.intersection(item["handles"]):
            raise ValueError("Duplicate object id or reused handle in object groups.")
        if not set(item["handles"]) <= set(handles):
            raise ValueError("Object group contains a missing top-level handle.")
        if item["seats"] is not None and item["role"] not in SEATING:
            raise ValueError("Only seating objects may specify seats.")
        ids.add(item["id"])
        seen.update(item["handles"])
    for key in ("furniture_complete", "seats_complete"):
        if review[key]["confirmed"] and not review[key]["basis"].strip():
            raise ValueError(f"{key}: confirmation requires a basis.")


def _parts(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [part for sub in getattr(geometry, "geoms", []) for part in _parts(sub)]


def entity_rule(rules, handle, layer):
    rule = rules["layers"][layer]
    override = rules.get("role_overrides", {}).get(handle)
    if override is not None:
        return dict(rule, role=override["role"], basis=override["basis"])
    return rule


def _entity_paths(entity, factor, tolerance, inherited=None, stack=()):
    """Expand transformed blocks with layer-0 inheritance; fail closed on loss."""
    layer = entity.dxf.layer
    if layer == "0" and inherited is not None:
        layer = inherited
    if entity.dxftype() == "INSERT":
        name = entity.dxf.name
        if name in stack or len(stack) >= 16 or entity.has_extension_dict:
            raise ValueError("Recursive/deep/clipped or extended block needs explicit recovery.")
        skipped = []
        instances = list(entity.multi_insert()) if entity.mcount > 1 else [entity]
        result = []
        for instance in instances:
            children = list(instance.virtual_entities(
                skipped_entity_callback=lambda e, reason: skipped.append(reason)))
            if skipped:
                raise ValueError("Block transform skipped entities: " + "; ".join(skipped))
            for child in children:
                result.extend(_entity_paths(child, factor, tolerance, layer, stack + (name,)))
        if not result:
            raise ValueError("Empty block.")
        return result
    if entity.dxftype() not in {"LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE"}:
        raise ValueError("Unsupported entity: " + entity.dxftype())
    if entity.dxftype() == "LWPOLYLINE" and (
            entity.dxf.get("const_width", 0) or any(p[2] or p[3] for p in entity.get_points())):
        raise ValueError("Wide polyline needs an explicit footprint; centerline is insufficient.")
    if entity.dxftype() == "POLYLINE" and (
            entity.dxf.get("default_start_width", 0) or entity.dxf.get("default_end_width", 0)
            or any(v.dxf.get("start_width", 0) or v.dxf.get("end_width", 0) for v in entity.vertices)):
        raise ValueError("Wide polyline needs an explicit footprint.")
    path = make_path(entity)
    vertices = list(path.flattening(tolerance / factor))
    if len(vertices) < 2 or any(not all(math.isfinite(c) for c in v) for v in vertices):
        raise ValueError("Empty/non-finite path.")
    if any(abs(v.z * factor) > 1e-8 for v in vertices):
        raise ValueError("Geometry is not in the z=0 drawing plane.")
    points = [(v.x * factor, v.y * factor) for v in vertices]
    if path.is_closed:
        polygon = Polygon(points)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("Invalid/zero-area polygon; no automatic repair.")
        return [(layer, polygon)]
    line = LineString(points)
    if not line.is_valid or line.length <= 0:
        raise ValueError("Invalid/zero-length path.")
    return [(layer, line)]


def _footprint(paths):
    """Recover closed contours, not bounding boxes; require all strokes covered."""
    polygons = [g for _, g in paths if g.geom_type == "Polygon"]
    lines = [g for _, g in paths if g.geom_type != "Polygon"]
    linework = unary_union(lines + [p.boundary for p in polygons])
    polygons.extend(polygonize(linework))
    result = unary_union(polygons)
    if result.is_empty or not result.is_valid:
        return None
    residue = linework.difference(result)
    if residue.length > max(1e-9, linework.length * 1e-10):
        return None
    return result


def normalize_boundary_paths(raw_paths, rules, failures, enabled):
    """Node only numerical coincidences; never snap to furniture or bridge real gaps."""
    tolerance = NUMERICAL_TOLERANCE_M
    selected = [(h, layer, g) for h, paths in raw_paths.items() for layer, g in paths
                if entity_rule(rules, h, layer)["role"] in BOUNDARY | SOLIDS]
    if not enabled or not selected:
        return []
    # Canonical representatives cannot chain a series of small gaps into a large move.
    points = sorted({tuple(p) for _, _, g in selected for p in get_coordinates(g)})
    buckets, canonical = defaultdict(list), []
    for point in points:
        cell = tuple(math.floor(v / tolerance) for v in point)
        nearby = [p for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                  for p in buckets.get((cell[0] + dx, cell[1] + dy), ())]
        if not any(math.dist(point, p) <= tolerance for p in nearby):
            canonical.append(point)
            buckets[cell].append(point)
    reference = MultiPoint(canonical)
    adjustments = []
    for handle, paths in raw_paths.items():
        normalized, records = [], []
        for layer, geometry in paths:
            if entity_rule(rules, handle, layer)["role"] not in BOUNDARY | SOLIDS:
                normalized.append((layer, geometry))
                continue
            updated = snap(geometry, reference, tolerance)
            before = geometry.boundary if geometry.geom_type == "Polygon" else geometry
            after = updated.boundary if updated.geom_type == "Polygon" else updated
            movement = before.hausdorff_distance(after)
            if (updated.is_empty or not updated.is_valid or updated.geom_type != geometry.geom_type
                    or not math.isfinite(movement) or movement > tolerance * 1.000001):
                failures[handle] = "Numerical noding changed/collapsed geometry; explicit review required."
                normalized = []
                records = []
                break
            normalized.append((layer, updated))
            if not geometry.equals_exact(updated, 0):
                records.append({"handle": handle, "layer": layer,
                                "boundary_displacement_m": movement,
                                "vertices_before": len(get_coordinates(geometry)),
                                "vertices_after": len(get_coordinates(updated))})
        raw_paths[handle] = normalized
        adjustments.extend(records)
    return adjustments


def reviewed_boundary_bands(rules, raw_paths, failures):
    """Only explicit groups may turn wall linework into a solid footprint."""
    objects = []
    for band in rules.get("boundary_bands", []):
        if any(h in failures or not raw_paths[h] for h in band["handles"]):
            raise ValueError("Boundary band contains unresolved geometry.")
        parts = [(h, layer, g) for h in band["handles"] for layer, g in raw_paths[h]]
        roles = {entity_rule(rules, h, layer)["role"] for h, layer, _ in parts}
        if (len(roles) != 1 or not roles <= {"wall", "glass", "virtual", "open_boundary"}
                or not all(rules["layers"][layer]["confirmed"] for _, layer, _ in parts)
                or not all(g.geom_type == "LineString" for _, _, g in parts)):
            raise ValueError("Boundary band must group linework of one confirmed boundary role.")
        footprint = _footprint([(layer, g) for _, layer, g in parts])
        if footprint is None or footprint.geom_type != "Polygon" or footprint.interiors:
            raise ValueError("Boundary band must form one complete closed footprint without holes or stray lines.")
        objects.append({**band, "role": next(iter(roles)), "footprint": mapping(footprint)})
    return objects


def analyze(dxf_path, review=None):
    if review is not None:
        Draft202012Validator(REVIEW_SCHEMA).validate(review)
    path = Path(dxf_path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    doc = ezdxf.readfile(path)
    entities = list(doc.modelspace())
    handles = {e.dxf.handle: e for e in entities}
    header_unit = int(doc.header.get("$INSUNITS", 0))
    # Include effective block layers so mixed/nested blocks cannot hide objects.
    layers = {e.dxf.layer for e in entities}
    raw_paths, failures = {}, {}
    unit_code = review["unit"]["insunits"] if review and review.get("unit") else header_unit
    try:
        factor = conversion_factor(unit_code, 6) if 1 <= unit_code <= 24 else None
    except (ValueError, TypeError):
        factor = None
    tolerance = review.get("curve_tolerance_m", 0.001) if review else 0.001
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or not 0 < tolerance <= .01:
        raise ValueError("curve_tolerance_m must be finite and in (0, 0.01].")
    for handle, entity in handles.items():
        try:
            paths = _entity_paths(entity, factor or 1.0, tolerance)
            raw_paths[handle] = paths
            layers.update(layer for layer, _ in paths)
        except (ValueError, TypeError, AttributeError, ezdxf.DXFError) as exc:
            raw_paths[handle] = []
            failures[handle] = str(exc)
    draft = review_template(digest, layers)
    rules = review or draft
    validate_review(rules, digest, layers, handles)
    topology_adjustments = normalize_boundary_paths(raw_paths, rules, failures, factor is not None)
    band_objects = reviewed_boundary_bands(rules, raw_paths, failures)
    confirmed_units = review is not None and review["unit"] is not None and factor is not None
    features = dict.fromkeys(FIELDS)
    issues = []

    def issue(code, fields, message, refs=None):
        issues.append({"code": code, "fields": list(fields), "message": message,
                       "references": refs or []})

    if not confirmed_units:
        issue("unit_unconfirmed", [k for k in FIELDS if k != "total_seats"],
              "Confirm drawing units before computing metric geometry; header units alone are not review.")
    unknown_layers = [name for name, rule in rules["layers"].items() if not rule["confirmed"]]
    if unknown_layers:
        issue("layers_unconfirmed", FIELDS, "Review unclassified layer meanings; confirmed virtual boundaries are non-enclosing.", unknown_layers)
    inventory, boundaries, bands, fixed, physical, opened = [], [], [], [], [], []
    for handle, entity in handles.items():
        paths = raw_paths[handle]
        inventory.append({"handle": handle, "layer": entity.dxf.layer, "type": entity.dxftype(),
                          "error": failures.get(handle),
                          "parts": [{"layer": layer, "role": entity_rule(rules, handle, layer)["role"],
                                     "geometry": mapping(g)} for layer, g in paths]})
        if handle in failures:
            role = entity_rule(rules, handle, entity.dxf.layer)["role"]
            affected = (["furniture_density", "total_seats", "seating_density_per_m2"]
                        if role in SEATING else ["furniture_density"] if role in FURNITURE else list(FIELDS))
            if role != "ignore":
                issue("entity_unresolved", affected, failures[handle], [handle])
        for layer, geometry in paths:
            role = entity_rule(rules, handle, layer)["role"]
            if role in BOUNDARY:
                boundaries.append(geometry.boundary if geometry.geom_type == "Polygon" else geometry)
                if role in {"wall", "glass", "virtual", "open_boundary"} and geometry.geom_type == "Polygon":
                    # A drawn boundary band is not itself usable floor area.
                    bands.append(geometry)
            if role in {"column", "fixed"} and geometry.geom_type == "Polygon":
                fixed.append(geometry)
            if rules["layers"][layer]["confirmed"]:
                if role in {"wall", "glass"}:
                    physical.append(geometry)
                # Project virtual boundaries represent no solid separation,
                # including door/opening locations; never infer door counts.
                elif role in {"virtual", "open_boundary"}:
                    opened.append(geometry)

    for band in band_objects:
        geometry = shape(band["footprint"])
        bands.append(geometry)
        (physical if band["role"] in {"wall", "glass"} else opened).append(geometry)
    band_union = unary_union(bands)
    fixed_union = unary_union(fixed)
    candidates = {}
    for region in polygonize(unary_union(boundaries)):
        for shell in _parts(region.difference(band_union)):
            net = shell.difference(fixed_union)
            if net.area <= 1e-12 or not net.is_valid:
                continue
            fingerprint = shell.normalize().wkb
            if not net.equals(shell):
                fingerprint += net.normalize().wkb
            candidate_id = hashlib.sha256(fingerprint).hexdigest()[:16]
            candidates[candidate_id] = (shell, net)
    candidates = dict(sorted(candidates.items()))
    chosen, exterior = None, None
    boundary_review = rules["boundary"]
    if boundary_review is not None:
        key = boundary_review["candidate_id"]
        if key not in candidates:
            raise ValueError("Selected boundary candidate no longer exists; rediscover and review it.")
        if confirmed_units:
            shell, chosen = candidates[key]
            # Fixed partitions can create notches/holes or split the net area.
            # They change area, not the external perimeter of the unit shell.
            exterior = LineString(shell.exterior.coords)
            rect = chosen.minimum_rotated_rectangle
            corners = list(rect.exterior.coords)
            sides = [math.dist(corners[i], corners[i + 1]) for i in range(4)]
            length, width = max(sides), min(sides)
            features.update(length_m=length, width_m=width,
                            perimeter_m=exterior.length, length_width_ratio=length / width)
            geometry_known = not unknown_layers and not any(
                entity_rule(rules, h, handles[h].dxf.layer)["role"] in BOUNDARY | SOLIDS | {"unknown"}
                for h in failures)
            geometry_known = geometry_known and not any(
                entity_rule(rules, h, layer)["role"] in {"column", "fixed"} and g.geom_type != "Polygon"
                for h, paths in raw_paths.items() for layer, g in paths)
            # Interior wall centerlines do not specify the area to subtract.
            geometry_known = geometry_known and not any(
                entity_rule(rules, h, layer)["role"] in {"wall", "glass"}
                and g.geom_type != "Polygon"
                and g.intersection(chosen).difference(exterior).length > 1e-9
                for h, paths in raw_paths.items() for layer, g in paths)
            if boundary_review["fixed_exclusions_complete"] and geometry_known:
                area = chosen.area
                features.update(net_area_m2=area, cv_compactness=4 * math.pi * area / exterior.length**2,
                                cv_rectangularity=area / (length * width),
                                cv_convexity=area / chosen.convex_hull.area)
            else:
                issue("net_area_unconfirmed", ["net_area_m2", "cv_compactness", "cv_rectangularity", "cv_convexity",
                                               "furniture_density", "seating_density_per_m2"],
                      "Confirm all fixed exclusions and unresolved geometry; no bounding-box fallback.")
    else:
        issue("boundary_unconfirmed", [k for k in FIELDS if k != "total_seats"],
              "Select the actual unit boundary; do not auto-select the largest polygon.", list(candidates))

    enclosure = {"physical_length_m": None, "open_length_m": None, "unknown_boundary": None}
    if exterior is not None:
        # Intersect before union so mixed polygon/line collections stay lineal.
        physical_part = unary_union([exterior.intersection(g) for g in physical])
        open_part = unary_union([exterior.intersection(g) for g in opened])
        unknown = exterior.difference(unary_union([physical_part, open_part]))
        eps = max(1e-9, exterior.length * 1e-10)
        enclosure = {"physical_length_m": physical_part.length, "open_length_m": open_part.length,
                     "unknown_boundary": mapping(unknown)}
        if unknown.length > eps or physical_part.intersection(open_part).length > eps or unknown_layers:
            issue("enclosure_unconfirmed", ["enclosure_ratio"],
                  "Boundary contains unknown or contradictory enclosure; wall/glass count, confirmed virtual boundaries do not.",
                  [name for name, rule in rules["layers"].items()
                   if not rule["confirmed"] or rule["role"] == "boundary"])
        else:
            features["enclosure_ratio"] = physical_part.length / exterior.length

    groups, used = [], set()
    for group in rules["objects"]:
        paths = [part for h in group["handles"] for part in raw_paths[h]]
        if any(entity_rule(rules, h, layer)["role"] in (BOUNDARY | SOLIDS)
               for h in group["handles"]
               for layer in {handles[h].dxf.layer} | {name for name, _ in raw_paths[h]}):
            raise ValueError("Furniture overrides cannot consume boundary/fixed geometry.")
        groups.append((group["id"], group["handles"], group["role"], group["seats"], True, paths))
        used.update(group["handles"])
    for handle, entity in handles.items():
        if handle in used:
            continue
        paths = raw_paths[handle]
        names = {layer for layer, _ in paths} | {entity.dxf.layer}
        applicable = [entity_rule(rules, handle, name) for name in names]
        roles = {r["role"] for r in applicable if r["role"] != "ignore"}
        role = next(iter(roles)) if len(roles) == 1 else "unknown"
        if role in FURNITURE or role == "unknown":
            object_ok = all(r["objects_confirmed"] for r in applicable)
            capacities = {r["seats_per_object"] for r in applicable}
            seats = next(iter(capacities)) if len(capacities) == 1 else None
            # An array is many instances, never silently one seat symbol.
            if entity.dxftype() == "INSERT" and entity.mcount > 1:
                object_ok = False
            groups.append((handle, [handle], role, seats, object_ok, paths))

    objects, footprint_polys = [], []
    furniture_ok = not unknown_layers
    seats_ok = not unknown_layers
    known_seats = 0
    seat_geometries = set()
    for object_id, refs, role, seats, confirmed, paths in groups:
        if role == "ignore":
            continue
        valid = bool(paths) and not any(h in failures for h in refs)
        footprint = _footprint(paths) if valid else None
        if role == "unknown" or not confirmed or footprint is None:
            furniture_ok = False
        # Explicit symbol/annotation capacity remains independent of area/scale.
        seat_confirmed = confirmed and valid and role in SEATING and seats is not None
        if seat_confirmed and chosen is not None and footprint is not None:
            if footprint.difference(chosen).area > max(1e-10, footprint.area * 1e-10):
                seat_confirmed = False
                issue("seat_outside_unit", ["total_seats", "seating_density_per_m2"],
                      "A seating footprint lies outside/crosses the selected net unit; review its scope.", refs)
        if seat_confirmed and footprint is not None:
            fingerprint = footprint.normalize().wkb
            if fingerprint in seat_geometries:
                seat_confirmed = False
                issue("duplicate_seat_geometry", ["total_seats", "seating_density_per_m2"],
                      "Coincident seating symbols need explicit object grouping, not double counting.", refs)
            seat_geometries.add(fingerprint)
        if role in SEATING:
            if seat_confirmed:
                known_seats += seats
            else:
                seats_ok = False
        elif role == "unknown":
            seats_ok = False
        if confirmed and footprint is not None and role in FURNITURE:
            footprint_polys.append(footprint)
        objects.append({"id": object_id, "handles": refs, "role": role,
                        "object_confirmed": confirmed, "seats": seats if seat_confirmed else None,
                        "footprint": mapping(footprint) if footprint is not None else None})
    # Unsupported geometry on a furniture layer cannot disappear from totals.
    for handle in failures:
        role = entity_rule(rules, handle, handles[handle].dxf.layer)["role"]
        if role in FURNITURE or role == "unknown":
            furniture_ok = False
        if role in SEATING or role == "unknown":
            seats_ok = False
    if rules["seats_complete"]["confirmed"] and seats_ok:
        features["total_seats"] = known_seats
    else:
        issue("seats_incomplete", ["total_seats", "seating_density_per_m2"],
              "Known partial seats are not a total; confirm symbol grouping and all sofa/bench capacities.",
              [o["id"] for o in objects if o["role"] in SEATING and o["seats"] is None])
    area = features["net_area_m2"]
    footprint_area = None
    if area is not None and furniture_ok and rules["furniture_complete"]["confirmed"]:
        footprint_area = unary_union(footprint_polys).intersection(chosen).area
        features["furniture_density"] = footprint_area / area
    else:
        issue("footprints_incomplete", ["furniture_density"],
              "Need complete object footprints and reviewed net area; do not sum bounding boxes.")
    if area is not None and features["total_seats"] is not None:
        features["seating_density_per_m2"] = features["total_seats"] / area

    numerical_adjustments = []
    # A few floating-point ulps may exceed 1 for a mathematically exact ratio.
    # Record only boundary corrections <= 1e-12; substantive errors still fail.
    for key in ("cv_rectangularity", "cv_convexity", "enclosure_ratio", "furniture_density"):
        value = features[key]
        if value is not None and 1 < value <= 1 + 1e-12:
            numerical_adjustments.append({"field": key, "raw": value, "value": 1.0})
            features[key] = 1.0
    schemas, _ = load_contracts()
    for key, value in features.items():
        Draft202012Validator(schemas["features"]["properties"][key]).validate(value)
    result = {
        "_meta": {"schema_version": VERSION, "algorithm_version": ALGORITHM_VERSION,
                  "feature_version": schemas["features"]["version"],
                  "source_dxf": path.resolve().relative_to(ROOT).as_posix()
                  if path.resolve().is_relative_to(ROOT) else path.name,
                  "dxf_sha256": digest, "header_insunits": header_unit,
                  "used_insunits": unit_code, "meters_per_unit": factor,
                  "geometry_coordinate_unit": "m" if factor is not None else "drawing_unit",
                  "units_confirmed": confirmed_units, "curve_tolerance_m": tolerance,
                  "gap_closing": "none", "numerical_adjustments": numerical_adjustments,
                  "numerical_noding": {"enabled": factor is not None,
                                       "tolerance_m": NUMERICAL_TOLERANCE_M,
                                       "adjustments": topology_adjustments},
                  "measurement_accuracy": "drawing_scale_not_site_measurement"},
        "features": features,
        "field_status": {key: "computed" if value is not None else "needs_review" for key, value in features.items()},
        "review": review,
        "review_template": draft,
        "layer_counts": {name: dict(Counter(e.dxftype() for e in entities if e.dxf.layer == name))
                         for name in sorted(layers)},
        "entities": inventory,
        "boundary_band_objects": band_objects,
        "boundary_candidates": [{"id": key, "geometry": mapping(net),
                                 "exterior_geometry": mapping(LineString(shell.exterior.coords)),
                                 "area_drawing_units_or_m2": net.area}
                                for key, (shell, net) in candidates.items()],
        "net_polygon": mapping(chosen) if chosen is not None else None,
        "exterior_boundary": mapping(exterior) if exterior is not None else None,
        "enclosure": enclosure,
        "furniture_objects": objects,
        "known_partial_seats": known_seats,
        "furniture_union_area_m2": footprint_area,
        "review_required": issues,
    }
    json.dumps(result, allow_nan=False)
    return result


def new_output_path(out, suffix):
    path = Path(out).absolute()
    root = (ROOT / "output").resolve()
    if not path.resolve().is_relative_to(root) or path.suffix.lower() != suffix:
        raise ValueError(f"Output must be a new {suffix} file inside this Skill's output/.")
    if path.exists() or path.is_symlink():
        raise ValueError("Refusing to overwrite existing output or symlink.")
    return path


def save_result(result, out):
    path = new_output_path(out, ".json")
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def preview_bytes(result):
    """Diagnostic plot only: no PNG-based inference or photo geometry fusion."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    figure = Figure(figsize=(7, 9), layout="constrained")
    FigureCanvasAgg(figure)
    ax = figure.subplots()
    rules = result["review"] or result["review_template"]
    colors = {"wall": "#333333", "glass": "#117CA3", "virtual": "#AE6500",
              "open_boundary": "#AE6500"}

    def draw(g, **kwargs):
        if g.is_empty:
            return
        if g.geom_type == "Polygon":
            draw(g.boundary, **kwargs)
        elif g.geom_type in {"LineString", "LinearRing"}:
            x, y = g.xy
            ax.plot(x, y, **kwargs)
        else:
            for part in getattr(g, "geoms", []):
                draw(part, **kwargs)

    for entity in result["entities"]:
        for part in entity["parts"]:
            role = part["role"]
            draw(shape(part["geometry"]), color=colors.get(role, "#929292"),
                 linewidth=1, linestyle="--" if role in {"virtual", "open_boundary"} else "-")
    for candidate in result["boundary_candidates"]:
        g = shape(candidate["geometry"])
        draw(g, color="#128348", linewidth=1.3)
        p = g.representative_point()
        ax.annotate(candidate["id"], (p.x, p.y), fontsize=7, ha="center",
                    bbox={"facecolor": "white", "edgecolor": "none", "alpha": .85})
    unknown = result["enclosure"]["unknown_boundary"]
    if unknown is not None:
        draw(shape(unknown), color="#C63138", linewidth=2, linestyle=":")
    ax.set_aspect("equal", adjustable="box")
    ax.margins(.05)
    ax.set_title("DXF review: green=candidate; red=unresolved enclosure", fontsize=10)
    ax.set_xlabel(result["_meta"]["geometry_coordinate_unit"])
    ax.set_ylabel(result["_meta"]["geometry_coordinate_unit"])
    data = io.BytesIO()
    figure.savefig(data, format="png", dpi=160)
    return data.getvalue()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="44-field DXF discovery/review; no LLM JSON mutation")
    parser.add_argument("--dxf", required=True)
    parser.add_argument("--review", help="Reviewed mapping/selection JSON bound to this DXF hash")
    parser.add_argument("--out", help="New dxf_geometry.json under output/; omit to print")
    parser.add_argument("--preview", help="Optional new review PNG under output/ (requires matplotlib)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.out and not args.dry_run:
            new_output_path(args.out, ".json")
        preview_path = new_output_path(args.preview, ".png") if args.preview and not args.dry_run else None
        result = analyze(args.dxf, read_json(args.review) if args.review else None)
        preview = preview_bytes(result) if preview_path is not None else None
        if args.out and not args.dry_run:
            save_result(result, args.out)
            print(json.dumps({"output": args.out, "features": result["features"],
                              "review_required": result["review_required"]}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        if preview_path is not None:
            preview_path.parent.mkdir(parents=True, exist_ok=True)
            with preview_path.open("xb") as stream:
                stream.write(preview)
    except (ValueError, OSError, ezdxf.DXFError, ValidationError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
