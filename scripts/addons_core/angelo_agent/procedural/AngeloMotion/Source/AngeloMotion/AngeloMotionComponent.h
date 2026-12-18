// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "AngeloMotionComponent.generated.h"

class UPoseableMeshComponent;

/** Drive a matching poseable mesh with an Angelo take. Offsets are component-space centimetres. */
UCLASS(ClassGroup=(Animation), meta=(BlueprintSpawnableComponent))
class ANGELOMOTION_API UAngeloMotionComponent : public UActorComponent
{
    GENERATED_BODY()
public:
    UAngeloMotionComponent();
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") float Speed = 1;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") float Travel = 1;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") bool bPlaying = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") bool bLoop = false;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") bool bTraceFloor = false;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") float LeftLift = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") float RightLift = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Angelo") TArray<FVector> PoseOffsets;
    UPROPERTY(BlueprintReadOnly, Category="Angelo") float Seconds = 0;
    UFUNCTION(BlueprintCallable, Category="Angelo") bool LoadMotion(const FString& Json, UPoseableMeshComponent* Target);
    UFUNCTION(BlueprintCallable, Category="Angelo") void Seek(float TimeSeconds);
    UFUNCTION(BlueprintCallable, Category="Angelo") bool SetPoseTurn(int32 Pose, FName Bone, FRotator Rotation);
    virtual void BeginPlay() override;
    virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* Function) override;
private:
    UPROPERTY(Transient) TObjectPtr<UPoseableMeshComponent> Mesh;
    TArray<FName> Names;
    TArray<int32> Parents, Legs, Poses, Releases;
    TArray<FVector> Rest, Points;
    TArray<FQuat> Bind, Turns;
    TArray<float> Samples, Pins;
    TMap<int32, FQuat> Edits;
    int32 Hips = 0, Frames = 0;
    float Rate = 0;
    FQuat Alignment = FQuat::Identity;
    FVector Origin = FVector::ZeroVector;
    FVector Position(int32 Frame, int32 Bone) const;
    FVector Warp(float Frame) const;
    void Span(float Frame, int32& A, int32& B, float& T) const;
    void RotateTree(int32 Joint, const FQuat& Q);
    void Plant(int32 Side, int32 A, int32 B, float T);
};
