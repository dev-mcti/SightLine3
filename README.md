SightLine3 — TwinRay™ Camera Solver for Blender

SightLine³ is a precision camera-matching Blender Extension built on the proprietary TwinRay™ Perspective System.

It reconstructs a physically plausible 3D camera from a single reference image by converting visible perspective structure into explicit geometric constraints. The system prioritizes structural accuracy, repeatability, and world alignment over loose visual approximation.

Developed by Momentum Creative Technology Inc.
Licensed under GPL-3.0-or-later.

Overview

SightLine³ solves for:

Camera position

Camera orientation

Focal length

Principal point alignment

World scale consistency

The extension is designed for workflows where perspective integrity matters:

Architectural visualization

Set extensions and VFX integration

Perspective-critical modeling

Scene reconstruction from photography

Measured object placement

SightLine³ treats perspective as geometry — not guesswork.

Core Concepts
TwinRay™ Paired Ray System

Perspective directions are defined using structured, shared ray families rather than independent vanishing guides. This reduces ambiguity and introduces measurable geometric relationships into the solve.

Shared Anchors

Primary axes originate from a common world reference (ZBot / ZTop in Basic Mode). This enforces coherence across X, Y, and Z constraints.

Vanishing Point Construction

VPx, VPy, and VPz are derived from consistent ray families, forming the backbone of camera orientation and focal length computation.

World Grounding

A known vertical baseline (Z height) provides absolute scale context, converting ratio-only perspective into distance-aware reconstruction.

Stability Contracts

The solver includes safeguards to prevent horizon flips, camera inversion, and unstable transitions in ill-conditioned scenarios.

How It Differs from Approximation-Based Solvers

Many camera-matching tools rely on visually aligning freeform vanishing guides and adjusting camera sliders until the result “looks correct.”

SightLine³ instead:

Enforces paired structural ray relationships

Anchors axes to shared world references

Solves focal length from orthogonality constraints

Treats principal point as a first-class variable

Prefers visible disagreement over silent instability

The result prioritizes geometric consistency and repeatability over rapid approximation.

High-Level Solve Model

At a conceptual level, the solve follows this structure:

Establish TwinRay structural anchors

Define X, Y, and Z ray families

Derive vanishing points from coherent line intersections

Solve camera rotation from vanishing geometry

Compute focal length via orthogonality constraints

Apply anchor constraints to determine camera position

Stabilize principal point and enforce consistency

No photogrammetry.
No machine learning inference.
Pure constraint-driven projective geometry.

Features

TwinRay™ structured perspective system

Basic Mode Z-post grounding

Optional Z vertical assist guides

VP target diagnostics

Camera distance parameterization

Structure height parameterization

Lens preset mapping (guidance, not hard limits)

Multi-image validation workflows

Blender-native UI integration

Installation

SightLine³ is a Blender Extension-type add-on.

Install via ZIP (Manual)

Download the repository as a ZIP

In Blender:
Edit → Preferences → Extensions

Click the menu (⋮) → Install from Disk…

Select the ZIP file

Enable “SightLine3”

Install via Source (Development)

Clone the repository into your Blender extensions directory:

git clone <repository-url> SightLine3


Then enable it from:

Edit → Preferences → Extensions

SightLine³ follows Blender’s extension manifest structure (blender_manifest.toml) and relies exclusively on Blender’s public Python API.

Development Status

Public initial release.
Actively maintained.
UI refinements and workflow expansion ongoing.

License

SightLine³ is released under the GNU General Public License v3.0 or later (GPL-3.0-or-later).

You are free to:

Use the software for any purpose

Study how it works

Modify it

Redistribute it under the same license terms

See LICENSE.txt for the full license text.

Trademarks

SightLine³

TwinRay™

These names may be used to refer to the software but may not be used to imply endorsement or official affiliation without permission.

Blender is a trademark of the Blender Foundation.
