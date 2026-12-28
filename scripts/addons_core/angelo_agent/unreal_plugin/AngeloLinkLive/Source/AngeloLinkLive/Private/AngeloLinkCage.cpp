// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT

#include "AngeloLinkCage.h"
#include "AngeloLinkCageSubdiv.h"
#include "AngeloLinkGlb.h"
#include "AngeloLinkPreviewActor.h"
#include "AngeloLinkPreviews.h"

#include "Components/DynamicMeshComponent.h"
#include "DynamicMesh/DynamicMeshAttributeSet.h"
#include "DynamicMesh/MeshNormals.h"
#include "Editor.h"
#include "Misc/FileHelper.h"

namespace AngeloLink
{
	namespace
	{
		constexpr uint32 HeaderBytes = 24;
		constexpr uint16 ExpectedVersion = 1;
		constexpr uint8 EngineUnreal = 1;
		constexpr uint32 MaxCageVerts = 2000000;

		uint16 ReadU16(const uint8* Ptr)
		{
			return static_cast<uint16>(Ptr[0]) | (static_cast<uint16>(Ptr[1]) << 8);
		}

		uint32 ReadU32(const uint8* Ptr)
		{
			return static_cast<uint32>(Ptr[0])
				| (static_cast<uint32>(Ptr[1]) << 8)
				| (static_cast<uint32>(Ptr[2]) << 16)
				| (static_cast<uint32>(Ptr[3]) << 24);
		}

		int32 ReadI32(const uint8* Ptr)
		{
			return static_cast<int32>(ReadU32(Ptr));
		}

		float ReadF32(const uint8* Ptr)
		{
			const uint32 Bits = ReadU32(Ptr);
			float Val = 0.0f;
			FMemory::Memcpy(&Val, &Bits, sizeof(float));
			return Val;
		}
	}

	bool LoadCageTopologyFile(const FString& TopoBinPath, const FString& ObjectName, FCageCache& Cache, FString& Error)
	{
		using namespace UE::Geometry;
		TArray<uint8> Bytes;
		if (!FFileHelper::LoadFileToArray(Bytes, *TopoBinPath) || Bytes.Num() < static_cast<int32>(HeaderBytes))
		{
			Error = TEXT("Couldn't read Angelo AGCT cage topology file");
			return false;
		}
		const uint8* Data = Bytes.GetData();
		if (Data[0] != 'A' || Data[1] != 'G' || Data[2] != 'C' || Data[3] != 'T')
		{
			Error = TEXT("Invalid AGCT topology magic");
			return false;
		}
		if (ReadU16(Data + 4) != ExpectedVersion)
		{
			Error = TEXT("Unsupported AGCT topology version");
			return false;
		}
		const uint32 VertCount = ReadU32(Data + 8);
		const uint32 TriCount = ReadU32(Data + 12);
		const uint32 UVCount = ReadU32(Data + 16);
		const uint32 TopoCrc = ReadU32(Data + 20);
		if (VertCount == 0 || VertCount > MaxCageVerts || (UVCount != 0 && UVCount != TriCount * 3))
		{
			Error = TEXT("Invalid AGCT topology header counts");
			return false;
		}
		const uint64 ExpectedSize = static_cast<uint64>(HeaderBytes)
			+ static_cast<uint64>(TriCount) * 12ULL
			+ static_cast<uint64>(TriCount) * 4ULL
			+ static_cast<uint64>(UVCount) * 8ULL;
		if (static_cast<uint64>(Bytes.Num()) != ExpectedSize)
		{
			Error = TEXT("AGCT topology payload length mismatch");
			return false;
		}

		FDynamicMesh3 Mesh;
		Mesh.EnableAttributes();
		Mesh.Attributes()->EnableMaterialID();
		FDynamicMeshMaterialAttribute* MatAttr = Mesh.Attributes()->GetMaterialID();
		FDynamicMeshUVOverlay* UVOverlay = nullptr;
		if (UVCount > 0)
		{
			Mesh.Attributes()->SetNumUVLayers(1);
			UVOverlay = Mesh.Attributes()->PrimaryUV();
		}

		TArray<int32> BaseToSource;
		BaseToSource.Reserve(static_cast<int32>(VertCount));
		for (uint32 V = 0; V < VertCount; ++V)
		{
			Mesh.AppendVertex(FVector3d::ZeroVector);
			BaseToSource.Add(static_cast<int32>(V));
		}
		const uint8* TriPtr = Data + HeaderBytes;
		const uint8* MatPtr = TriPtr + static_cast<uint64>(TriCount) * 12ULL;
		const uint8* UVPtr = MatPtr + static_cast<uint64>(TriCount) * 4ULL;

		for (uint32 T = 0; T < TriCount; ++T)
		{
			const uint32 A = ReadU32(TriPtr + T * 12);
			const uint32 B = ReadU32(TriPtr + T * 12 + 4);
			const uint32 C = ReadU32(TriPtr + T * 12 + 8);
			if (A >= VertCount || B >= VertCount || C >= VertCount)
			{
				Error = TEXT("AGCT triangle index out of bounds");
				return false;
			}
			// Unreal's left-handed FDynamicMesh3::VectorUtil::Normal already handles the Y-reflected frame,
			// matching AngeloLinkGlb.cpp: keep (A, B, C) winding so cage & sibling meshes face outward identically.
			FIndex3i Tri(static_cast<int32>(A), static_cast<int32>(B), static_cast<int32>(C));
			int32 Tid = Mesh.AppendTriangle(Tri);
			if (Tid == FDynamicMesh3::NonManifoldID || Tid == FDynamicMesh3::DuplicateTriangleID)
			{
				for (int32 Side = 0; Side < 3; ++Side)
				{
					const int32 SrcV = Tri[Side];
					Tri[Side] = Mesh.AppendVertex(FVector3d::ZeroVector);
					BaseToSource.Add(SrcV);
				}
				Tid = Mesh.AppendTriangle(Tri);
			}
			if (Tid >= 0)
			{
				if (MatAttr)
				{
					MatAttr->SetValue(Tid, ReadI32(MatPtr + T * 4));
				}
				if (UVOverlay)
				{
					const uint8* C0 = UVPtr + (T * 3) * 8;
					const int32 E0 = UVOverlay->AppendElement(FVector2f(ReadF32(C0), ReadF32(C0 + 4)));
					const int32 E1 = UVOverlay->AppendElement(FVector2f(ReadF32(C0 + 8), ReadF32(C0 + 12)));
					const int32 E2 = UVOverlay->AppendElement(FVector2f(ReadF32(C0 + 16), ReadF32(C0 + 20)));
					UVOverlay->SetTriangle(Tid, FIndex3i(E0, E1, E2));
				}
			}
		}

		Cache.Reset();
		Cache.BaseMesh = MoveTemp(Mesh);
		Cache.BaseMeshToSourceVid = MoveTemp(BaseToSource);
		Cache.ObjectName = ObjectName;
		Cache.TopoCrc = TopoCrc;
		Cache.VertexCount = VertCount;
		Cache.bHasTopology = true;
		return true;
	}

