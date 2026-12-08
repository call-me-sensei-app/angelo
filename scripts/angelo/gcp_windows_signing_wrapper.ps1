# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Workstation template for one immutable signing transfer command.

$ErrorActionPreference = 'Stop'
$env:ANGELO_SIGNED_MSI_OBJECT = '@@signed_msi_object@@'
$env:ANGELO_SIGNING_TRANSFER_ID = '@@transfer@@'
$headers = @{ 'Metadata-Flavor' = 'Google' }
$server = 'http://metadata.google.internal/computeMetadata/v1/instance/'
if ((Invoke-RestMethod -Headers $headers -Uri ($server + 'attributes/angelo-signing-hold')) -cne '@@nonce@@') {
    throw 'wrong signing hold'
}
if ((Get-Content -LiteralPath 'C:\angelo\state\sent.commit' -Raw).Trim() -cne '@@cut@@') {
    throw 'wrong signing source'
}
Write-Output "TRANSFER @@token@@ @@input_sha256@@"
$folder = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path $folder | Out-Null
$script = Join-Path $folder '@@filename@@'
try {
    [IO.File]::WriteAllBytes($script, [Convert]::FromBase64String(@'
@@script@@
'@))
    if ((Get-FileHash -LiteralPath $script -Algorithm SHA256).Hash.ToLowerInvariant() -cne '@@input_sha256@@') {
        throw 'script digest mismatch'
    }
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & (Join-Path $PSHOME 'powershell.exe') -NoProfile -ExecutionPolicy Bypass -File $script
    $code = $global:LASTEXITCODE
    if ($null -eq $code) { throw 'no producer process exit code' }
} finally {
    Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "TRANSFER-EXIT @@token@@ $code"
exit $code
