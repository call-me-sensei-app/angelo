========================
Reference & Fold Sandbox
========================

Reference Studio is Angelo's zero-setup 3D artist reference and quick-drape sandbox for studying hands,
live pose-coupled clothing folds, Notan light/shadow grouping, and Line Art contours across macOS,
Windows, and Linux.

Where to find it
================

* Chat bar :menuselection:`+ --> Model --> Reference Studio`
* 3D Viewport menu **View > Angelo > Model > Reference Studio**
* Studio Command Palette (**Character & Groom** dock) or ``F3 > Reference Studio``
* Inside **Garment Studio** when no avatar body is selected (**Spawn Mannequin** / **Reference Studio**)

Artist workflow
===============

1. **Hands mode**: spawn one or both rigged 16-bone hands in **Realistic**, **BJD**, or color-coded **Planar**
   block style (or select any existing rigged character), pick from **16 anatomical hand pose presets**
   (``Relaxed``, ``Open``, ``Flat``, ``Fist``, ``Point``, ``Victory``, ``OK``, ``Like``, ``Rock``, ``Gun``,
   ``Call Me``, ``Pinch``, ``Claw``, ``Cup Grip``, ``Pen Grip``, ``Blade``), and optionally fine-tune any
   digit's ``MCP`` / ``PIP`` / ``DIP`` flexion and spread or overall curl.
2. **Clothing: Tops & Bottoms mode**: click **Spawn & Drape** to stage a rigged studio mannequin (or dress
   your own selected character) wearing a **Shirt**, **Coat**, **Hoodie**, **Pleated Skirt**, **Long Skirt**,
   or **Trousers** in one step. Switch across **11 pose presets** (``Stand``, ``Hands on Hips``, ``Holding``,
   ``Reach``, ``Arm Up``, ``Twist``, ``Side Sit``, ``Knees Together``, ``Squat``, ``W-Sit``, ``Seiza``) while
   cloth physics automatically updates around the moving body colliders.
3. **Intuitive fabric & fold tools**: tune **Stiffness (Soft ↔ Crisp)**, **Creases (Round ↔ Sharp)**,
   **Fit**, **Unbutton Top (0–7)** on shirts, **Skirt Length**, and directional **Wind**, pull fabric live
   in the viewport with **Live Pull**, **Redrape**, or click **Save Fold** to capture any drape as a named
   Blender Shape Key.
4. **Study Shading, Lighting & Capture**: switch non-destructively between **Default**, **Notan** (2-tone
   value grouping with **Shadow Threshold**), and **Line Art** (paper + crease contours + clamped ink outline
   with **Line Width**), pick from **6 lighting presets** (``Rembrandt``, ``Side``, ``Front``, ``Top``,
   ``Under``, ``Backlight``), snap canonical camera views, and click **Capture PNG**.

Coding-agent API (``angelo_scene_program``)
===========================================

Three lean, orthogonal verbs expose the full workflow cleanly to coding agents:

* ``ref_sandbox_stage``: zero-setup creation of a rigged Reference Hand (``HANDS``) or rigged mannequin +
  draped garment (``TOPS`` / ``BOTTOMS``) — or dressing an existing ``body_object`` — with initial pose,
  macro fabric settings, study shading, and studio lighting.
* ``ref_sandbox_pose``: roll-invariant anatomical posing for hands (16 presets + finger overrides on any
  rig) or pose-coupled live cloth re-drape with ``stiffness``, ``creases``, ``wind_speed`` / ``wind_dir``,
  ``unbutton_top``, ``redrape``, and named fold Shape Key snapshots (``save_fold_name`` / ``load_fold_name``).
* ``ref_sandbox_look``: non-destructive ``DEFAULT`` / ``NOTAN`` / ``LINE_ART`` study shading, 6 lighting
  presets, canonical camera framing, and path-guarded PNG capture.
