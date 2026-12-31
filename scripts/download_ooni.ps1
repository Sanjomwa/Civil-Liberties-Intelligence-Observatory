# Download OONI raw measurements for Kenya from OONI's public S3 bucket (no account needed).
# Requires the AWS CLI. Afterwards, move the files into data/dev/ooni/ooni-kenya-censorship/.
#
# Bucket layout: s3://ooni-data-eu-fra/raw/<YYYYMMDD>/<HH>/<CC>/<folder>/<file>.jsonl.gz
# Folder names drop the underscore that each record's test_name keeps
# (webconnectivity, facebookmessenger), so the patterns below use the folder names.
# Re-running resumes: aws s3 sync skips files already downloaded.
# "Done." appears only when every day succeeded. Otherwise the failed days are listed
# and the exit code is 1.

$BaseDir   = "C:\ooni-kenya-censorship"
$StartDate = "2023-06-01"
$EndDate   = "2025-06-30"

# The bucket sorts files by upload day, and a test that ran in the window can be uploaded
# after it closed. So the loop goes on for this many upload days after $EndDate. The
# reader filters by each test's start time, so the extra files add only tests that ran
# inside the window.
$UploadGraceDays = 14

# Web Connectivity is large: about 115 MB a day for Kenya, roughly 90 GB for
# 2023-06-01 to 2025-06-30 (OONI file listings sampled 2026-11-05).
# Off by default. Set to $true only after planning disk space, storage and cost.
$IncludeWebConnectivity = $false

$Tests = @("whatsapp", "telegram", "facebookmessenger", "signal", "tor", "psiphon", "dnscheck")
if ($IncludeWebConnectivity) { $Tests += "webconnectivity" }

$includes = @()
foreach ($t in $Tests) { $includes += "--include"; $includes += "*/KE/$t/*.jsonl.gz" }

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Host "The AWS CLI (aws) isn't installed or isn't on the PATH. Nothing was downloaded." -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $BaseDir | Out-Null
$env:AWS_S3_MAX_CONCURRENT_REQUESTS = "80"

Write-Host "OONI Kenya download: $StartDate to $EndDate, and $UploadGraceDays more upload days; tests: $($Tests -join ', ')" -ForegroundColor Green

$failedDays = @()
$current = Get-Date $StartDate
$end = (Get-Date $EndDate).AddDays($UploadGraceDays)
while ($current -le $end) {
    $dateStr = $current.ToString("yyyyMMdd")
    Write-Host "-> $dateStr" -ForegroundColor Cyan
    foreach ($attempt in 1, 2) {
        # Not 0 to begin with: if aws can't start at all, PowerShell leaves the old value.
        $global:LASTEXITCODE = -1
        aws s3 sync --no-sign-request "s3://ooni-data-eu-fra/raw/$dateStr/" $BaseDir --exclude "*" @includes | Out-Null
        if ($LASTEXITCODE -eq 0) { break }
        if ($attempt -eq 1) {
            Write-Warning "$dateStr failed (exit code $LASTEXITCODE). Trying once more in 10 seconds."
            Start-Sleep -Seconds 10
        } else {
            Write-Warning "$dateStr failed twice (exit code $LASTEXITCODE)."
            $failedDays += $dateStr
        }
    }
    $current = $current.AddDays(1)
}

# A requested test with no files usually means its folder name is wrong. Say so.
foreach ($t in $Tests) {
    $n = (Get-ChildItem -Path $BaseDir -Recurse -Filter "*_KE_$t.*.jsonl.gz" -ErrorAction SilentlyContinue | Measure-Object).Count
    if ($n -eq 0) {
        Write-Warning "No files for '$t' under $BaseDir. Check the folder name in the bucket."
    } else {
        Write-Host "${t}: $n files"
    }
}

if ($failedDays.Count -gt 0) {
    Write-Host "`nNot complete. $($failedDays.Count) day(s) failed twice: $($failedDays -join ', ')" -ForegroundColor Red
    Write-Host "Re-run to fetch them; files already downloaded are skipped." -ForegroundColor Red
    exit 1
}

Write-Host "`nDone. Re-run to resume; files already downloaded are skipped." -ForegroundColor Green
