// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
using UnrealBuildTool;

public class AngeloMotion : ModuleRules
{
    public AngeloMotion(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] {"Core", "CoreUObject", "Engine"});
        PrivateDependencyModuleNames.AddRange(new[] {"Json", "Projects"});
        RuntimeDependencies.Add("$(PluginDir)/Motion.json", StagedFileType.UFS);
    }
}
