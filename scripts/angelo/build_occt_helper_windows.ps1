# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  Build Angelo's minimal VTK-free native OpenCASCADE DLL (angelo_occt.dll) on Windows
  and stage its OCCT runtime DLLs into <OutDir>.
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$OutDir,
    [string]$OcctPrefix = $env:ANGELO_OCCT_PREFIX,
    [string]$Generator = "Visual Studio 17 2022",
    [string]$Toolset = "ClangCL"
)
$ErrorActionPreference = "Stop"

$SourceDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $OcctPrefix) {
    foreach ($cand in @("C:\occt", "C:\OpenCASCADE", "$env:VCPKG_ROOT\installed\x64-windows")) {
        if ($cand -and (Test-Path (Join-Path $cand "include\opencascade"))) {
            $OcctPrefix = $cand
            break
        }
    }
}
if (-not $OcctPrefix -or -not (Test-Path (Join-Path $OcctPrefix "include\opencascade"))) {
    throw "OpenCASCADE headers not found (set ANGELO_OCCT_PREFIX or pass -OcctPrefix)."
}

New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path

$TmpBuild = Join-Path $env:TEMP ("angelo-occt-win-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $TmpBuild | Out-Null
try {
    $cmakeArgs = @(
        "-S", (Join-Path $SourceDir "intern\angelo_occt"),
        "-B", $TmpBuild,
        "-G", $Generator,
        "-A", "x64",
        "-T", $Toolset,
        "-DCMAKE_PREFIX_PATH=$OcctPrefix"
    )
    if ($env:OpenCASCADE_DIR) {
        $cmakeArgs += "-DOpenCASCADE_DIR=$($env:OpenCASCADE_DIR)"
    }
    Write-Host "Configuring angelo_occt.dll from $OcctPrefix..."
    & cmake @cmakeArgs
    if ($LASTEXITCODE -ne 0) { throw "CMake configure for angelo_occt failed ($LASTEXITCODE)" }

    & cmake --build $TmpBuild --config Release --parallel
    if ($LASTEXITCODE -ne 0) { throw "CMake build for angelo_occt failed ($LASTEXITCODE)" }

    $builtDll = Get-ChildItem -Path $TmpBuild -Recurse -Filter "angelo_occt.dll" -File | Select-Object -First 1
    if (-not $builtDll) { throw "angelo_occt.dll was not produced in $TmpBuild" }
    Copy-Item -LiteralPath $builtDll.FullName -Destination (Join-Path $OutDir "angelo_occt.dll") -Force

    # Stage the full transitive PE DLL dependency closure for angelo_occt.dll from $OcctPrefix
    # (handles OCCT 7.7/7.8/7.9+ transitive dependencies such as TKXCAF/TKLCAF/TKCAF/TKDESTEP
    # without brittle hardcoded DLL lists) while deduplicating DLLs already shipped in $parentBin.
    $parentBin = Split-Path -Parent (Split-Path -Parent $OutDir)
    $parentDlls = @{}
    if (Test-Path $parentBin) {
        Get-ChildItem -Path $parentBin -Filter "*.dll" -File -ErrorAction SilentlyContinue | ForEach-Object {
            $parentDlls[$_.Name.ToLowerInvariant()] = $true
        }
    }
    $occtBinCandidates = @(
        (Join-Path $OcctPrefix "win64\vc14\bin"),
        (Join-Path $OcctPrefix "win64\clang\bin"),
        (Join-Path $OcctPrefix "bin")
    ) | Where-Object { Test-Path $_ }

    $outDll = Join-Path $OutDir "angelo_occt.dll"
    $pyExe = Get-ChildItem -Path $parentBin -Recurse -Filter "python.exe" -File -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
    if (-not $pyExe) { $pyExe = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source) }
    if (-not $pyExe) { $pyExe = (Get-Command py -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source) }

    $staged = 1
    if ($pyExe -and $occtBinCandidates.Count -gt 0) {
        $pyHelper = @'
import ctypes, os, shutil, struct, sys
from pathlib import Path

root_dll = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
parent_bin = Path(sys.argv[3])
search_dirs = [Path(p) for p in sys.argv[4:] if Path(p).is_dir()]

def pe_imports(path: Path) -> list[str]:
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return []
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off:pe_off+4] != b"PE\x00\x00":
        return []
    nsec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    imp_dir_off = opt_off + (120 if magic == 0x20B else 104)
    imp_rva = struct.unpack_from("<I", data, imp_dir_off)[0]
    if imp_rva == 0:
        return []
    secs = []
    sec_off = opt_off + opt_sz
    for i in range(nsec):
        s = sec_off + i * 40
        vsz, vrva, rsz, rptr = struct.unpack_from("<IIII", data, s + 8)
        secs.append((vrva, max(vsz, rsz), rptr))
    def rva_to_off(rva: int):
        for vrva, span, rptr in secs:
            if vrva <= rva < vrva + span:
                return rptr + (rva - vrva)
        return None
    off = rva_to_off(imp_rva)
    if off is None:
        return []
    names = []
    while off + 20 <= len(data):
        ilt, _ts, _fc, name_rva, iat = struct.unpack_from("<IIIII", data, off)
        if ilt == 0 and name_rva == 0 and iat == 0:
            break
        noff = rva_to_off(name_rva)
        if noff is not None:
            end = data.find(b"\x00", noff)
            if end > noff:
                names.append(data[noff:end].decode("ascii", errors="ignore"))
        off += 20
    return names

available = {}
for d in search_dirs:
    for f in d.glob("*.dll"):
        available.setdefault(f.name.lower(), f)
parent_dlls = {f.name.lower() for f in parent_bin.glob("*.dll")} if parent_bin.is_dir() else set()

queue = [root_dll]
visited = {root_dll.name.lower()}
copied = []
while queue:
    cur = queue.pop(0)
    for dep in pe_imports(cur):
        dl = dep.lower()
        if dl in visited:
            continue
        visited.add(dl)
        if dl in parent_dlls:
            continue
        src = available.get(dl)
        if src is not None:
            dst = out_dir / src.name
            shutil.copy2(src, dst)
            copied.append(src.name)
            queue.append(dst)

# Smoke-test loading angelo_occt.dll with staged dependency closure + parent_bin
handles = [os.add_dll_directory(str(out_dir))]
if parent_bin.is_dir():
    handles.append(os.add_dll_directory(str(parent_bin)))
try:
    lib = ctypes.WinDLL(str(root_dll))
    ver_fn = lib.angelo_occt_version
    ver_fn.restype = ctypes.c_char_p
    ver = (ver_fn() or b"").decode("utf-8", errors="replace")
    print(f"OK staged={1 + len(copied)} version={ver}")
finally:
    for h in handles:
        h.close()
'@
        $tmpPy = Join-Path $TmpBuild "stage_occt_deps.py"
        Set-Content -Path $tmpPy -Value $pyHelper -Encoding UTF8
        $res = & $pyExe $tmpPy $outDll $OutDir $parentBin @occtBinCandidates
        if ($LASTEXITCODE -ne 0) { throw "OCCT Windows DLL transitive closure / LoadLibrary smoke test failed ($LASTEXITCODE): $res" }
        Write-Host "OCCT Windows bundle verified: $res"
    } else {
        # Fallback without Python: bundle all TK*.dll & tbb*.dll present in OCCT bin directories
        foreach ($binDir in $occtBinCandidates) {
            Get-ChildItem -Path $binDir -Filter "*.dll" -File | ForEach-Object {
                $nameLower = $_.Name.ToLowerInvariant()
                if ($parentDlls.ContainsKey($nameLower)) { return }
                if ($nameLower -match "^(tk|tbb).*\.dll$") {
                    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $OutDir $_.Name) -Force
                    $staged++
                }
            }
        }
        Write-Host "Bundled $staged native OCCT DLLs into $OutDir (fallback glob)"
    }
} finally {
    Remove-Item -LiteralPath $TmpBuild -Recurse -Force -ErrorAction SilentlyContinue
}
