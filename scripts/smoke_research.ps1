param([string]$Origin = 'http://127.0.0.1:8794', [string]$Output = 'artifacts/research-acceptance-links.json')

$ErrorActionPreference = 'Stop'
$api = "$Origin/api/v1"
$reports = @{}
foreach ($directory in @('digits-study', 'digits-unrelated')) {
    $body = @{directory=$directory} | ConvertTo-Json
    $workspace = Invoke-RestMethod -Method Post -Uri "$api/research/workspaces" -ContentType 'application/json' -Body $body
    $project = "$api/projects/$($workspace.project_id)"
    for ($attempt=0; $attempt -lt 15; $attempt++) {
        $runs = Invoke-RestMethod "$project/runs"
        $state = (Invoke-RestMethod "$api/research/workspaces").workspaces | Where-Object project_id -eq $workspace.project_id
        if ($runs.Count -ge 2 -and $state.papers.Count) { break }
        Start-Sleep -Seconds 2
    }
    $body = @{
        baseline_id = ($runs | Where-Object run_id -eq 'forest-leaf5').id
        candidate_id = ($runs | Where-Object run_id -eq 'forest-full').id
        mode = 'research'
    } | ConvertTo-Json
    $review = Invoke-RestMethod -Method Post -Uri "$project/reviews" -ContentType 'application/json' -Body $body
    $reports[$directory] = "$project/reviews/$($review.review_id)"
    Write-Host "$directory : $($review.review_id)"
}
$reports | ConvertTo-Json | Set-Content $Output
for ($attempt=0; $attempt -lt 90; $attempt++) {
    $results = foreach ($directory in $reports.Keys) {
        $review = Invoke-RestMethod $reports[$directory]
        $report = $review.report
        $diagnosis = $report.research_diagnosis
        [pscustomobject]@{
            project=$directory; state=$review.execution_status; diagnosis=$diagnosis.status; model=$diagnosis.model
            retrieval=$diagnosis.search_method; embedding_requests=$diagnosis.embedding_requests
            embedding_tokens=$diagnosis.embedding_tokens; recommendations=$diagnosis.suggestions.Count
            reference_gap=@($report.paper_comparisons | ForEach-Object reference_delta) -join ', '
            pages=@($diagnosis.suggestions | ForEach-Object { $_.citation.page })
            notes=$diagnosis.notes; reason=$diagnosis.reason
        }
    }
    if (@($results | Where-Object { $_.state -notin @('finished','failed') }).Count -eq 0) {
        $results | ConvertTo-Json -Depth 4
        if (@($results | Where-Object { $_.state -eq 'failed' }).Count) { exit 1 }
        exit 0
    }
    Start-Sleep -Seconds 3
}
throw 'The review queue did not finish within 270 seconds.'
