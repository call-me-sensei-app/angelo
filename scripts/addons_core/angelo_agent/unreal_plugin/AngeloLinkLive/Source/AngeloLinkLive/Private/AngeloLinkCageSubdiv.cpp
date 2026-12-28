// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT

#include "AngeloLinkCageSubdiv.h"

#include "DynamicMesh/DynamicMeshAttributeSet.h"

namespace AngeloLink
{
	namespace
	{
		constexpr int32 MaxSubdivTriangles = 250000;

		uint64 EdgeKey(int32 A, int32 B)
		{
			const uint32 Lo = static_cast<uint32>(FMath::Min(A, B));
			const uint32 Hi = static_cast<uint32>(FMath::Max(A, B));
			return (static_cast<uint64>(Lo) << 32) | static_cast<uint64>(Hi);
		}

		void AddScaledStencil(FCageStencilRow& Dst, const FCageStencilRow& Src, double Scale)
		{
			if (FMath::Abs(Scale) < 1e-12)
			{
				return;
			}
			for (const FCageStencilEntry& Term : Src.Terms)
			{
				bool bFound = false;
				for (FCageStencilEntry& Existing : Dst.Terms)
				{
					if (Existing.BaseVid == Term.BaseVid)
					{
						Existing.Weight += Term.Weight * Scale;
						bFound = true;
						break;
					}
				}
				if (!bFound)
				{
					Dst.Terms.Add({Term.BaseVid, Term.Weight * Scale});
				}
			}
		}

