// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
#include "AngeloMotionComponent.h"
#include "Components/PoseableMeshComponent.h"
#include "Engine/SkinnedAsset.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "Interfaces/IPluginManager.h"
#include "Json.h"
#include "Misc/FileHelper.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, AngeloMotion)

UAngeloMotionComponent::UAngeloMotionComponent()
{
    PrimaryComponentTick.bCanEverTick = true;
    PrimaryComponentTick.TickGroup = TG_PostPhysics;
}

void UAngeloMotionComponent::BeginPlay()
{
    Super::BeginPlay();
    FString Text;
    auto Plugin = IPluginManager::Get().FindPlugin(TEXT("AngeloMotion"));
    if (!Plugin || !FFileHelper::LoadFileToString(Text, *(Plugin->GetBaseDir() / TEXT("Motion.json"))) ||
        !LoadMotion(Text, GetOwner()->FindComponentByClass<UPoseableMeshComponent>()))
    {
        UE_LOG(LogTemp, Error, TEXT("Angelo Motion requires a matching poseable mesh and Motion.json"));
    }
}

static bool ReadValues(const FJsonObject& Source, const TCHAR* Key, int32 Count, TArray<float>& Out)
{
    const TArray<TSharedPtr<FJsonValue>>* Values;
    if (!Source.TryGetArrayField(Key, Values) || Values->Num() != Count) return false;
    Out.Reset(Count);
    for (const auto& Value : *Values)
    {
        double Number;
        if (!Value->TryGetNumber(Number) || !FMath::IsFinite(Number) || FMath::Abs(Number) > 1.e8) return false;
        Out.Add(float(Number));
    }
    return true;
}

static bool ReadIndices(const FJsonObject& Source, const TCHAR* Key, int32 Count, int32 Max, TArray<int32>& Out)
{
    TArray<float> Numbers;
    if (!ReadValues(Source, Key, Count, Numbers)) return false;
    Out.Reset();
    for (float Number : Numbers)
    {
        if (Number < -1 || Number >= Max || Number != int32(Number)) return false;
        Out.Add(int32(Number));
    }
    return true;
}

bool UAngeloMotionComponent::LoadMotion(const FString& Json, UPoseableMeshComponent* Target)
{
    Mesh = nullptr;
    if (!IsValid(Target) || !Target->GetSkinnedAsset() || Target->LeaderPoseComponent.IsValid()) return false;
    TSharedPtr<FJsonObject> Data;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Json), Data) || !Data) return false;
    FString Engine;
    int32 Version;
    double Fps;
    TArray<FString> Bones;
    const TArray<TSharedPtr<FJsonValue>>* Marks;
    if (!Data->TryGetNumberField(TEXT("version"), Version) || Version != 1 ||
        !Data->TryGetStringField(TEXT("engine"), Engine) || Engine != TEXT("UNREAL") ||
        !Data->TryGetNumberField(TEXT("fps"), Fps) || !(Fps > 0 && Fps <= 1000) ||
        !Data->TryGetNumberField(TEXT("frames"), Frames) || Frames < 2 || Frames > 10000 ||
        !Data->TryGetStringArrayField(TEXT("bones"), Bones) || Bones.Num() < 7 || Bones.Num() > 512 ||
        !Data->TryGetArrayField(TEXT("poses"), Marks) || Marks->Num() < 2 || Marks->Num() > Frames) return false;
    const int32 N = Bones.Num();
    TArray<float> R;
    if (!Data->TryGetNumberField(TEXT("hips"), Hips) || !Bones.IsValidIndex(Hips) ||
        !ReadIndices(*Data, TEXT("parents"), N, N, Parents) || !ReadIndices(*Data, TEXT("legs"), 6, N, Legs) ||
        !ReadIndices(*Data, TEXT("poses"), Marks->Num(), Frames, Poses) ||
        !ReadIndices(*Data, TEXT("releases"), Marks->Num(), Frames, Releases) ||
        !ReadValues(*Data, TEXT("rest"), 3*N, R) || !ReadValues(*Data, TEXT("pins"), Frames*4, Pins) ||
        !ReadValues(*Data, TEXT("samples"), Frames*N*7, Samples)) return false;
    for (int32 J : Legs) if (J < 0) return false;
    for (int32 I = 0; I < Poses.Num(); ++I)
        if (Poses[I] < 0 || Releases[I] < Poses[I] || (I && Poses[I] <= Releases[I-1])) return false;
    if (Poses[0] != 0 || Releases.Last() != Frames-1) return false;
    for (int32 I = 0; I < Pins.Num(); I += 2)
        if (Pins[I] < 0 || Pins[I] >= Frames || Pins[I+1] < 0 || Pins[I+1] > 1) return false;
    const auto& Ref = Target->GetSkinnedAsset()->GetRefSkeleton();
    TArray<FTransform> Global = Ref.GetRefBonePose();
    for (int32 I = 1; I < Global.Num(); ++I)
        if (Ref.GetParentIndex(I) >= 0) Global[I] *= Global[Ref.GetParentIndex(I)];
    Names.Reset(); Rest.Reset(); Bind.Reset();
    TArray<FVector> Actual;
    for (int32 I = 0; I < N; ++I)
    {
        if (Parents[I] >= I || Bones[I].Len() >= NAME_SIZE) return false;
        FName Bone(*Bones[I]);
        int32 Index = Target->GetBoneIndex(Bone);
        if (!Global.IsValidIndex(Index) || Names.Contains(Bone)) return false;
        Names.Add(Bone);
        Actual.Add(Global[Index].GetTranslation());
        Bind.Add(Global[Index].GetRotation());
        Rest.Emplace(R[3*I], R[3*I+1], R[3*I+2]);
    }
    FVector A = Rest[Legs[0]] - Rest[Legs[3]], B = Actual[Legs[0]] - Actual[Legs[3]];
    A.Z = B.Z = 0;
    if (!A.Normalize() || !B.Normalize()) return false;
    Alignment = FQuat(FVector::UpVector, FMath::Atan2((A ^ B).Z, A | B));
    Origin = Actual[Hips] - Alignment.RotateVector(Rest[Hips]);
    for (int32 I = 0; I < N; ++I)
    {
        Rest[I] = Origin + Alignment.RotateVector(Rest[I]);
        if (!Rest[I].Equals(Actual[I], 2.0)) return false;
    }
    // An asset assigned before component registration can have no bone buffer yet.
    if (!Target->RequiredBones.IsValid() && !Target->AllocateTransformData()) return false;
    if (!Target->RequiredBones.IsValid()) return false;
    Rate = float(Fps);
    Points.SetNum(N); Turns.SetNum(N); Edits.Reset();
    PoseOffsets.SetNumZeroed(Poses.Num());
    Mesh = Target;
    Seek(0);
    return true;
}