	bool ApplyCageDeltaFile(
		const FString& CageBinPath,
		FCageCache& Cache,
		int32 SubdivLevel,
		UE::Geometry::FDynamicMesh3& OutMesh,
		FString& Error)
	{
		using namespace UE::Geometry;
		TArray<uint8> Bytes;
		if (!FFileHelper::LoadFileToArray(Bytes, *CageBinPath) || Bytes.Num() < static_cast<int32>(HeaderBytes))
		{
			Error = TEXT("Couldn't read Angelo cage stream file");
			return false;
		}
		const uint8* Data = Bytes.GetData();
		if (Data[0] != 'A' || Data[1] != 'G' || Data[2] != 'C' || Data[3] != 'D')
		{
			Error = TEXT("Invalid AGCD cage stream magic");
			return false;
		}
		if (ReadU16(Data + 4) != ExpectedVersion)
		{
			Error = TEXT("Unsupported AGCD cage stream version");
			return false;
		}
		const uint32 VertCount = ReadU32(Data + 12);
		const int32 WireSubdiv = static_cast<int32>(Data[16]);
		const uint8 EngineCode = Data[17];
		const uint32 WireCrc = ReadU32(Data + 20);
		if (EngineCode != EngineUnreal)
		{
			Error = TEXT("AGCD frame engine code is not Unreal");
			return false;
		}
		if (VertCount == 0 || VertCount > MaxCageVerts)
		{
			Error = TEXT("AGCD cage vertex count out of bounds");
			return false;
		}
		const uint64 ExpectedBytes = static_cast<uint64>(HeaderBytes) + static_cast<uint64>(VertCount) * 12ULL;
		if (static_cast<uint64>(Bytes.Num()) != ExpectedBytes)
		{
			Error = TEXT("AGCD cage stream payload length mismatch");
			return false;
		}

		TArray<FVector3d> Positions;
		Positions.SetNumUninitialized(static_cast<int32>(VertCount));
		const uint8* Payload = Data + HeaderBytes;
		for (uint32 I = 0; I < VertCount; ++I)
		{
			const float X = ReadF32(Payload + I * 12);
			const float Y = ReadF32(Payload + I * 12 + 4);
			const float Z = ReadF32(Payload + I * 12 + 8);
			if (!FMath::IsFinite(X) || !FMath::IsFinite(Y) || !FMath::IsFinite(Z))
			{
				Error = TEXT("AGCD frame contains non-finite vertex coordinates");
				return false;
			}
			Positions[static_cast<int32>(I)] = FVector3d(X, Y, Z);
		}

		if (!Cache.bHasTopology)
		{
			Error = TEXT("No active AGCT cage topology; send cage_topo handshake first");
			return false;
		}
		if (VertCount != Cache.VertexCount || WireCrc != Cache.TopoCrc)
		{
			Error = TEXT("AGCD frame topology mismatch against active AGCT base cage");
			return false;
		}
		const FDynamicMesh3& SourceMesh = Cache.BaseMesh;
		auto SourcePos = [&](int32 MeshVid) -> FVector3d
		{
			const int32 SrcVid = Cache.BaseMeshToSourceVid.IsValidIndex(MeshVid) ? Cache.BaseMeshToSourceVid[MeshVid] : MeshVid;
			return Positions.IsValidIndex(SrcVid) ? Positions[SrcVid] : FVector3d::ZeroVector;
		};

		const int32 EffectiveSubdiv = FMath::Clamp(SubdivLevel >= 0 ? SubdivLevel : WireSubdiv, 0, 3);
		if (EffectiveSubdiv == 0)
		{
			OutMesh = SourceMesh;
			for (int32 Vid : OutMesh.VertexIndicesItr())
			{
				OutMesh.SetVertex(Vid, SourcePos(Vid));
			}
		}
		else
		{
			if (!Cache.bStencilValid || Cache.StencilCrc != WireCrc || Cache.StencilSubdiv != EffectiveSubdiv)
			{
				BuildCageSubdivStencil(SourceMesh, EffectiveSubdiv, WireCrc, Cache);
			}
			OutMesh = Cache.TemplateMesh;
			for (int32 Vid : OutMesh.VertexIndicesItr())
			{
				if (Vid >= 0 && Vid < Cache.StencilRows.Num())
				{
					FVector3d P = FVector3d::ZeroVector;
					for (const FCageStencilEntry& Term : Cache.StencilRows[Vid].Terms)
					{
						P += SourcePos(Term.BaseVid) * Term.Weight;
					}
					OutMesh.SetVertex(Vid, P);
				}
			}
		}

		FMeshNormals::QuickComputeVertexNormals(OutMesh);
		if (OutMesh.HasAttributes() && OutMesh.Attributes()->PrimaryNormals())
		{
			FMeshNormals::InitializeOverlayToPerVertexNormals(OutMesh.Attributes()->PrimaryNormals(), false);
		}
		Cache.LastTriangleCount = OutMesh.TriangleCount();
		return true;
	}