		/** One Loop subdivision pass preserving MaterialID, PrimaryUV (across seams), boundary rules & linear stencil. */
		void SubdivideSmoothOnce(
			const UE::Geometry::FDynamicMesh3& InMesh,
			const TArray<FCageStencilRow>& InStencil,
			UE::Geometry::FDynamicMesh3& OutMesh,
			TArray<FCageStencilRow>& OutStencil)
		{
			using namespace UE::Geometry;
			OutMesh.Clear();
			OutMesh.EnableAttributes();
			OutMesh.Attributes()->EnableMaterialID();

			const FDynamicMeshMaterialAttribute* InMat = InMesh.HasAttributes() ? InMesh.Attributes()->GetMaterialID() : nullptr;
			FDynamicMeshMaterialAttribute* OutMat = OutMesh.Attributes()->GetMaterialID();
			const FDynamicMeshUVOverlay* InUV = InMesh.HasAttributes() ? InMesh.Attributes()->PrimaryUV() : nullptr;
			FDynamicMeshUVOverlay* OutUV = nullptr;
			if (InUV != nullptr && InUV->ElementCount() > 0)
			{
				OutMesh.Attributes()->SetNumUVLayers(1);
				OutUV = OutMesh.Attributes()->PrimaryUV();
			}

			OutStencil.Reset();
			TMap<int32, int32> OldToNew;
			OldToNew.Reserve(InMesh.VertexCount());

			// 1. Even vertices with proper Loop interior vs boundary rules.
			for (int32 Vid : InMesh.VertexIndicesItr())
			{
				const FVector3d P = InMesh.GetVertex(Vid);
				FCageStencilRow Row;
				FVector3d Relaxed = P;

				if (InMesh.IsBoundaryVertex(Vid))
				{
					TArray<int32, TInlineAllocator<4>> BNbrs;
					for (int32 Eid : InMesh.VtxEdgesItr(Vid))
					{
						if (InMesh.IsBoundaryEdge(Eid))
						{
							const FIndex2i EV = InMesh.GetEdgeV(Eid);
							BNbrs.Add(EV.A == Vid ? EV.B : EV.A);
						}
					}
					if (BNbrs.Num() == 2)
					{
						Relaxed = 0.75 * P + 0.125 * (InMesh.GetVertex(BNbrs[0]) + InMesh.GetVertex(BNbrs[1]));
						AddScaledStencil(Row, InStencil[Vid], 0.75);
						AddScaledStencil(Row, InStencil[BNbrs[0]], 0.125);
						AddScaledStencil(Row, InStencil[BNbrs[1]], 0.125);
					}
					else
					{
						Row = InStencil[Vid];
					}
				}
				else
				{
					TArray<int32, TInlineAllocator<12>> Nbrs;
					FVector3d NeighSum = FVector3d::ZeroVector;
					for (int32 Nbr : InMesh.VtxVerticesItr(Vid))
					{
						Nbrs.Add(Nbr);
						NeighSum += InMesh.GetVertex(Nbr);
					}
					const int32 Degree = Nbrs.Num();
					if (Degree >= 3)
					{
						const double Beta = (Degree == 3) ? (3.0 / 16.0) : (3.0 / (8.0 * static_cast<double>(Degree)));
						const double SelfW = 1.0 - static_cast<double>(Degree) * Beta;
						Relaxed = P * SelfW + NeighSum * Beta;
						AddScaledStencil(Row, InStencil[Vid], SelfW);
						for (int32 Nbr : Nbrs)
						{
							AddScaledStencil(Row, InStencil[Nbr], Beta);
						}
					}
					else
					{
						Row = InStencil[Vid];
					}
				}

				const int32 NewVid = OutMesh.AppendVertex(Relaxed);
				OldToNew.Add(Vid, NewVid);
				if (OutStencil.Num() <= NewVid)
				{
					OutStencil.SetNum(NewVid + 1);
				}
				OutStencil[NewVid] = MoveTemp(Row);
			}

			// 2. Odd (edge midpoint) vertices.
			TMap<uint64, int32> EdgeMid;
			auto GetOrCreateMid = [&](int32 A, int32 B) -> int32
			{
				const uint64 Key = EdgeKey(A, B);
				if (const int32* Found = EdgeMid.Find(Key))
				{
					return *Found;
				}
				const int32 Eid = InMesh.FindEdge(A, B);
				FVector3d Mid = 0.5 * (InMesh.GetVertex(A) + InMesh.GetVertex(B));
				FCageStencilRow Row;
				if (Eid != FDynamicMesh3::InvalidID && !InMesh.IsBoundaryEdge(Eid))
				{
					const FIndex2i Opp = InMesh.GetEdgeOpposingV(Eid);
					if (Opp.A != FDynamicMesh3::InvalidID && Opp.B != FDynamicMesh3::InvalidID)
					{
						Mid = 0.375 * (InMesh.GetVertex(A) + InMesh.GetVertex(B))
							+ 0.125 * (InMesh.GetVertex(Opp.A) + InMesh.GetVertex(Opp.B));
						AddScaledStencil(Row, InStencil[A], 0.375);
						AddScaledStencil(Row, InStencil[B], 0.375);
						AddScaledStencil(Row, InStencil[Opp.A], 0.125);
						AddScaledStencil(Row, InStencil[Opp.B], 0.125);
					}
					else
					{
						AddScaledStencil(Row, InStencil[A], 0.5);
						AddScaledStencil(Row, InStencil[B], 0.5);
					}
				}
				else
				{
					AddScaledStencil(Row, InStencil[A], 0.5);
					AddScaledStencil(Row, InStencil[B], 0.5);
				}
				const int32 NewVid = OutMesh.AppendVertex(Mid);
				if (OutStencil.Num() <= NewVid)
				{
					OutStencil.SetNum(NewVid + 1);
				}
				OutStencil[NewVid] = MoveTemp(Row);
				EdgeMid.Add(Key, NewVid);
				return NewVid;
			};

			// 3. Preserve PrimaryUV elements across UV seams via element-pair interpolation.
			TMap<int32, int32> OldToNewUV;
			TMap<uint64, int32> EdgeMidUV;
			if (InUV && OutUV)
			{
				OldToNewUV.Reserve(InUV->ElementCount());
				for (int32 ElId : InUV->ElementIndicesItr())
				{
					OldToNewUV.Add(ElId, OutUV->AppendElement(InUV->GetElement(ElId)));
				}
			}
			auto GetOrCreateMidUV = [&](int32 EA, int32 EB) -> int32
			{
				const uint64 Key = EdgeKey(EA, EB);
				if (const int32* Found = EdgeMidUV.Find(Key))
				{
					return *Found;
				}
				const FVector2f UV = 0.5f * (InUV->GetElement(EA) + InUV->GetElement(EB));
				const int32 NewEl = OutUV->AppendElement(UV);
				EdgeMidUV.Add(Key, NewEl);
				return NewEl;
			};

			for (int32 Tid : InMesh.TriangleIndicesItr())
			{
				const FIndex3i Tri = InMesh.GetTriangle(Tid);
				const int32 V0 = OldToNew[Tri.A];
				const int32 V1 = OldToNew[Tri.B];
				const int32 V2 = OldToNew[Tri.C];
				const int32 M01 = GetOrCreateMid(Tri.A, Tri.B);
				const int32 M12 = GetOrCreateMid(Tri.B, Tri.C);
				const int32 M20 = GetOrCreateMid(Tri.C, Tri.A);
				const int32 MatId = InMat ? InMat->GetValue(Tid) : 0;

				const bool bHasTriUV = InUV && OutUV && InUV->IsSetTriangle(Tid);
				FIndex3i UVSub[4];
				if (bHasTriUV)
				{
					const FIndex3i E = InUV->GetTriangle(Tid);
					const int32 U0 = OldToNewUV[E.A];
					const int32 U1 = OldToNewUV[E.B];
					const int32 U2 = OldToNewUV[E.C];
					const int32 UM01 = GetOrCreateMidUV(E.A, E.B);
					const int32 UM12 = GetOrCreateMidUV(E.B, E.C);
					const int32 UM20 = GetOrCreateMidUV(E.C, E.A);
					UVSub[0] = FIndex3i(U0, UM01, UM20);
					UVSub[1] = FIndex3i(U1, UM12, UM01);
					UVSub[2] = FIndex3i(U2, UM20, UM12);
					UVSub[3] = FIndex3i(UM01, UM12, UM20);
				}

				const FIndex3i SubTris[4] = {
					FIndex3i(V0, M01, M20),
					FIndex3i(V1, M12, M01),
					FIndex3i(V2, M20, M12),
					FIndex3i(M01, M12, M20),
				};
				for (int32 K = 0; K < 4; ++K)
				{
					const int32 NewTid = OutMesh.AppendTriangle(SubTris[K]);
					if (NewTid >= 0)
					{
						if (OutMat)
						{
							OutMat->SetValue(NewTid, MatId);
						}
						if (bHasTriUV)
						{
							OutUV->SetTriangle(NewTid, UVSub[K]);
						}
					}
				}
			}
		}
	}

