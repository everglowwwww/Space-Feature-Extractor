#!/usr/bin/env python3
"""Blender draft consumer. No furniture/material design or legacy generator reuse.

blender -b --python scripts/preview_prototype_shell.py -- \
  --parameters /path/prototype_parameters.json --out /new/folder --allow-draft
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parameters", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--allow-draft", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    package = json.loads(args.parameters.read_text(encoding="utf-8"))
    if package.get("schema_version") != "1.0-draft" or not args.allow_draft:
        raise ValueError("This consumer supports 1.0-draft previews only; explicitly pass --allow-draft")
    if args.out.exists():
        raise ValueError("Output exists; choose a new output directory")
    g = package["geometry"]
    if g["shape"] != "rectangle" or g["unit"] != "m":
        raise ValueError("Preview requires a rectangle in metres")
    length, width, height = (g[k] for k in ("length_m", "width_m", "clear_height_m"))
    opening = g["open_boundary_total_length_m"]
    if not all(math.isfinite(v) and v > 0 for v in (length, width, height)):
        raise ValueError("Invalid dimensions")
    perimeter_target = 2*(length + width)
    if not math.isfinite(opening) or not 0 <= opening <= perimeter_target:
        raise ValueError("Open boundary total exceeds perimeter")
    expected = [[0, 0], [length, 0], [length, width], [0, width], [0, 0]]
    if g["outline_xy_m"] != expected:
        raise ValueError("Outline/dimensions differ; refusing implicit replacement")
    # All required preview assumptions are recorded in the output, not adopted in input JSON.
    import bpy
    from mathutils import Vector
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene["status"] = "DRAFT - preview only, design unconfirmed"
    scene["prototype_id"] = package["prototype_id"]

    def face(name, vertices, color):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], [list(range(len(vertices)))])
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.color = color
        return obj

    floor = face("Draft_inner_floor", [(0, 0, 0), (length, 0, 0),
                                       (length, width, 0), (0, width, 0)], (.78, .81, .84, 1))
    # A contiguous perimeter interval, centered on the south midpoint. If longer
    # than the south side, it wraps around the adjacent corners rather than clips.
    start = (length/2 - opening/2) % perimeter_target
    end = start + opening
    opened = [(start, min(end, perimeter_target))]
    if end > perimeter_target:
        opened.append((0, end-perimeter_target))
    sides = [(0, length, (0, 0), (1, 0)),
             (length, length+width, (length, 0), (0, 1)),
             (length+width, 2*length+width, (length, width), (-1, 0)),
             (2*length+width, perimeter_target, (0, width), (0, -1))]
    edges, open_edges = [], []
    for low, high, origin, direction in sides:
        cuts = sorted({low, high, *[max(low, min(high, v)) for pair in opened for v in pair]})
        for u, v in zip(cuts, cuts[1:]):
            if v-u < 1e-10:
                continue
            p = tuple(origin[i]+direction[i]*(u-low) for i in (0, 1))
            q = tuple(origin[i]+direction[i]*(v-low) for i in (0, 1))
            destination = open_edges if any(a <= (u+v)/2 <= b for a, b in opened) else edges
            destination.append((p, q))
    walls = []
    for i, (p, q) in enumerate(edges):
        walls.append(face(f"Draft_wall_plane_{i:02d}", [(*p, 0), (*q, 0), (*q, height), (*p, height)],
                          (.45, .60, .70, 1)))
    # Dashed orange reference: open boundary is visible but is not a wall.
    dash = max(.06, length / 90)
    for p, q in open_edges:
        span = math.dist(p, q)
        direction = tuple((q[i]-p[i])/span for i in (0, 1))
        normal = (-direction[1]*.025, direction[0]*.025)
        x = 0
        while x < span:
            endpoints = [tuple(p[i]+direction[i]*d for i in (0, 1)) for d in (x, min(x+dash, span))]
            vertices = [(endpoints[e][0]+sign*normal[0], endpoints[e][1]+sign*normal[1], .012)
                        for e, sign in ((0, -1), (1, -1), (1, 1), (0, 1))]
            face("Open_boundary_reference", vertices, (1, .48, .08, 1))
            x += 2*dash

    bpy.context.view_layer.update()
    coords = [floor.matrix_world @ v.co for v in floor.data.vertices]
    actual_length = max(v.x for v in coords)-min(v.x for v in coords)
    actual_width = max(v.y for v in coords)-min(v.y for v in coords)
    wall_length = sum((obj.data.vertices[1].co - obj.data.vertices[0].co).length for obj in walls)
    actual_height = max((v.co.z for obj in walls for v in obj.data.vertices), default=height)
    perimeter = 2*(actual_length + actual_width)
    actual_enclosure = wall_length/perimeter
    actual_area = sum(p.area for p in floor.data.polygons)
    checks = {"area_m2": actual_area, "length_m": actual_length, "width_m": actual_width,
              "clear_height_m": actual_height, "length_width_ratio": actual_length/actual_width,
              "enclosure_ratio": actual_enclosure, "open_boundary_total_length_m": perimeter-wall_length}
    targets = {"area_m2": g["target_area_m2"], "length_m": length, "width_m": width,
               "clear_height_m": height, "length_width_ratio": length/width,
               "enclosure_ratio": g["target_enclosure"], "open_boundary_total_length_m": opening}
    deviations = {k: checks[k]-targets[k] for k in checks}
    # Numerical mesh tolerance, not a researcher-approved experimental tolerance.
    if any(abs(deviations[k]) > 1e-4 * max(1, abs(targets[k])) for k in checks):
        raise ValueError(f"Mesh regression check failed: {deviations}")

    bpy.ops.object.camera_add(location=(length*1.2, -width*1.45, max(length, width)*1.2))
    camera = bpy.context.object
    target = Vector((length/2, width/2, height*.3))
    camera.rotation_euler = (target-camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = max(length, width)*1.65
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.display.shading.background_type = "WORLD"
    scene.world.color = (1, 1, 1)
    scene.render.resolution_x, scene.render.resolution_y = 1200, 900
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    args.out.mkdir(parents=True)
    check = {"status": "draft_preview", "prototype_id": package["prototype_id"],
             "parameters_sha256": hashlib.sha256(args.parameters.read_bytes()).hexdigest(),
             "consumer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             "blender_version": bpy.app.version_string,
             "mesh_checks": checks, "targets": targets, "deviations": deviations,
             "numerical_check_passed": True, "ready_for_experiment": False,
             "preview_assumptions": ["Contiguous full-height open boundary centered on south midpoint, wrapping adjacent sides if necessary; visualization only.",
                                     "Zero-thickness wall planes; no windows, ceiling or fixed structures.",
                                     "Neutral viewport colors, not approved materials or lighting.",
                                     "Numerical checks do not validate real-world measurements or design."]}
    (args.out / "model_check.json").write_text(json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8")
    bpy.ops.wm.save_as_mainfile(filepath=str((args.out / "draft_shell.blend").resolve()))
    scene.render.filepath = str((args.out / "draft_shell.png").resolve())
    bpy.ops.render.render(write_still=True)
    print(json.dumps(check, ensure_ascii=False))


if __name__ == "__main__":
    main()