FVector UAngeloMotionComponent::Position(int32 Frame, int32 Bone) const
{
    int32 I = (Frame * Names.Num() + Bone)*7;
    return Origin + Alignment.RotateVector(FVector(Samples[I], Samples[I+1], Samples[I+2]));
}

void UAngeloMotionComponent::Span(float Frame, int32& A, int32& B, float& T) const
{
    A = 0;
    while (A+1 < Poses.Num() && Frame >= Poses[A+1]) ++A;
    B = FMath::Min(A+1, Poses.Num()-1);
    T = A == B ? 0 : FMath::SmoothStep(float(Releases[A]), float(Poses[B]), Frame);
}

FVector UAngeloMotionComponent::Warp(float Frame) const
{
    int32 A, B;
    float T;
    Span(Frame, A, B, T);
    int32 I = int32(Frame);
    FVector Delta = FMath::Lerp(Position(I,Hips), Position(FMath::Min(I+1,Frames-1),Hips), Frame-I) - Position(0,Hips);
    Delta.Z = 0;
    return Delta * (Travel-1) + FMath::Lerp(PoseOffsets[A], PoseOffsets[B], T);
}

void UAngeloMotionComponent::RotateTree(int32 Joint, const FQuat& Q)
{
    for (int32 I = Joint; I < Names.Num(); ++I)
    {
        int32 J = I;
        while (J > Joint) J = Parents[J];
        if (J != Joint) continue;
        Points[I] = Points[Joint] + Q.RotateVector(Points[I] - Points[Joint]);
        Turns[I] = Q * Turns[I];
    }
}

bool UAngeloMotionComponent::SetPoseTurn(int32 Pose, FName Bone, FRotator Rotation)
{
    int32 J = Names.IndexOfByKey(Bone);
    if (!Mesh || J < 0 || !Poses.IsValidIndex(Pose) || Rotation.ContainsNaN()) return false;
    Edits.Add(Pose*Names.Num()+J, Rotation.Quaternion());
    return true;
}

