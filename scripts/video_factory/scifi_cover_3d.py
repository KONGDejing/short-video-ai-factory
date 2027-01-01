#!/usr/bin/env python3
"""Blender 3.0 Cycles PBR ray-traced 3D sci-fi macro cover background renderer."""
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

BLENDER_BIN = Path(
    os.environ.get('BLENDER_BIN')
    or shutil.which('blender')
    or (Path(__file__).resolve().parents[2] / '.factory-tools/bin/blender')
)

BLENDER_SCRIPT = r'''
import bpy
import bmesh
import math
import random
import sys

argv = sys.argv[sys.argv.index("--") + 1:]
ep = str(argv[0])
out_png = str(argv[1])

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 56
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.02
try:
    scene.cycles.use_denoising = True
except Exception:
    pass
scene.cycles.max_bounces = 6
scene.cycles.glossy_bounces = 4
scene.cycles.transmission_bounces = 4

scene.render.resolution_x = 1080
scene.render.resolution_y = 1920
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.render.filepath = out_png

# World: pitch-dark sci-fi obsidian studio
world = bpy.data.worlds.new("StudioWorld")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs[0].default_value = (0.004, 0.008, 0.018, 1.0)
    bg.inputs[1].default_value = 0.45

def make_mat(name, base=(0.05, 0.07, 0.10), metallic=0.85, roughness=0.22,
             emit=None, emit_strength=0.0, transmission=0.0, ior=1.48):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*base, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Anisotropic" in bsdf.inputs:
        bsdf.inputs["Anisotropic"].default_value = 0.45 if metallic > 0.7 else 0.0
    if "Transmission" in bsdf.inputs and transmission > 0:
        bsdf.inputs["Transmission"].default_value = transmission
        bsdf.inputs["IOR"].default_value = ior
    if emit is not None and "Emission" in bsdf.inputs:
        bsdf.inputs["Emission"].default_value = (*emit, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emit_strength
    return m

def add_bevel(obj, width=0.018, segments=2):
    mod = obj.modifiers.new("Bevel", 'BEVEL')
    mod.width = width
    mod.segments = segments
    mod.limit_method = 'ANGLE'

def add_box(name, loc, scale, mat, rot=(0, 0, 0), bevel=0.016):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel > 0:
        add_bevel(o, width=bevel, segments=2)
    o.data.materials.append(mat)
    return o

def add_cyl(name, loc, radius, depth, mat, rot=(0, 0, 0), verts=64, bevel=0.012):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    if bevel > 0:
        add_bevel(o, width=bevel, segments=2)
    for poly in o.data.polygons:
        poly.use_smooth = True
    o.data.materials.append(mat)
    return o

def add_area_light(name, loc, rot_deg, energy, color, size_x, size_y):
    ld = bpy.data.lights.new(name=name, type='AREA')
    ld.energy = energy
    ld.color = color
    ld.shape = 'RECTANGLE'
    ld.size = size_x
    ld.size_y = size_y
    lo = bpy.data.objects.new(name=name, object_data=ld)
    scene.collection.objects.link(lo)
    lo.location = loc
    lo.rotation_euler = tuple(math.radians(a) for a in rot_deg)
    return lo

# Camera framed so y=0..42% is pure dark studio negative space and y=44%..78% is the blazing hero zone!
cam_data = bpy.data.cameras.new("HeroCam")
cam_data.lens = 56.0
cam_data.dof.use_dof = True
cam_data.dof.aperture_fstop = 2.8
cam_obj = bpy.data.objects.new("HeroCam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
cam_obj.location = (0.0, -7.25, 3.35)
# Tilt slightly upward so objects near z=0..1.4 project into lower-middle half of vertical 9:16 frame
cam_obj.rotation_euler = (math.radians(74.5), 0.0, 0.0)

focus_empty = bpy.data.objects.new("FocusTarget", None)
scene.collection.objects.link(focus_empty)
focus_empty.location = (0.0, -0.2, 0.35)
cam_data.dof.focus_object = focus_empty

# Materials
m_obsidian = make_mat("ObsidianBench", base=(0.014, 0.020, 0.032), metallic=0.92, roughness=0.14)
m_dark_ti  = make_mat("DarkTitanium", base=(0.045, 0.058, 0.082), metallic=0.94, roughness=0.20)
m_steel    = make_mat("BrushedSteel", base=(0.24, 0.29, 0.36), metallic=0.96, roughness=0.16)
m_copper   = make_mat("BrushedCopper", base=(0.86, 0.38, 0.12), metallic=0.97, roughness=0.17)
m_gold     = make_mat("GoldContact", base=(0.98, 0.72, 0.20), metallic=0.98, roughness=0.13)
m_silicon  = make_mat("MirrorSilicon", base=(0.06, 0.18, 0.28), metallic=0.98, roughness=0.04)
m_cyan_em  = make_mat("CyanLaser", base=(0.05, 0.85, 1.0), metallic=0.1, roughness=0.1, emit=(0.04, 0.82, 1.0), emit_strength=17.0)
m_amber_em = make_mat("AmberCore", base=(1.0, 0.45, 0.06), metallic=0.1, roughness=0.1, emit=(1.0, 0.40, 0.04), emit_strength=16.0)
m_red_em   = make_mat("CrimsonLaser", base=(1.0, 0.12, 0.05), metallic=0.1, roughness=0.1, emit=(1.0, 0.10, 0.03), emit_strength=19.0)
m_ice_em   = make_mat("IceWhite", base=(0.75, 0.96, 1.0), metallic=0.1, roughness=0.1, emit=(0.68, 0.94, 1.0), emit_strength=11.0)
m_glass    = make_mat("QuartzGlass", base=(0.78, 0.95, 1.0), metallic=0.0, roughness=0.03, transmission=0.94, ior=1.52)

# Dark backdrop wall far behind so upper 42% never catches stray highlights
m_matte_bg = make_mat("MatteBlack", base=(0.003, 0.006, 0.013), metallic=0.0, roughness=0.95)
add_box("StudioWall", (0, 8.5, 4.0), (24.0, 0.3, 18.0), m_matte_bg, bevel=0)

# Reflective obsidian optical floor bench + recessed glowing sci-fi grid lines
add_box("OpticalFloor", (0, 0.4, -0.58), (12.0, 10.5, 0.24), m_obsidian, bevel=0.02)
for gx in range(-6, 7):
    col_m = m_cyan_em if gx < 0 else (m_amber_em if gx > 0 else m_ice_em)
    add_box(f"GridX_{gx}", (gx * 0.56, -0.4, -0.456), (0.012, 6.2, 0.006), col_m, bevel=0)
for gy in range(-4, 5):
    col_m = m_cyan_em if gy % 2 == 0 else m_dark_ti
    add_box(f"GridY_{gy}", (0.0, gy * 0.62 - 0.3, -0.457), (7.2, 0.010, 0.005), col_m, bevel=0)

rng = random.Random(20270101 + int(ep))

if ep == '2':
    # Raised dual battle pedestal
    add_box("MainPedestal", (0.0, 0.15, -0.34), (4.65, 3.05, 0.26), m_dark_ti, bevel=0.03)
    add_box("PedestalTrim", (0.0, -1.38, -0.33), (4.50, 0.04, 0.05), m_steel, bevel=0.008)

    # LEFT HERO: Custom AI ASIC + Rainbow 300mm Wafer Disc + 8 HBM4 Towers
    # Angled 300mm iridescent silicon wafer behind custom ASIC
    wafer_rot = (math.radians(52), math.radians(-14), math.radians(16))
    add_cyl("WaferDisc", (-1.25, 0.68, 0.55), 1.18, 0.045, m_silicon, rot=wafer_rot, verts=96, bevel=0.008)
    add_cyl("WaferRim", (-1.25, 0.68, 0.55), 1.21, 0.025, m_cyan_em, rot=wafer_rot, verts=96, bevel=0.004)
    # Wafer micro-dies catching cyan/gold iridescence
    m_die_a = make_mat("DieIridescentA", base=(0.10, 0.72, 0.95), metallic=0.98, roughness=0.07)
    m_die_b = make_mat("DieIridescentB", base=(0.20, 0.92, 0.74), metallic=0.98, roughness=0.08)
    m_die_c = make_mat("DieIridescentC", base=(0.95, 0.74, 0.24), metallic=0.98, roughness=0.09)
    die_mats = [m_die_a, m_die_b, m_die_c]

    # 2.5D Interposer package foreground left
    asic_center = (-1.12, -0.22, -0.12)
    asic_rot = (math.radians(8), math.radians(6), math.radians(-14))
    add_box("InterposerSubstrate", asic_center, (1.88, 1.56, 0.16), m_dark_ti, rot=asic_rot, bevel=0.022)
    add_box("SiliconInterposer", (-1.12, -0.22, 0.01), (1.62, 1.32, 0.08), m_silicon, rot=asic_rot, bevel=0.014)
    # Central gleaming Custom TPU/ASIC Tensor Die
    add_box("CustomASICDie", (-1.12, -0.22, 0.13), (0.82, 0.74, 0.15), m_silicon, rot=asic_rot, bevel=0.018)
    add_box("ASICGlowFrame", (-1.12, -0.22, 0.065), (0.88, 0.80, 0.025), m_cyan_em, rot=asic_rot, bevel=0.004)
    # Glowing systolic matrix grid on top of ASIC die
    for r_i in range(-2, 3):
        for c_i in range(-2, 3):
            dm = die_mats[(r_i + c_i) % 3]
            add_box(f"SystolicTile_{r_i}_{c_i}",
                    (-1.12 + c_i * 0.14, -0.22 + r_i * 0.12, 0.215),
                    (0.105, 0.092, 0.022), dm, rot=asic_rot, bevel=0.004)
    # 8 HBM4 12-Hi memory stacks flanking the custom ASIC (4 left, 4 right)
    for side_s in (-0.60, 0.60):
        for h_i in range(4):
            hx = -1.12 + side_s * math.cos(math.radians(-14)) - (-0.42 + h_i * 0.28) * math.sin(math.radians(-14))
            hy = -0.22 + side_s * math.sin(math.radians(-14)) + (-0.42 + h_i * 0.28) * math.cos(math.radians(-14))
            for layer in range(4):
                lz = 0.07 + layer * 0.052
                add_box(f"HBM_{side_s}_{h_i}_{layer}", (hx, hy, lz), (0.24, 0.21, 0.036), m_dark_ti, rot=asic_rot, bevel=0.005)
                gm = m_gold if layer % 2 == 0 else m_cyan_em
                add_box(f"HBMBump_{side_s}_{h_i}_{layer}", (hx, hy, lz - 0.021), (0.22, 0.19, 0.010), gm, rot=asic_rot, bevel=0)

    # RIGHT HERO: Massive Liquid-Cooled Rubin GPU Super-Accelerator Module
    gpu_rot = (math.radians(7), math.radians(-8), math.radians(15))
    gx0, gy0 = 1.15, -0.10
    add_box("GPUChassis", (gx0, gy0, 0.22), (1.92, 1.48, 0.78), m_dark_ti, rot=gpu_rot, bevel=0.032)
    add_box("GPUTopArmor", (gx0, gy0, 0.64), (1.82, 1.36, 0.10), m_steel, rot=gpu_rot, bevel=0.018)
    # 16 precision CNC brushed copper heatsink fins visible across front face
    for f_i in range(-7, 8):
        if abs(f_i) <= 2:
            continue  # leave center open for molten-amber reactor ring
        off_local = f_i * 0.108
        fx = gx0 + off_local * math.cos(math.radians(15))
        fy = gy0 + off_local * math.sin(math.radians(15)) - 0.04
        add_box(f"CopperFin_{f_i}", (fx, fy, 0.23), (0.042, 1.42, 0.64), m_copper, rot=gpu_rot, bevel=0.007)
    # Molten-amber GPU Tensor Core Reactor Ring on front face
    ring_loc = (gx0 + 0.18 * math.sin(math.radians(15)), gy0 - 0.68 * math.cos(math.radians(15)), 0.24)
    ring_rot = (math.radians(97), math.radians(-8), math.radians(15))
    add_cyl("GPUCoreBezel", ring_loc, 0.34, 0.18, m_copper, rot=ring_rot, verts=64, bevel=0.015)
    add_cyl("GPUCoreInner", ring_loc, 0.25, 0.21, m_obsidian, rot=ring_rot, verts=64, bevel=0.01)
    add_cyl("GPUCoreGlow", ring_loc, 0.19, 0.23, m_amber_em, rot=ring_rot, verts=64, bevel=0.006)
    add_cyl("GPUCoreGlass", ring_loc, 0.24, 0.24, m_glass, rot=ring_rot, verts=64, bevel=0.005)
    # Dual quartz liquid-cooling tubes above GPU with glowing coolant cores
    for t_i, tz in enumerate((0.76, 0.90)):
        add_cyl(f"CoolantGlass_{t_i}", (gx0 + 0.05, gy0 + 0.12, tz), 0.055, 1.72, m_glass,
                rot=(0, math.radians(84), math.radians(15)), verts=36, bevel=0)
        cm = m_amber_em if t_i == 0 else m_cyan_em
        add_cyl(f"CoolantCore_{t_i}", (gx0 + 0.05, gy0 + 0.12, tz), 0.024, 1.68, cm,
                rot=(0, math.radians(84), math.radians(15)), verts=24, bevel=0)

    # CENTER CLASH: High-speed glowing optical busbars & holographic energy nexus
    for b_i in range(6):
        by = -0.58 + b_i * 0.17
        bm = m_cyan_em if b_i % 2 == 0 else m_amber_em
        add_box(f"BusTrace_{b_i}", (0.0, by, -0.17), (0.95, 0.026, 0.024), bm, bevel=0.004)
    # Floating holographic energy prism in center gap
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.19, location=(-0.02, -0.15, 0.44))
    orb = bpy.context.active_object
    orb.data.materials.append(m_glass)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.09, location=(-0.02, -0.15, 0.44))
    orb_in = bpy.context.active_object
    orb_in.data.materials.append(m_ice_em)

    # Bokeh sci-fi data pillars in deep background (strictly below z=1.15 so top 42% stays pure black)
    for k in range(18):
        bx = rng.uniform(-3.2, 3.2)
        by = rng.uniform(1.6, 3.8)
        bh = rng.uniform(0.18, 0.65)
        bm = m_cyan_em if bx < 0 else m_amber_em
        add_box(f"BgNode_{k}", (bx, by, -0.35 + bh * 0.5), (0.04, 0.04, bh), bm, bevel=0)

    # Dramatic Cinema Rim & Key Lights
    add_area_light("CyanRimLeft", (-3.8, -1.6, 1.45), (62, -46, -35), 420.0, (0.08, 0.82, 1.0), 2.2, 1.8)
    add_area_light("AmberRimRight", (3.8, -1.5, 1.55), (60, 46, 35), 460.0, (1.0, 0.48, 0.10), 2.2, 1.8)
    add_area_light("TopSpecKey", (0.0, -2.2, 2.85), (36, 0, 0), 260.0, (0.86, 0.93, 1.0), 3.0, 1.4)

else:
    # EPISODE 3: Destructive Cyber-Guillotine Slicing Rare Gold-Leaf Tome -> Locked AI Server Monopoly Vault
    m_leather = make_mat("RareLeather", base=(0.18, 0.05, 0.03), metallic=0.15, roughness=0.42)
    m_parchment = make_mat("AgedParchment", base=(0.88, 0.78, 0.56), metallic=0.04, roughness=0.52)
    m_gold_page = make_mat("GoldLeafGlow", base=(1.0, 0.78, 0.28), metallic=0.85, roughness=0.18, emit=(1.0, 0.62, 0.14), emit_strength=3.5)

    add_box("AltarPedestal", (-0.55, -0.15, -0.34), (3.4, 2.6, 0.28), m_dark_ti, bevel=0.03)

    # Left/Center Hero: Antique gold-tooled rare tome laid on industrial optical guillotine bed
    book_rot = (math.radians(10), math.radians(-5), math.radians(-16))
    bx0, by0 = -0.78, -0.26
    add_box("BookCoverBot", (bx0, by0, -0.14), (1.72, 1.32, 0.07), m_leather, rot=book_rot, bevel=0.015)
    add_box("BookSpineSevered", (bx0 - 0.96, by0 + 0.18, -0.06), (0.22, 1.34, 0.28), m_leather,
            rot=(math.radians(18), math.radians(-22), math.radians(-28)), bevel=0.02)
    add_box("SpineGoldBand", (bx0 - 0.95, by0 + 0.18, 0.09), (0.18, 1.26, 0.03), m_gold,
            rot=(math.radians(18), math.radians(-22), math.radians(-28)), bevel=0.005)
    # Thick gilded page block sliced in half
    for p_i in range(9):
        pz = -0.08 + p_i * 0.024
        pm = m_gold_page if p_i in (0, 4, 8) else m_parchment
        add_box(f"PageStack_{p_i}", (bx0 + 0.05, by0, pz), (1.52, 1.20, 0.018), pm, rot=book_rot, bevel=0.003)

    # Heavy Industrial Titanium Guillotine Frame & Angled Mirror-Steel Blade + Crimson Laser Plane
    add_box("GuillotinePillarL", (bx0 - 0.76, by0 - 0.55, 0.45), (0.16, 0.18, 1.32), m_dark_ti, bevel=0.018)
    add_box("GuillotinePillarR", (bx0 - 0.52, by0 + 0.72, 0.45), (0.16, 0.18, 1.32), m_dark_ti, bevel=0.018)
    add_box("GuillotineCrossbar", (bx0 - 0.64, by0 + 0.08, 1.05), (0.22, 1.52, 0.18), m_steel,
            rot=(0, 0, math.radians(-11)), bevel=0.02)
    # Angled bevel steel blade descending onto book spine
    add_box("GuillotineBlade", (bx0 - 0.64, by0 + 0.08, 0.48), (0.045, 1.36, 0.62), m_steel,
            rot=(math.radians(8), 0, math.radians(-11)), bevel=0.008)
    # Intense crimson laser guillotine cutting beam & cyan optical scanner sweep
    add_box("CrimsonCutBeam", (bx0 - 0.63, by0 + 0.08, 0.12), (0.022, 1.48, 0.18), m_red_em,
            rot=(0, 0, math.radians(-11)), bevel=0.003)
    add_box("CyanScanBar", (bx0 + 0.18, by0 - 0.02, 0.34), (0.05, 1.38, 0.04), m_cyan_em,
            rot=book_rot, bevel=0.005)

    # Floating severed pages dissolving into glowing cyan/gold data cubes siphoned into the AI Vault
    for f_i in range(14):
        t = f_i / 13.0
        fx = -0.55 + t * 1.75 + math.sin(f_i * 1.7) * 0.12
        fy = -0.22 + t * 0.32 + math.cos(f_i * 1.3) * 0.16
        fz = 0.22 + math.sin(t * math.pi) * 0.58 + (f_i % 3) * 0.06
        if f_i < 6:
            # Torn glowing golden manuscript pages lifting into the air
            add_box(f"TornPage_{f_i}", (fx, fy, fz), (0.34 - t * 0.14, 0.26 - t * 0.10, 0.012),
                    m_gold_page if f_i % 2 == 0 else m_parchment,
                    rot=(math.radians(22 + f_i * 14), math.radians(-28 + f_i * 9), math.radians(15 * f_i)),
                    bevel=0.002)
        else:
            # Crystallized locked data cubes entering the proprietary AI monolith
            cm = m_cyan_em if f_i % 2 == 0 else m_red_em
            sz = 0.075 + (f_i % 3) * 0.022
            add_box(f"DataCube_{f_i}", (fx, fy, fz), (sz, sz, sz), cm,
                    rot=(f_i * 0.4, f_i * 0.6, f_i * 0.3), bevel=0.008)

    # RIGHT HERO: Monolithic Black AI Knowledge Vault Server Tower with Armored Glass & Lock Ring
    vx0, vy0 = 1.32, 0.12
    v_rot = (math.radians(4), math.radians(-6), math.radians(18))
    add_box("VaultMonolith", (vx0, vy0, 0.42), (1.42, 1.32, 1.68), m_obsidian, rot=v_rot, bevel=0.032)
    add_box("VaultArmorFrame", (vx0, vy0, 0.42), (1.48, 1.38, 0.12), m_dark_ti, rot=v_rot, bevel=0.02)
    for b_idx in range(8):
        bz = -0.22 + b_idx * 0.18
        bm = m_cyan_em if b_idx % 3 != 0 else m_red_em
        add_box(f"VaultBlade_{b_idx}", (vx0 - 0.05, vy0 - 0.56, bz), (1.08, 0.18, 0.035), bm, rot=v_rot, bevel=0.004)
    # Glowing Crimson/Gold Proprietary Lock Ring on Vault Front
    vring_loc = (vx0 - 0.18, vy0 - 0.66, 0.48)
    vring_rot = (math.radians(94), math.radians(-6), math.radians(18))
    add_cyl("VaultLockOuter", vring_loc, 0.36, 0.14, m_gold, rot=vring_rot, verts=64, bevel=0.014)
    add_cyl("VaultLockGlow", vring_loc, 0.27, 0.17, m_red_em, rot=vring_rot, verts=64, bevel=0.006)
    add_cyl("VaultShieldGlass", vring_loc, 0.33, 0.19, m_glass, rot=vring_rot, verts=64, bevel=0.005)

    add_area_light("CrimsonRimLeft", (-3.8, -1.6, 1.5), (62, -46, -35), 440.0, (1.0, 0.24, 0.10), 2.2, 1.8)
    add_area_light("CyanVaultRight", (3.8, -1.4, 1.6), (60, 46, 35), 430.0, (0.08, 0.80, 1.0), 2.2, 1.8)
    add_area_light("WarmBookKey", (-0.6, -2.4, 2.7), (38, -8, 0), 280.0, (1.0, 0.88, 0.72), 2.6, 1.4)

# Compositor: subtle sci-fi Fog Glow bloom
scene.use_nodes = True
tree = scene.node_tree
for n in list(tree.nodes):
    tree.nodes.remove(n)
rl = tree.nodes.new('CompositorNodeRLayers')
glare = tree.nodes.new('CompositorNodeGlare')
glare.glare_type = 'FOG_GLOW'
glare.quality = 'HIGH'
glare.threshold = 0.85
glare.size = 7
comp = tree.nodes.new('CompositorNodeComposite')
tree.links.new(rl.outputs['Image'], glare.inputs['Image'])
tree.links.new(glare.outputs['Image'], comp.inputs['Image'])

bpy.ops.render.render(write_still=True)
print("BLENDER_CYCLES_COVER_DONE", ep, out_png)
'''


def render_scifi_base(ep: str, out_png: Path) -> Path:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    script_file = out_png.parent / f'_blender_cover_ep{ep}.py'
    script_file.write_text(BLENDER_SCRIPT, encoding='utf-8')
    try:
        cmd = [
            str(BLENDER_BIN), '-b', '--factory-startup',
            '-P', str(script_file), '--', str(ep), str(out_png),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0 or not out_png.is_file():
            raise RuntimeError(f'Blender Cycles cover failed ({res.returncode}): {res.stderr[-800:]}\n{res.stdout[-800:]}')
    finally:
        script_file.unlink(missing_ok=True)
    return out_png


if __name__ == '__main__':
    ep_arg = sys.argv[1]
    dst_arg = Path(sys.argv[2])
    render_scifi_base(ep_arg, dst_arg)