	namespace
	{
		void AppendSiblingPreviewParts(
			const FPreviewMesh& FullPreview,
			const FString& ReplacedObjectName,
			UE::Geometry::FDynamicMesh3& Dst)
		{
			using namespace UE::Geometry;
			if (ReplacedObjectName.IsEmpty() || FullPreview.Parts.Num() <= 1)
			{
				return;
			}
			bool bFoundTarget = false;
			for (const FPreviewNodePart& Part : FullPreview.Parts)
			{
				if (Part.Name.Equals(ReplacedObjectName, ESearchCase::IgnoreCase))
				{
					bFoundTarget = true;
					break;
				}
			}
			if (!bFoundTarget)
			{
				return;
			}
			const FDynamicMesh3& Src = FullPreview.Mesh;
			const FDynamicMeshNormalOverlay* SrcN = Src.HasAttributes() ? Src.Attributes()->PrimaryNormals() : nullptr;
			const FDynamicMeshUVOverlay* SrcUV = Src.HasAttributes() ? Src.Attributes()->PrimaryUV() : nullptr;
			const FDynamicMeshMaterialAttribute* SrcMat = Src.HasAttributes() ? Src.Attributes()->GetMaterialID() : nullptr;
			FDynamicMeshNormalOverlay* DstN = Dst.HasAttributes() ? Dst.Attributes()->PrimaryNormals() : nullptr;
			FDynamicMeshUVOverlay* DstUV = Dst.HasAttributes() ? Dst.Attributes()->PrimaryUV() : nullptr;
			if (!DstUV && SrcUV && SrcUV->ElementCount() > 0 && Dst.HasAttributes())
			{
				Dst.Attributes()->SetNumUVLayers(1);
				DstUV = Dst.Attributes()->PrimaryUV();
			}
			FDynamicMeshMaterialAttribute* DstMat = Dst.HasAttributes() ? Dst.Attributes()->GetMaterialID() : nullptr;
			TMap<int32, int32> VertMap;
			for (const FPreviewNodePart& Part : FullPreview.Parts)
			{
				if (Part.Name.Equals(ReplacedObjectName, ESearchCase::IgnoreCase))
				{
					continue;
				}
				for (int32 SrcTid : Part.Triangles)
				{
					if (!Src.IsTriangle(SrcTid)) { continue; }
					const FIndex3i STri = Src.GetTriangle(SrcTid);
					FIndex3i DTri;
					for (int32 K = 0; K < 3; ++K)
					{
						if (const int32* Found = VertMap.Find(STri[K]))
						{
							DTri[K] = *Found;
						}
						else
						{
							const int32 NewV = Dst.AppendVertex(Src.GetVertex(STri[K]));
							VertMap.Add(STri[K], NewV);
							DTri[K] = NewV;
						}
					}
					int32 NewTid = Dst.AppendTriangle(DTri);
					if (NewTid == FDynamicMesh3::NonManifoldID || NewTid == FDynamicMesh3::DuplicateTriangleID)
					{
						for (int32 K = 0; K < 3; ++K) { DTri[K] = Dst.AppendVertex(Src.GetVertex(STri[K])); }
						NewTid = Dst.AppendTriangle(DTri);
					}
					if (NewTid < 0) { continue; }
					if (DstMat && SrcMat) { DstMat->SetValue(NewTid, SrcMat->GetValue(SrcTid)); }
					if (DstN && SrcN && SrcN->IsSetTriangle(SrcTid))
					{
						const FIndex3i SN = SrcN->GetTriangle(SrcTid);
						DstN->SetTriangle(NewTid, FIndex3i(
							DstN->AppendElement(SrcN->GetElement(SN.A)),
							DstN->AppendElement(SrcN->GetElement(SN.B)),
							DstN->AppendElement(SrcN->GetElement(SN.C))));
					}
					if (DstUV && SrcUV && SrcUV->IsSetTriangle(SrcTid))
					{
						const FIndex3i SU = SrcUV->GetTriangle(SrcTid);
						DstUV->SetTriangle(NewTid, FIndex3i(
							DstUV->AppendElement(SrcUV->GetElement(SU.A)),
							DstUV->AppendElement(SrcUV->GetElement(SU.B)),
							DstUV->AppendElement(SrcUV->GetElement(SU.C))));
					}
				}
			}
		}
	}

