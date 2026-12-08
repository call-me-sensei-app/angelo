# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Release handshake used by the rendered builder queue.

function Read-AngeloSigningReleaseObject([string]$Gcloud, $Object) {
    $temp = [IO.Path]::GetTempFileName()
    try {
        $read = Invoke-AngeloSigningStorage $Gcloud @('storage', 'cp', '--quiet', $Object.storage_url, $temp)
        if (-not $read -or $read.Code -ne 0) { return }
        $bytes = [IO.File]::ReadAllBytes($temp)
        if ($bytes.Length -gt 4096) { return }
        $encoding = [Text.Encoding]::GetEncoding(20127, [Text.EncoderFallback]::ExceptionFallback,
                                                       [Text.DecoderFallback]::ExceptionFallback)
        $raw = $encoding.GetString($bytes)
        if ($raw -cnotmatch '\A[^\r\n]+\n\z') { return }
        return @{ Line = $raw.Substring(0, $raw.Length - 1)
                  Hash = (Get-FileHash -LiteralPath $temp -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() }
    } finally { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
}

function Test-AngeloSigningReleaseMetadata($Object, [string]$Token, [string]$Digest) {
    $fields = $Object.custom_fields
    return @($fields.PSObject.Properties).Count -eq 2 -and
        $fields.'angelo-signing-release' -ceq $Token -and $fields.'angelo-signing-plan-sha256' -ceq $Digest
}

function Complete-AngeloSigningRelease([string]$Gcloud, [string]$Bucket, [string]$Journal) {
    $markerUri = "gs://$Bucket/cmd-release"
    $prefix = "gs://$Bucket/signing-releases/$script:SigningQueueNonce"
    $permitUri = "$prefix/permit"
    $permit = Get-AngeloSigningObject $Gcloud $permitUri
    if (-not $permit) { return $false }
    $pin = Read-AngeloSigningReleaseObject $Gcloud $permit
    if (-not $pin) { return $false }
    $fields = $pin.Line.Split('|')
    if ($fields.Count -ne 8 -or $fields[0] -cne 'drain-v1' -or $fields[1] -cne $script:SigningQueueNonce -or
        $fields[2] -cne $script:SigningQueueCut -or $fields[3] -cne $script:SigningQueueInstance -or
        $fields[4] -cnotmatch '\A[-+:.T0-9Z]+\z' -or $fields[5] -cnotmatch '\A[0-9a-f]{32}\z' -or
        $fields[6] -cnotmatch '\A[1-9][0-9]*\z' -or $fields[7] -cnotmatch '\A[0-9a-f]{64}\z') { return $false }
    $token, $generation, $digest = $fields[5..7]
    if (-not (Test-AngeloSigningReleaseMetadata $permit $token $digest)) { return $false }
    $saved = Join-Path $Journal 'release-deleted'
    $witness = "$($pin.Line)|$($permit.generation)|queue-empty`n"
    if (Test-Path -LiteralPath $saved) {
        if ([IO.File]::ReadAllText($saved) -cne $witness) { return $false }
    } else {
        $marker = Get-AngeloSigningObject $Gcloud $markerUri
        if (-not $marker -or "$($marker.generation)" -cne $generation -or
            -not (Test-AngeloSigningReleaseMetadata $marker $token $digest)) { return $false }
        $plan = Read-AngeloSigningReleaseObject $Gcloud $marker
        if (-not $plan -or $plan.Hash -cne $digest) { return $false }
        $scope = $plan.Line.Split('|')
        if ($scope.Count -ne 15 -or $scope[3] -cne $Bucket -or $scope[4] -cne $script:SigningQueueSlug -or
            $scope[8] -cne 'drain-v1' -or $scope[9] -cne $fields[2] -or $scope[10] -cne $fields[1] -or
            $scope[11] -cne $fields[3] -or $scope[12] -cne $fields[4] -or $scope[13] -cne $token -or
            $scope[14] -cnotmatch '\A[1-9][0-9]{0,11}\z') { return $false }
        if (-not (Test-AngeloSigningQueueDrained $Gcloud $Bucket $Journal) -or
            -not (Test-AngeloSigningQueueSidecar $Gcloud $permitUri @(
                "angelo-signing-release=$token", "angelo-signing-plan-sha256=$digest"
            ) $pin.Hash ([string]$permit.generation))) { return $false }

        $removed = Invoke-AngeloSigningStorage $Gcloud @('storage', 'rm', '--quiet', "--if-generation-match=$generation", $markerUri)
        # The completed job must report an actual exit zero. SDK progress can be on stderr.
        if (-not $removed -or $removed.Code -ne 0) { return $false }
        # Remember the acknowledged conditional delete across witness retries.
        # Bare absence cannot authorize a new witness.
        [IO.File]::WriteAllText($saved, $witness)
    }
    $listing = Get-AngeloSigningQueueListing $Gcloud $markerUri
    if (-not $listing -or $listing.Entries.Count -ne 0 -or
        -not (Test-AngeloSigningQueueDrained $Gcloud $Bucket $Journal)) { return $false }
    $hash = (Get-FileHash -LiteralPath $saved -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $metadata = @("angelo-signing-release=$token", "angelo-signing-plan-sha256=$digest")
    return (Publish-AngeloSigningQueueSidecar $Gcloud "$prefix/drained" $metadata $saved $hash)
}
