// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT

#pragma once

#include "CoreMinimal.h"
#include "DynamicMesh/DynamicMesh3.h"

namespace AngeloLink
{
	/** Per-slot PBR material factors and optional embedded glTF texture bytes (Live Link v2). */
	struct FPreviewSlotMaterial
	{
		FString Name;
		FLinearColor BaseColor = FLinearColor::White;
		float Roughness = 0.5f;
		float Metallic = 0.0f;
		FLinearColor Emissive = FLinearColor::Black;
		float Opacity = 1.0f;
		TArray<uint8> BaseColorImage;
		TArray<uint8> MetallicRoughnessImage;
		TArray<uint8> NormalImage;
		TArray<uint8> EmissiveImage;
	};

	/** One mesh node's triangle range inside FPreviewMesh::Mesh so single-object cage streams preserve sibling meshes. */
	struct FPreviewNodePart
	{
		FString Name;
		TArray<int32> Triangles;
	};

	/** A .glb read for a preview: mesh with normals & UV0 in Unreal space, plus per-slot PBR data. */
	struct FPreviewMesh
	{
		UE::Geometry::FDynamicMesh3 Mesh;
		TArray<FLinearColor> SlotColors;
		TArray<FPreviewSlotMaterial> Slots;
		TArray<FPreviewNodePart> Parts;
	};

	/** Read GlbPath into Out (glTF's axes and metres converted to Unreal's as Interchange does). False with Error. */
	bool ReadGlb(const FString& GlbPath, FPreviewMesh& Out, FString& Error);
}