	int32 PushCageMeshToComponents(
		const TArray<UDynamicMeshComponent*>& Targets,
		UE::Geometry::FDynamicMesh3&& Subdivided,
		bool bPlaySyncCollision)
	{
		TGuardValue<ITransaction*> NoUndo(GUndo, nullptr);
		for (int32 I = 0; I < Targets.Num(); ++I)
		{
			const bool bLast = (I + 1 == Targets.Num());
			Targets[I]->SetMesh(bLast ? MoveTemp(Subdivided) : UE::Geometry::FDynamicMesh3(Subdivided));
			if (bPlaySyncCollision)
			{
				Targets[I]->UpdateCollision(false);
			}
		}
		return Targets.Num();
	}

	int32 FPreviews::SetCageTopology(const FString& TopoBinPath, const FString& ObjectName, FString& Error)
	{
		if (bExiting)
		{
			Error = TEXT("Editor is exiting");
			return -1;
		}
		return LoadCageTopologyFile(TopoBinPath, ObjectName, CageCache, Error) ? 0 : -1;
	}

	int32 FPreviews::UpdateCage(const FString& CageBinPath, int32 SubdivLevel, FString& Error)
	{
		if (bExiting || !Current.IsValid() || Shown.Num() == 0)
		{
			Error = TEXT("No active preview mesh");
			return -1;
		}
		UE::Geometry::FDynamicMesh3 Subdivided;
		if (!ApplyCageDeltaFile(CageBinPath, CageCache, SubdivLevel, Subdivided, Error))
		{
			return -1;
		}
		AppendSiblingPreviewParts(*Current, CageCache.ObjectName, Subdivided);
		CageCache.LastTriangleCount = Subdivided.TriangleCount();
		TArray<UDynamicMeshComponent*> Targets;
		Targets.Reserve(Shown.Num());
		for (const FShown& Item : Shown)
		{
			if (AAngeloLinkPreviewActor* Preview = Item.Preview.Get())
			{
				if (UDynamicMeshComponent* MeshComp = Preview->GetMeshComponent())
				{
					Targets.Add(MeshComp);
				}
			}
		}
		return PushCageMeshToComponents(Targets, MoveTemp(Subdivided), bPlaySyncCollision);
	}
}