void UAngeloMotionComponent::Plant(int32 Side, int32 A, int32 B, float T)
{
    int32 H = Legs[Side*3], K = Legs[Side*3+1], F = Legs[Side*3+2];
    auto Target = [&](int32 Frame)
    {
        int32 I = Frame*4 + Side*2;
        float Weight = Pins[I+1];
        if (Weight <= 0) return Points[F];
        int32 Anchor = int32(Pins[I]);
        FVector Goal = Position(Anchor,F) + Warp(Anchor);
        if (bTraceFloor && GetWorld())
        {
            FHitResult Hit;
            FVector Base = Mesh->GetComponentTransform().TransformPosition(Goal);
            FVector Up(0,0,60);
            if (GetWorld()->LineTraceSingleByChannel(Hit, Base+Up, Base-Up, ECC_Visibility,
                    FCollisionQueryParams(NAME_None, false, GetOwner())))
                Goal.Z = Mesh->GetComponentTransform().InverseTransformPosition(Hit.ImpactPoint).Z + Rest[F].Z;
        }
        Goal.Z += Side == 0 ? LeftLift : RightLift;
        return FMath::Lerp(Points[F], Goal, Weight);
    };
    FVector Offset = FMath::Lerp(Target(A), Target(B), T) - Points[H];
    FVector Upper = Points[K]-Points[H], Lower = Points[F]-Points[K];
    double U = Upper.Size(), L = Lower.Size();
    if (U < 0.001 || L < 0.001 || Offset.IsNearlyZero() || (Offset-Upper-Lower).IsNearlyZero(0.002)) return;
    FVector Axis = Offset.GetSafeNormal();
    FVector Pole = Upper - Axis * (Upper | Axis);
    if (!Pole.Normalize()) Pole = FVector::VectorPlaneProject(FVector::ForwardVector, Axis).GetSafeNormal();
    double D = FMath::Clamp(Offset.Size(), FMath::Abs(U-L)+1.e-5, U+L-1.e-5);
    double Along = (U*U + D*D - L*L)/(2*D);
    FVector Bend = Axis * Along + Pole * FMath::Sqrt(FMath::Max(0.,U*U-Along*Along));
    FQuat Foot = Turns[F];
    RotateTree(H, FQuat::FindBetweenVectors(Upper, Bend));
    RotateTree(K, FQuat::FindBetweenVectors(Points[F]-Points[K], Axis*D-Bend));
    RotateTree(F, Foot * Turns[F].Inverse());
}

void UAngeloMotionComponent::Seek(float TimeSeconds)
{
    if (!IsValid(Mesh) || !FMath::IsFinite(TimeSeconds) || PoseOffsets.Num() != Poses.Num()) return;
    Seconds = FMath::Clamp(TimeSeconds, 0.f, (Frames-1)/Rate);
    float Frame = FMath::Min(Seconds*Rate, float(Frames-1));
    int32 A = int32(Frame), B = FMath::Min(A+1, Frames-1);
    float T = Frame-A;
    FVector Delta = Warp(Frame);
    for (int32 I = 0; I < Names.Num(); ++I)
    {
        auto Q = [&](int32 F)
        {
            int32 J = (F*Names.Num()+I)*7 + 3;
            return FQuat(Samples[J], Samples[J+1], Samples[J+2], Samples[J+3]).GetNormalized();
        };
        Points[I] = FMath::Lerp(Position(A,I), Position(B,I), T) + Delta;
        Turns[I] = Alignment * FQuat::Slerp(Q(A),Q(B),T) * Alignment.Inverse() * Bind[I];
    }
    if (!Edits.IsEmpty())
    {
        int32 P, R;
        float W;
        Span(Frame, P, R, W);
        for (int32 I = 0; I < Names.Num(); ++I)
        {
            const FQuat* X = Edits.Find(P*Names.Num()+I);
            const FQuat* Y = Edits.Find(R*Names.Num()+I);
            if (X || Y) RotateTree(I, FQuat::Slerp(X ? *X : FQuat::Identity, Y ? *Y : FQuat::Identity, W));
        }
    }
    Plant(0,A,B,T); Plant(1,A,B,T);
    for (int32 I = 0; I < Names.Num(); ++I)
        Mesh->SetBoneTransformByName(Names[I], FTransform(Turns[I],Points[I]), EBoneSpaces::ComponentSpace);
}

void UAngeloMotionComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* Function)
{
    Super::TickComponent(DeltaTime, TickType, Function);
    if (!Mesh || !bPlaying) return;
    float Next = Seconds + DeltaTime * Speed, End = (Frames-1)/Rate;
    if (bLoop && (Next > End || Next < 0)) Next = FMath::Fmod(FMath::Fmod(Next,End)+End,End);
    Seek(Next);
}
