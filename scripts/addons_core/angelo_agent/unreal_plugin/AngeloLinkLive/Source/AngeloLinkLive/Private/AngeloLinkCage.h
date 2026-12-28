// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT

#pragma once

#include "CoreMinimal.h"
#include "DynamicMesh/DynamicMesh3.h"

class UDynamicMeshComponent;

namespace AngeloLink
{
	/** One vertex row in a cached Loop subdivision linear stencil (up to sparse weighted sum of base cage verts). */
	struct FCageStencilEntry
	{
		int32 BaseVid = 0;
		double Weight = 0.0;
	};

	struct FCageStencilRow
	{
		TArray<FCageStencilEntry, TInlineAllocator<8>> Terms;
	};

	/** Dedicated cage base mesh + cached subdivision stencil keyed by (TopoCrc, SubdivLevel). */
	struct FCageCache
	{
		bool bHasTopology = false;
		uint32 TopoCrc = 0;
		uint32 VertexCount = 0;
		FString ObjectName;
		UE::Geometry::FDynamicMesh3 BaseMesh;
		TArray<int32> BaseMeshToSourceVid;

		// Cached subdivided template mesh & linear vertex stencil for O(V) per-frame updates.
		bool bStencilValid = false;
		uint32 StencilCrc = 0;
		int32 StencilSubdiv = -1;
		UE::Geometry::FDynamicMesh3 TemplateMesh;
		TArray<FCageStencilRow> StencilRows;
		int32 LastTriangleCount = 0;

		void Reset()
		{
			bHasTopology = false;
			TopoCrc = 0;
			VertexCount = 0;
			ObjectName.Reset();
			BaseMesh.Clear();
			BaseMeshToSourceVid.Reset();
			LastTriangleCount = 0;
			InvalidateStencil();
		}

		void InvalidateStencil()
		{
			bStencilValid = false;
			StencilCrc = 0;
			StencilSubdiv = -1;
			TemplateMesh.Clear();
			StencilRows.Reset();
		}
	};

	/** Load an AGCT v1 binary topology handshake into Cache (exact Blender vertex IDs, material IDs & PrimaryUV). */
	bool LoadCageTopologyFile(const FString& TopoBinPath, const FString& ObjectName, FCageCache& Cache, FString& Error);

	/**
	 * Read an AGCD v1 binary cage-delta frame (24B LE header + N*3 float32 positions in Unreal cm), validate magic,
	 * version, engine code, active AGCT topology handshake, CRC, vertex count & finiteness, then evaluate OutMesh at
	 * SubdivLevel (0..3) using cached Loop subdivision stencils (preserving PrimaryUV, MaterialID & Loop boundaries).
	 */
	bool ApplyCageDeltaFile(
		const FString& CageBinPath,
		FCageCache& Cache,
		int32 SubdivLevel,
		UE::Geometry::FDynamicMesh3& OutMesh,
		FString& Error);

	/** Push evaluated cage mesh onto preview components with GUndo suppressed and optional collision refresh. */
	int32 PushCageMeshToComponents(
		const TArray<UDynamicMeshComponent*>& Targets,
		UE::Geometry::FDynamicMesh3&& Subdivided,
		bool bPlaySyncCollision);
}
