param(
    [ValidateSet('simple', 'medium', 'advanced')][string[]]$Cases = @('simple', 'medium', 'advanced'),
    [string]$Origin = 'http://127.0.0.1:8787',
    [string]$Output = 'artifacts/traffic-acceptance'
)

$ErrorActionPreference = 'Stop'
$api = "$Origin/api/v1"
$runs = @{
    simple = @('traffic-vpn-rf', 'rf-25', 'rf-100')
    medium = @('traffic-iscx-cnn-lstm', 'cnn-lstm-unweighted', 'cnn-lstm-balanced')
    advanced = @('traffic-etbert', 'etbert-seq32', 'etbert-seq64')
}

function Send-Json($method, $url, $data) {
    Invoke-RestMethod -Method $method -Uri $url -ContentType 'application/json; charset=utf-8' -Body ($data | ConvertTo-Json -Depth 12 -Compress)
}

$pending = @{}
foreach ($case in $Cases) {
    $directory, $referenceId, $candidateId = $runs[$case]
    $workspace = Send-Json Post "$api/research/workspaces" @{directory=$directory}
    $project = "$api/projects/$($workspace.project_id)"
    $baseline = $null
    $candidate = $null
    for ($attempt = 0; $attempt -lt 18; $attempt++) {
        $listing = Invoke-RestMethod "$project/runs"
        $baseline = $listing | Where-Object run_id -eq $referenceId
        $candidate = $listing | Where-Object run_id -eq $candidateId
        $synced = (Invoke-RestMethod "$api/research/workspaces").workspaces | Where-Object project_id -eq $workspace.project_id
        if ($baseline -and $candidate -and $synced.papers.Count) { break }
        Start-Sleep -Seconds 2
    }
    if (!$baseline -or !$candidate -or !$synced.papers.Count) { throw "Incomplete workspace: $directory" }
    if ($baseline.split_fingerprint.digest -cne $candidate.split_fingerprint.digest) { throw "Mismatched test split: $directory" }
    $policy = Invoke-RestMethod "$project/rules"
    if ($policy.config.primary_metric -ne 'macro_f1') {
        $rules = @(@{rule_id='macro-f1-drop';metric_key='macro_f1';regression_threshold=0.01})
        $rules += @($baseline.slice_metrics.PSObject.Properties.Name | ForEach-Object {
            @{rule_id="recall-$_";metric_key='recall';slice_key=$_;regression_threshold=0.03;min_support=50}
        })
        Send-Json Put "$project/rules" @{expected_version=$policy.active_version;config=@{version='v1';primary_metric='macro_f1';rules=$rules}} | Out-Null
    }
    $review = Send-Json Post "$project/reviews" @{baseline_id=$baseline.id;candidate_id=$candidate.id;mode='research'}
    $pending[$case] = "$project/reviews/$($review.review_id)"
    Write-Host "$case - $($review.review_id)"
}

New-Item -ItemType Directory -Path $Output -Force | Out-Null
for ($attempt = 0; $attempt -lt 75 -and $pending.Count; $attempt++) {
    foreach ($case in @($pending.Keys)) {
        $detail = Invoke-RestMethod $pending[$case]
        if ($detail.execution_status -eq 'failed') { throw "Review worker failed for $case" }
        if ($detail.execution_status -ne 'finished') { continue }
        if ($detail.comparison_status -ne 'comparable') { throw "Unexpected comparison scope for $case" }
        $samples = Invoke-RestMethod ($pending[$case] + '/sample-review')
        if ($samples.status -ne 'ready') { throw "Failed to read aligned predictions for $case" }
        $detail | ConvertTo-Json -Depth 80 | Set-Content -Encoding utf8 "$Output/$case-report.json"
        $samples | ConvertTo-Json -Depth 40 | Set-Content -Encoding utf8 "$Output/$case-samples.json"
        $diagnosis = $detail.report.research_diagnosis
        [pscustomobject]@{case=$case;review_id=$detail.review_id; samples=$samples.sample_count; new_errors=$samples.new_errors;
          fixed_errors=$samples.fixed_errors; status=$diagnosis.status; model=$diagnosis.model; search=$diagnosis.search_method;
          citation_pages=@($diagnosis.suggestions | ForEach-Object { $_.citation.page }); reason=$diagnosis.reason} | ConvertTo-Json -Compress
        $pending.Remove($case)
    }
    if ($pending.Count) { Start-Sleep -Seconds 3 }
}
if ($pending.Count) { throw "Timed out waiting for: $($pending.Keys -join ', ')" }
