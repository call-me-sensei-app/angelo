<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: MIT -->

# AngeloRender Unreal Engine 5.9 Bridge

MIT-licensed Python helper staged into Angelo's temporary Unreal Engine 5.9
`-AgentEditor` host project (`Content/Python/angelo_render_bridge.py`).

It receives JSON command descriptors written by Angelo's out-of-process render
session (`unreal_render_session.py`) and synchronizes scene geometry (`.glb`
via Unreal Interchange), lights, transforms, and world sky lighting into the
active `-AgentEditor` world. It contains no Blender, Angelo GPL, or Epic Games
Unreal Engine source code.