	void BuildCageSubdivStencil(
		const UE::Geometry::FDynamicMesh3& SourceBase,
		int32 EffectiveSubdiv,
		uint32 TopoCrc,
		FCageCache& Cache)
	{
		using namespace UE::Geometry;
		TArray<FCageStencilRow> CurStencil;
		CurStencil.SetNum(SourceBase.MaxVertexID());
		for (int32 Vid : SourceBase.VertexIndicesItr())
		{
			CurStencil[Vid].Terms.Add({Vid, 1.0});
		}
		FDynamicMesh3 Cur = SourceBase;
		for (int32 Level = 0; Level < EffectiveSubdiv; ++Level)
		{
			if (Cur.TriangleCount() * 4 > MaxSubdivTriangles)
			{
				break;
			}
			FDynamicMesh3 Next;
			TArray<FCageStencilRow> NextStencil;
			SubdivideSmoothOnce(Cur, CurStencil, Next, NextStencil);
			Cur = MoveTemp(Next);
			CurStencil = MoveTemp(NextStencil);
		}
		Cache.TemplateMesh = MoveTemp(Cur);
		Cache.StencilRows = MoveTemp(CurStencil);
		Cache.StencilCrc = TopoCrc;
		Cache.StencilSubdiv = EffectiveSubdiv;
		Cache.bStencilValid = true;
	}
}
