\# SightLine³ — Developer Notes

SightLine³ is a Blender add-on for reconstructing a physically correct 3D camera  
from a single reference image using a visual, constraint-based workflow.

The core of the system is \*\*TwinRay™\*\*, a paired-ray perspective model designed to make  
camera solving understandable, verifiable, and repeatable.

This document is intended for developers, contributors, and technically curious users.

---

\## What It Does

SightLine³ allows users to align TwinRay™ guides to structured geometry

in a reference image, solve a physically grounded camera,

and generate a Blender camera positioned and scaled to match the scene.

---

\## Project Structure

Core modules:

\- `sl3\_ui.py`  
User interface layout only. No solver logic lives here.

\- `sl3\_ops.py`  
Operators, modal tools, and interaction logic (TwinRay editing, dollies, micro adjust).

\- `sl3\_state.py`  
PropertyGroups, per-camera state, workflow gating, and UI state.

\- `sl3\_solve.py`  
Core math and solve orchestration.

\- `sl3\_math.py`  
Low-level mathematical helpers and geometric calculations.

\- `sl3\_draw.py`  
Viewport drawing (guides, rays, overlays).

\- `sl3\_instructions.py`  
Authoritative in-app Instructions Manual content.

---

\## Architectural Principles

SightLine³ follows a few strict design rules:

\- \*\*Separation of concerns\*\*  
- UI never performs math  
- Math never touches UI  
- Instructions are data, not logic

\- \*\*Per-camera state\*\*  
- All solve-related data is stored on the camera  
- Multi-camera scenes are first-class citizens

\- \*\*Visual correctness over numeric guesswork\*\*  
- Users guide the solve visually  
- Numeric inputs are secondary and contextual

\- \*\*Workflow gating\*\*  
- Destructive actions are disabled when Solve Lock is enabled  
- Later-stage tools do not replace earlier-stage responsibilities

---

\## Development Notes

\- Blender version target: 4.4+  
- Tested against Blender 4.4 and newer  
- No external Python dependencies  
- Uses Blender-native operators and PropertyGroups only

When modifying the add-on:  
- Avoid introducing hidden state  
- Avoid silent solver resets  
- Preserve backward compatibility where feasible

---

\## Status

SightLine³ is considered \*\*general public ready\*\*.  
Packaging, documentation polish, and distribution are the remaining steps.

