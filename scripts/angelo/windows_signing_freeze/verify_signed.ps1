# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# verify_signed.ps1 (queued on build4 during a hold): prove the signed MSI differs from the frozen, gated unsigned MSI
# by signatures alone. Fails closed; nothing compared counts as a failure (break-it review 2026-10-22 fixes).
# Inputs from gs://<bucket>/frozen/<commit>/ (the commit the owner set in metadata): manifest.json, the gated MSI,
# signed/<msi name> at the generation in ANGELO_SIGNED_MSI_OBJECT (the signing VM's, with its owner-attested SHA-256),
# certificate.cer.
#   1. The signed MSI carries a valid, timestamped signature by the pinned release certificate.
#   2. Every stream and storage of both MSIs is identical (sigcheck.py msi) except the signature streams, the cabinets
#      (step 3) and the File and MsiFileHash tables (step 4); the summary information stream included.
#   3. Administrative installs (msiexec /a: extracted, nothing installed) hold the same files. A PE file unsigned in the
#      gated MSI must be "that file plus a signature" by structure (sigcheck.py pe), with our valid timestamped
#      signature; a vendor-signed one must be byte-identical; every other file must be byte-identical.
#   4. The File and MsiFileHash tables, exported by Windows Installer, have the same rows both ways; only FileSize (File)
#      and the hash columns (MsiFileHash) of the signed PE files' rows may differ.
#   5. Every summary information property is identical: id, type and value, and the stream byte for byte
#      (msi_summary.py compare, read as data; a read that fails is a failure, never "identical").
# Output: create-only verify.json and its generation-qualified ARTIFACT witness for ANGELO_SIGNING_TRANSFER_ID.
$ErrorActionPreference = "Continue"
function Say([string]$Text) { Write-Output ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Text) }
function Fail([string]$Why) { Say "FAIL verify: $Why"; exit 1 }
function Get-Sha([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return "missing" }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Get-Meta([string]$Name) {
    try { [string](Invoke-RestMethod -Headers @{ "Metadata-Flavor" = "Google" } -Uri "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$Name") } catch { "" }
}
$src = "C:\angelo\src"
$gcloud = @("C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
            "C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd") | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
$bucket = Get-Meta "angelo-bucket"
$commit = Get-Meta "angelo-src-commit"
$signedSha = (Get-Meta "angelo-release-signed-msi-sha256").ToLowerInvariant()
$signSetSha = (Get-Meta "angelo-release-sign-set-sha256").ToLowerInvariant()   # subset mode (eSigner fallback)
if ($signSetSha -and $signSetSha -notmatch "^[0-9a-f]{64}$") { Fail "metadata angelo-release-sign-set-sha256 is not a SHA-256" }
if (-not $gcloud -or -not $bucket -or $commit -notmatch "^[0-9a-f]{40}$") { Fail "gcloud, metadata angelo-bucket or angelo-src-commit is missing" }
$gatedSha = (Get-Meta "angelo-release-gated-msi-sha256").ToLowerInvariant()
if ($gatedSha -notmatch "^[0-9a-f]{64}$") { Fail "metadata angelo-release-gated-msi-sha256 (the gated MSI, set by the owner) is missing" }
$status = @(& git -C $src status --porcelain --untracked-files=no 2>$null); $gitExit = $LASTEXITCODE   # a failed status is never "clean" (R3-4)
if ($gitExit -ne 0 -or $status) { Fail "the source tree has changes against $commit (or git status failed: $gitExit)" }
if ($signedSha -notmatch "^[0-9a-f]{64}$") { Fail "metadata angelo-release-signed-msi-sha256 (the signing VM's signed MSI, set by the owner) is missing" }
if ((& git -C $src rev-parse HEAD 2>$null | Select-Object -First 1) -ne $commit) { Fail "the source tree is not the owner's $commit" }
if (Test-Path -LiteralPath (Join-Path $src "scripts\angelo\windows_release_toolchain.ps1")) { . (Join-Path $src "scripts\angelo\windows_release_toolchain.ps1") }
# The build folder the verified tree names (toolset + Blender series, e.g. ..._Release_5.3), as the kit's freeze_staging.ps1
# reads it; a hard-coded 1.0.x name read a stale 5.2 staging tree on the 2.0.0 cut (11-17). Fails closed: no guessed folder.
if (-not (Get-Command Get-AngeloReleaseBuildDir -CommandType Function -ErrorAction SilentlyContinue)) { Fail "the verified tree defines no Get-AngeloReleaseBuildDir" }
$build = Get-AngeloReleaseBuildDir $src
if (-not (Test-Path -LiteralPath $build)) { Fail "the build folder $build is missing" }
$python = Get-ChildItem -LiteralPath (Join-Path $build "bin\Release") -Recurse -Filter python.exe -File | Where-Object { $_.FullName -match "\\python\\bin\\python\.exe$" } | Select-Object -First 1
if (-not $python) { Fail "no bundled python.exe" }
. (Join-Path $src "scripts\angelo\windows_pe_digest.ps1")
$work = "C:\angelo\verify-$($commit.Substring(0, 12))"
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $work, "$work\in" | Out-Null
foreach ($name in "manifest.json", "certificate.cer") {
    & $gcloud storage cp --quiet "gs://$bucket/frozen/$commit/$name" "$work\in\$name" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "$name could not be fetched" }
}
$manifest = Get-Content -LiteralPath "$work\in\manifest.json" -Raw | ConvertFrom-Json
$name = $manifest.msi.name
$signedObject = $env:ANGELO_SIGNED_MSI_OBJECT
$transfer = $env:ANGELO_SIGNING_TRANSFER_ID
if ($name -cnotmatch '\A[A-Za-z0-9][A-Za-z0-9._-]*\.msi\z' -or $transfer -cnotmatch '\A[0-9a-f]{32}\z') {
    Fail "unsafe MSI name or missing signing transfer ID"
}
$signedPattern = '\A' + [regex]::Escape("gs://$bucket/frozen/$commit/signed/$name") + '#[1-9][0-9]*\z'
if ($signedObject -cnotmatch $signedPattern) { Fail "signed MSI object does not name the canonical object generation" }
& $gcloud storage cp --quiet "gs://$bucket/frozen/$commit/$name" "$work\in\unsigned.msi" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "the gated MSI could not be fetched" }
& $gcloud storage cp --quiet $signedObject "$work\in\signed.msi" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "the exact signed MSI generation could not be fetched" }
if ($manifest.msi.sha256 -cne $gatedSha -or (Get-Sha "$work\in\unsigned.msi") -cne $gatedSha) { Fail "the unsigned MSI is not the gated one the owner attested ($gatedSha)" }
if ((Get-Sha "$work\in\signed.msi") -cne $signedSha) { Fail "the signed MSI is not the signing VM's (metadata angelo-release-signed-msi-sha256)" }
Copy-Item -LiteralPath (Join-Path $src "scripts\angelo\msi_compound.py") -Destination $work
[IO.File]::WriteAllText("$work\sigcheck.py", @'
@@SIGCHECK@@
'@, (New-Object System.Text.UTF8Encoding($false)))
[IO.File]::WriteAllText("$work\msi_summary.py", @'
@@MSISUMMARY@@
'@, (New-Object System.Text.UTF8Encoding($false)))
$certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2("$work\in\certificate.cer")
$identity = Get-Content -LiteralPath (Join-Path $src "scripts\modules\angelo_identity.json") -Raw | ConvertFrom-Json
if ($certificate.Thumbprint -notin @($identity.windows.authenticode_certificates)) { Fail "certificate.cer is not pinned in angelo_identity.json" }
# The sign set as install-relative paths (a staged name is <package>/<component>/<path below the install folder>).
$signSet = $null
if ($signSetSha) {
    & $gcloud storage cp --quiet "gs://$bucket/frozen/$commit/signset.txt" "$work\in\signset.txt" 2>&1 | Out-Null
    if ((Get-Sha "$work\in\signset.txt") -cne $signSetSha) { Fail "signset.txt is not the set the owner attested ($signSetSha)" }
    # Parsed in a loop, not a pipeline: a refusal keeps its reason in the log (subset review L3).
    $signSet = @()
    $manifestNames = @($manifest.files.PSObject.Properties | ForEach-Object { ($_.Name -split "/")[-1].ToLowerInvariant() })
    foreach ($line in (Get-Content -LiteralPath "$work\in\signset.txt")) {
        $entry = $line.Trim(); if (-not $entry) { continue }
        $parts = $entry -split "/"
        if ($parts.Count -lt 3 -or -not $manifest.files.PSObject.Properties[$entry]) { Fail "sign set entry '$entry' is not a staged name of the frozen build" }
        $leaf = $parts[-1].ToLowerInvariant()
        if (@($manifestNames | Where-Object { $_ -ceq $leaf }).Count -ne 1) { Fail "sign set entry '$entry' has a name that is not unique in the build" }
        $signSet += ($parts[2..($parts.Count - 1)] -join "\")
    }
    if (-not $signSet) { Fail "the sign set is empty" }
}
$report = [ordered]@{ commit = $commit; unsigned_msi_sha256 = $manifest.msi.sha256; signed_msi_sha256 = $signedSha; certificate = $certificate.Thumbprint }
function Test-Ours($Signature) {
    return $Signature.Status -eq "Valid" -and $Signature.SignerCertificate.Thumbprint -eq $certificate.Thumbprint -and [bool]$Signature.TimeStamperCertificate
}

# 1. The MSI's own signature.
if (-not (Test-Ours (Get-AuthenticodeSignature -LiteralPath "$work\in\signed.msi"))) { Fail "the signed MSI's signature is not a valid, timestamped one by $($certificate.Thumbprint)" }
Say "signed MSI: valid, timestamped, $($certificate.Subject)"

# Windows Installer's own view of both (tables and summary information).
$installer = New-Object -ComObject WindowsInstaller.Installer
function Invoke-Com($Object, [string]$Member, [string]$Kind, [object[]]$Arguments) { $Object.GetType().InvokeMember($Member, $Kind, $null, $Object, $Arguments) }
function Export-Table([string]$Msi, [string]$Table, [string]$Folder) {
    New-Item -ItemType Directory -Force $Folder | Out-Null
    $db = Invoke-Com $installer "OpenDatabase" "InvokeMethod" @($Msi, 0)
    [void](Invoke-Com $db "Export" "InvokeMethod" @($Table, $Folder, "$Table.idt"))
    if (-not (Test-Path -LiteralPath (Join-Path $Folder "$Table.idt"))) { throw "the $Table table of $Msi could not be exported" }
    return @(Get-Content -LiteralPath (Join-Path $Folder "$Table.idt") | Select-Object -Skip 3)
}
$media = @(Export-Table "$work\in\unsigned.msi" "Media" "$work\tables-unsigned")
$cabinets = @($media | ForEach-Object { ($_ -split "`t")[3] } | Where-Object { $_ -like "#*" } | ForEach-Object { $_.Substring(1) })
if (-not $cabinets) { Fail "the gated MSI embeds no cabinet" }

# 2. Every stream and storage, byte for byte.
$streams = (& $python.FullName -I -B "$work\sigcheck.py" msi "$work\in\unsigned.msi" "$work\in\signed.msi" $certificate.Thumbprint @cabinets 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { Fail "MSI streams: $streams" }
Say $streams

# 3. The files, from administrative installs.
foreach ($kind in "unsigned", "signed") {
    $process = Start-Process msiexec.exe -ArgumentList "/a `"$work\in\$kind.msi`" /qn TARGETDIR=`"$work\$kind`" /L*v `"$work\admin-$kind.log`"" -Wait -PassThru
    if ($process.ExitCode -ne 0) { Fail "msiexec /a $kind.msi exited $($process.ExitCode)" }
}
function Get-Tree([string]$Root) {
    $tree = @{}
    Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Where-Object { $_.DirectoryName -ne $Root -or $_.Extension -ne ".msi" } |
        ForEach-Object { $tree[$_.FullName.Substring($Root.Length + 1)] = $_.FullName }
    return $tree
}
$u = Get-Tree "$work\unsigned"; $s = Get-Tree "$work\signed"
if ($u.Count -lt 100) { Fail "the administrative install holds $($u.Count) files" }
$onlyU = @($u.Keys | Where-Object { -not $s.ContainsKey($_) }); $onlyS = @($s.Keys | Where-Object { -not $u.ContainsKey($_) })
if ($onlyU -or $onlyS) { Fail ("different files: {0} only unsigned ({1}), {2} only signed ({3})" -f $onlyU.Count, (($onlyU | Select-Object -First 5) -join ", "), $onlyS.Count, (($onlyS | Select-Object -First 5) -join ", ")) }
$signedPe = @(); $vendor = 0; $vendorFiles = @(); $same = 0; $problems = @()
foreach ($rel in ($u.Keys | Sort-Object)) {
    $a = $u[$rel]; $b = $s[$rel]
    $isPe = $false
    try { $digestA = Get-AuthenticodePeDigest $a; $isPe = $true } catch { $digestA = $null }
    if (-not $isPe) {
        if ((Get-Sha $a) -cne (Get-Sha $b)) { $problems += "$rel`: not byte-identical" } else { $same++ }
        continue
    }
    $before = Get-AuthenticodeSignature -LiteralPath $a
    # Subset mode: an unsigned file outside the owner's set stays unsigned and byte-identical.
    $inSet = $true
    if ($signSet) { $inSet = @($signSet | Where-Object { $rel -ieq $_ -or $rel.EndsWith("\" + $_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 }
    if ($before.Status -eq "NotSigned" -and -not $inSet) {
        if ((Get-Sha $a) -cne (Get-Sha $b)) { $problems += "$rel`: outside the sign set, yet changed" } else { $same++ }
        continue
    }
    if ($before.Status -eq "NotSigned") {
        $structure = (& $python.FullName -I -B "$work\sigcheck.py" pe $a $b $certificate.Thumbprint 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) { $problems += "$rel`: $structure"; continue }
        if (-not (Test-Ours (Get-AuthenticodeSignature -LiteralPath $b))) { $problems += "$rel`: not signed by $($certificate.Thumbprint) with a timestamp"; continue }
        $signedPe += $rel
    } else {
        # Never re-signed, counter-signed or stripped: a vendor's signed file ships byte-identical.
        if ((Get-Sha $a) -cne (Get-Sha $b)) { $problems += "$rel`: a vendor-signed file changed"; continue }
        $vendor++; $vendorFiles += $rel
    }
}
if ($problems) { $problems | Select-Object -First 20 | ForEach-Object { Say "  $_" }; Fail "$($problems.Count) file(s) differ by more than a signature" }
if (-not $signedPe) { Fail "no PE file was signed" }
if ($signSet) {   # every set entry was signed, exactly once
    foreach ($entry in $signSet) {
        $hits = @($signedPe | Where-Object { $_ -ieq $entry -or $_.EndsWith("\" + $entry, [StringComparison]::OrdinalIgnoreCase) })
        if ($hits.Count -ne 1) { Fail "sign set entry $entry matches $($hits.Count) signed file(s), not 1" }
    }
    if ($signedPe.Count -ne $signSet.Count) { Fail "$($signedPe.Count) files were signed, the owner's set holds $($signSet.Count)" }
    $report.sign_set = @($signSet)
}
$report.files = [ordered]@{ total = $u.Count; pe_signed = $signedPe.Count; pe_vendor_unchanged = $vendor; other_identical = $same
    signed_files = @($signedPe | Sort-Object); vendor_signed_files = @($vendorFiles | Sort-Object) }
Say ("files: {0} in both; {1} PE files now ours (signature only, by structure); {2} vendor-signed unchanged; {3} others byte-identical" -f $u.Count, $signedPe.Count, $vendor, $same)

# 4. File and MsiFileHash rows, both ways.
$fileRows = @{}; $hashRows = @{}
function New-OrdinalTable { New-Object System.Collections.Hashtable ([StringComparer]::Ordinal) }   # MSI keys are case-sensitive
# Every key of both, compared ordinally (Sort-Object -Unique may fold case on Windows PowerShell 5.1: round 4).
function Get-OrdinalUnion($First, $Second) { $all = New-OrdinalTable; foreach ($k in @($First) + @($Second)) { $all[$k] = $true }; return @($all.Keys) }
foreach ($kind in "unsigned", "signed") {
    $fileRows[$kind] = New-OrdinalTable; $hashRows[$kind] = New-OrdinalTable
    foreach ($line in (Export-Table "$work\in\$kind.msi" "File" "$work\tables-$kind")) { $cells = $line -split "`t"; $fileRows[$kind][$cells[0]] = $cells }
    # MsiFileHash may be absent (no unversioned file): then it must be absent from both.
    $hashRows["$kind-present"] = $true
    try { $rows = @(Export-Table "$work\in\$kind.msi" "MsiFileHash" "$work\tables-$kind") } catch { $hashRows["$kind-present"] = $false; $rows = @() }
    foreach ($line in $rows) { $hashRows[$kind][($line -split "`t")[0]] = $line }
}
if ($fileRows.unsigned.Count -lt 100) { Fail "the File table holds $($fileRows.unsigned.Count) rows" }
if ($hashRows["unsigned-present"] -ne $hashRows["signed-present"]) { Fail "MsiFileHash is in only one MSI" }
$signedKeys = New-OrdinalTable
foreach ($key in $fileRows.unsigned.Keys) {
    $long = ($fileRows.unsigned[$key][2] -split "\|")[-1]
    if ($signSet) { if (@($signSet | Where-Object { (Split-Path $_ -Leaf) -ieq $long }).Count) { $signedKeys[$key] = $true } }
    elseif ($long -match "\.(exe|dll|pyd)$") { $signedKeys[$key] = $true }
}
$sizeOnly = 0; $tableProblems = @()
$keys = Get-OrdinalUnion $fileRows.unsigned.Keys $fileRows.signed.Keys
foreach ($key in $keys) {
    $a = $fileRows.unsigned[$key]; $b = $fileRows.signed[$key]
    if (-not $a -or -not $b) { $tableProblems += "File row $key is in only one MSI"; continue }
    if ($a.Count -ne $b.Count) { $tableProblems += "File row $key has a different column count"; continue }
    for ($i = 0; $i -lt $a.Count; $i++) {
        if ($a[$i] -ceq $b[$i]) { continue }
        if ($i -eq 3 -and $signedKeys[$key] -and [int64]$b[$i] -gt [int64]$a[$i]) { $sizeOnly++ } else { $tableProblems += "File row $key column $($i + 1): '$($a[$i])' -> '$($b[$i])'" }
    }
}
$hashKeys = Get-OrdinalUnion $hashRows.unsigned.Keys $hashRows.signed.Keys
$hashOnly = 0
foreach ($key in $hashKeys) {
    if ($hashRows.unsigned[$key] -ceq $hashRows.signed[$key]) { continue }
    if ($signedKeys[$key] -and $hashRows.unsigned[$key] -and $hashRows.signed[$key]) { $hashOnly++ } else { $tableProblems += "MsiFileHash row $key differs or is in only one MSI" }
}
if ($tableProblems) { $tableProblems | Select-Object -First 20 | ForEach-Object { Say "  $_" }; Fail "$($tableProblems.Count) File/MsiFileHash difference(s) beyond the signed files" }
if ($sizeOnly -ne $signedPe.Count) { Say "note: $sizeOnly File rows grew; $($signedPe.Count) PE files were signed (a file installed to two places has one row per place)" }
$report.tables = [ordered]@{ file_rows = $fileRows.unsigned.Count; file_size_grew = $sizeOnly; msifilehash_rows_changed = $hashOnly }
Say "tables: File rows identical both ways except FileSize on $sizeOnly signed PE rows; MsiFileHash: $hashOnly signed PE rows"

# 5. Every summary information property, read as data: the same ids, types and values, and the same stream bytes. (The
#    COM loop this replaces printed "N=" for a property it could not read, so a failed read compared as identical.)
$summary = (& $python.FullName -I -B "$work\msi_summary.py" compare "$work\in\unsigned.msi" "$work\in\signed.msi" 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { Fail "summary information differs: $summary" }
Say $summary
$report.summary = $summary

$report.streams = $streams
$reportFile = "$work\verify.json"
[IO.File]::WriteAllText($reportFile, ($report | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
$digest = (Get-FileHash -LiteralPath $reportFile -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
$uri = "gs://$bucket/frozen/$commit/verify/verify.json"
$upload = @(& $gcloud storage cp --quiet --if-generation-match=0 --print-created-message "--custom-metadata=angelo-signing-transfer=$transfer" $reportFile $uri 2>&1)
$uploadExit = $LASTEXITCODE
$upload | ForEach-Object { Say "$_" }
if ($uploadExit -ne 0) { Fail "verify.json upload exited $uploadExit" }
$created = @($upload | ForEach-Object { "$_" } | Where-Object { $_.StartsWith('Created: ') })
if ($created.Count -ne 1) { Fail "verify.json upload returned no unique creation generation" }
$match = [regex]::Match($created[0], '\ACreated: (' + [regex]::Escape($uri) + '#[1-9][0-9]*)\z')
if (-not $match.Success) { Fail "verify.json upload returned the wrong object or no generation" }
Say "ARTIFACT $($match.Groups[1].Value) sha256 $digest"
Say "PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone"
exit 0
