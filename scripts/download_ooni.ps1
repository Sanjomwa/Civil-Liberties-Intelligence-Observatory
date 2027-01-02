# Download OONI raw measurements for Kenya from OONI's public S3 bucket (no account needed).
# Requires the AWS CLI. Afterwards, move the files into data/dev/ooni/ooni-kenya-censorship/.
#
# Bucket layout: s3://ooni-data-eu-fra/raw/<YYYYMMDD>/<HH>/<CC>/<folder>/<file>.jsonl.gz
# Folder names drop the underscore that each record's test_name keeps
# (webconnectivity, facebookmessenger), so the patterns below use the folder names.
# Re-running resumes: aws s3 sync skips files already downloaded.
# "Done." appears only when every day succeeded. Otherwise the failed days are listed
# and the exit code is 1.
#
# For newer months, give each period a folder of its own (docs/03-development/adding-newer-ooni-data.md):
#   ./download_ooni.ps1 -BaseDir <new folder> -StartDate 2025-07-01 -EndDate 2025-09-30
# Dates are written YYYY-MM-DD and are UTC days. Without parameters, the script asks for
# the period in Bruin/pipeline.yml (tests/test_ooni_dates.py keeps the two the same).

param(
    [string]$BaseDir   = "C:\ooni-kenya-censorship",
    [string]$StartDate = "2023-06-01",
    [string]$EndDate   = "2025-06-30",

    # Web Connectivity is large: about 115 MB a day for Kenya, roughly 90 GB for
    # June 2023 to June 2025 (OONI file listings sampled 2026-11-05).
    # Off by default. Ask for it only after planning disk space, storage and cost.
    [switch]$IncludeWebConnectivity,

    # Off by default: CLIO's rules for Facebook Messenger have never been checked on real
    # records, and two checks stop a rebuild when its rows arrive.
    [switch]$IncludeFacebookMessenger
)

# An exact format, so that no system setting can swap day and month.
function Read-Day([string]$Name, [string]$Text) {
    $day = [datetime]::MinValue
    if (-not [datetime]::TryParseExact($Text, "yyyy-MM-dd", [cultureinfo]::InvariantCulture,
                                       [System.Globalization.DateTimeStyles]::None, [ref]$day)) {
        Write-Host "$Name has to be a date like 2025-07-01; it is '$Text'. Nothing was downloaded." -ForegroundColor Red
        exit 1
    }
    return $day
}
$firstDay = Read-Day "StartDate" $StartDate
$lastDay  = Read-Day "EndDate" $EndDate
if ($lastDay -lt $firstDay) {
    Write-Host "EndDate ($EndDate) is before StartDate ($StartDate). Nothing was downloaded." -ForegroundColor Red
    exit 1
}

# The bucket sorts files by upload day, and a test that ran in the window can be uploaded
# after it closed. So the loop goes on for this many upload days after $EndDate. The
# reader filters by each test's start time, so the extra files add only tests that ran
# inside the window.
$UploadGraceDays = 14

# The last of those upload days has to be over. Until then, late uploads for the end of
# the window don't exist yet, and a download that reports no error is still incomplete.
$completeFrom = $lastDay.AddDays($UploadGraceDays + 1)
$tooEarly = [datetime]::UtcNow.Date -lt $completeFrom
function Write-TooEarly {
    Write-Warning "INCOMPLETE PERIOD: $EndDate is less than $UploadGraceDays full days ago. Tests that ran by then can still be uploaded, so the last days will lack some. Use an earlier end date, or run this again on or after $($completeFrom.ToString('yyyy-MM-dd')) (UTC)."
}

$Tests = @("whatsapp", "telegram", "signal", "tor", "psiphon", "dnscheck")
if ($IncludeFacebookMessenger) { $Tests += "facebookmessenger" }
if ($IncludeWebConnectivity) { $Tests += "webconnectivity" }

$includes = @()
foreach ($t in $Tests) { $includes += "--include"; $includes += "*/KE/$t/*.jsonl.gz" }

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Host "The AWS CLI (aws) isn't installed or isn't on the PATH. Nothing was downloaded." -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $BaseDir | Out-Null

Write-Host "OONI Kenya download: $StartDate to $EndDate, and $UploadGraceDays more upload days; tests: $($Tests -join ', ')" -ForegroundColor Green
if ($tooEarly) { Write-TooEarly }

$failedDays = @()
$current = $firstDay
$end = $lastDay.AddDays($UploadGraceDays)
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

if ($tooEarly) { Write-TooEarly }

if ($failedDays.Count -gt 0) {
    Write-Host "`nNot complete. $($failedDays.Count) day(s) failed twice: $($failedDays -join ', ')" -ForegroundColor Red
    Write-Host "Re-run to fetch them; files already downloaded are skipped." -ForegroundColor Red
    exit 1
}

Write-Host "`nDone. Re-run to resume; files already downloaded are skipped." -ForegroundColor Green
