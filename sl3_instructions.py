## sl3_instuctions.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.
#
# SightLine³ — In-App Instructions Content
# Copyright (C) 2025–2026 Momentum Creative Technology Inc.
#
# This module defines the authoritative, user-facing Instructions Manual content
# displayed within the SightLine³ Blender add-on.
#
# Design intent:
# - Centralize all instructional text in a single, maintainable location
# - Keep UI layout logic out of instructional content
# - Allow instructions to evolve independently of solver and UI code
# - Ensure the in-app manual always reflects the current SightLine³ workflow
#
# Architectural notes:
# - This module contains no Blender UI code
# - Content is exposed via structured data (SL3InstructionSection)
# - UI operators render this content verbatim; no logic or interpretation occurs here
#
# Workflow alignment:
# - Instructions reflect the current SightLine³ structure:
#   Setup → Solve → World Grounding (grouping) → Post-Solve Refinement
# - Legacy phases and deprecated tools are intentionally excluded
#
# Maintenance:
# - Update this file whenever workflow phases, terminology, or UX intent changes
# - Avoid hard-coding instructions elsewhere in the codebase
#
# See also:
# - sl3_ops.py (Instructions popup operator)
# - sl3_ui.py  (N-Panel layout and entry point)
#
# ------------------------------------------------------------------------------

from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class SL3InstructionSection:
    """A single section in the Instructions Manual."""
    title: str
    body: str


def get_instructions_v1() -> List[SL3InstructionSection]:
    """Return the current Instructions Manual content (Draft v2).

    Notes:
    - Text is written for in-app reading: short paragraphs, minimal jargon.
    - Assumes "World Grounding" is a grouping (not a standalone phase).
    """

    return [
        SL3InstructionSection(
            title="Overview",
            body=(
                "SightLine³ reconstructs a physically correct 3D camera from a single reference image "
                "using a visual, constraint-based workflow.\n\n"
                "The core model is TwinRay™ — paired perspective rays that let you align real image geometry "
                "to a mathematically valid camera.\n\n"
                "SightLine³ is designed to be:\n"
                "• Visual and verifiable\n"
                "• Incremental and correctable\n"
                "• Free of opaque numeric guesswork\n\n"
                "Work top-to-bottom. Each step builds on the last."
            ),
        ),
        SL3InstructionSection(
            title="Setup",
            body=(
                "Setup establishes the reference conditions required for a stable solve.\n\n"
                "Typical Setup steps:\n"
                "• Choose / confirm the active camera\n"
                "• Load and align the reference image\n"
                "• Establish a reference scale (if known)\n"
                "• Optionally select a Lens Preset as a *starting point*\n\n"
                "Goal: reasonable starting conditions — not perfection.\n"
                "If Setup is weak, later steps will feel unstable."
            ),
        ),
        SL3InstructionSection(
            title="Solve",
            body=(
                "Solve is where SightLine³ determines the camera’s orientation, position, and focal length.\n\n"
                "Using TwinRay guides, align dominant straight features in the image, such as:\n"
                "• Building edges\n"
                "• Road / curb lines\n"
                "• Rooflines, windows, door frames\n"
                "• Any real-world straight geometry\n\n"
                "As you adjust TwinRay alignment, the camera updates in real time.\n\n"
                "Important:\n"
                "• You are guiding the solve, not forcing it\n"
                "• Make small, deliberate corrections\n"
                "• Seek internal consistency across multiple features\n\n"
                "When the solve looks stable, you can apply Roll Trim (below) if needed, then lock the solve "
                "to prevent accidental changes."
            ),
        ),
        SL3InstructionSection(
            title="Post-Solve Refinement",
            body=(
                "Post-Solve Refinement allows you to re-frame and contextualize a completed solve "
                "without changing its underlying perspective.\n\n"

                "This stage is most often used to:\n"
                "• Re-center the world origin or target object\n"
                "• Align the scene to a meaningful location in the photo\n"
                "• Fine-tune camera placement for modeling or compositing\n\n"

                "Roll Trim (above Lock Solve in the UI) is a small *finishing* adjustment used when the solve is correct "
                "but the camera view feels slightly tilted for comfortable modeling.\n"
                "• Roll Trim does not re-run the solver\n"
                "• It rotates the camera about its viewing axis after the solve\n"
                "• Use it for small leveling / comfort tweaks — not for fixing a bad solve\n\n"

                "A key concept at this stage is the relationship between the solved camera and "
                "the image location used as ZBot in the TwinRay system.\n\n"

                "In most scenes, ZBot corresponds to a ground or floor level in the photograph. "
                "After the solve, camera Dollies are used to bring the world center (or target object origin) "
                "into alignment with this region of the image.\n\n"

                "Refinement tools include:\n"
                "• Camera Dollies (X / Y / Z and Zoom Dolly)\n"
                "• Lens Micro Adjust\n\n"

                "Guidelines:\n"
                "• Use Dollies to reposition the camera relative to the solved perspective\n"
                "• Do not use Dollies to correct perspective errors\n"
                "• If large adjustments are required, return to the Solve stage\n\n"

                "Post-Solve Refinement is about *context and placement*, not re-solving. "
                "When used correctly, it allows the solved camera to sit naturally within "
                "the intended scene scale and orientation."
            ),
        ),
        SL3InstructionSection(
            title="General Guidance",
            body=(
                "• Work top-to-bottom through the UI\n"
                "• Prefer straight, dominant features over minor details\n"
                "• Use multiple features to validate the solve\n"
                "• Apply Roll Trim only as a small finishing adjustment\n"
                "• Lock early once stable, unlock only when needed\n"
                "• If anything feels unstable, step back one section\n\n"
                "Accuracy emerges from clarity, not speed."
            ),
        ),
    ]


def get_instructions_index_map() -> List[str]:
    """Return a compact index map for UI hints, e.g. '0: Overview'."""
    sections = get_instructions_v1()
    return [f"{i}: {s.title}" for i, s in enumerate(sections)]
