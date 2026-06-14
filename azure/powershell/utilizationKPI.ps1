#Requires -Modules Az.Accounts

<#
.SYNOPSIS
    Reports tenant-wide Azure RI and Savings Plan combined coverage and utilization.

.DESCRIPTION
    Outputs two metrics:

    Utilization  - What percentage of your purchased RI/SP commitment was actually
                   consumed. Computed as a capacity-weighted average (normalized hours)
                   across all active benefits.

    Coverage     - What percentage of your eligible spend (non-Spot, non-DevTest) was
                   protected by a Reservation or Savings Plan. Uses the amortized cost
                   dataset from Cost Management.

    Supported billing account types: EA (Enterprise Agreement), MCA (Microsoft Customer Agreement).

    Requires: PowerShell 7+, Az.Accounts module, and the following RBAC assignments
              at the billing account scope:
                - Billing Reader
                - Reservation Reader

.PARAMETER BillingAccountId
    Your EA enrollment number or MCA billing account ID.
    Found at: Azure Portal > Cost Management + Billing > Billing scopes

.PARAMETER StartDate
    Start of analysis window (yyyy-MM-dd). Defaults to the first day of the previous calendar month.

.PARAMETER EndDate
    End of analysis window (yyyy-MM-dd). Defaults to the last day of the previous calendar month.

.EXAMPLE
    .\Get-AzBenefitMetrics.ps1 -BillingAccountId "12345678"

.EXAMPLE
    .\Get-AzBenefitMetrics.ps1 -BillingAccountId "12345678" -StartDate "2025-01-01" -EndDate "2025-01-31"

.EXAMPLE
    # Capture output object for further processing
    $result = .\Get-AzBenefitMetrics.ps1 -BillingAccountId "12345678"
    $result | Export-Csv -Path ".\benefit-metrics.csv" -NoTypeInformation
#>

[CmdletBinding()]
param (
    [Parameter(Mandatory = $true)]
    [string]$BillingAccountId,

    [Parameter(Mandatory = $false)]
    [ValidatePattern('^\d{4}-\d{2}-\d{2}$')]
    [string]$StartDate,

    [Parameter(Mandatory = $false)]
    [ValidatePattern('^\d{4}-\d{2}-\d{2}$')]
    [string]$EndDate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# ─── Date Defaults (last full calendar month) ─────────────────────────────────
if (-not $StartDate -or -not $EndDate) {
    $today            = Get-Date
    $firstOfThisMonth = Get-Date -Year $today.Year -Month $today.Month -Day 1
    $lastMonth        = $firstOfThisMonth.AddMonths(-1)
    $StartDate        = $lastMonth.ToString('yyyy-MM-dd')
    $EndDate          = $firstOfThisMonth.AddDays(-1).ToString('yyyy-MM-dd')
}

Write-Host ""
Write-Host "  Azure RI / Savings Plan  -  Coverage & Utilization Report" -ForegroundColor Cyan
Write-Host "  Billing Account : $BillingAccountId"
Write-Host "  Period          : $StartDate  to  $EndDate"
Write-Host ""

# ─── Authentication ────────────────────────────────────────────────────────────
Write-Host "[1/3] Authenticating..." -ForegroundColor Yellow

try {
    $tokenObj = Get-AzAccessToken -ResourceUrl 'https://management.azure.com' -ErrorAction Stop
    $token    = $tokenObj.Token
} catch {
    throw "Failed to acquire access token. Ensure you have run Connect-AzAccount first. Error: $_"
}

$headers = @{
    'Authorization' = "Bearer $token"
    'Content-Type'  = 'application/json'
}

$baseUri              = 'https://management.azure.com'
$billingAccountScope  = "providers/Microsoft.Billing/billingAccounts/$BillingAccountId"

# ─── Helper: Paginated GET ─────────────────────────────────────────────────────
function Invoke-AzPagedGet {
    param (
        [string]$Uri,
        [hashtable]$Headers
    )

    $results = [System.Collections.Generic.List[object]]::new()
    $nextUri = $Uri

    do {
        try {
            $response = Invoke-RestMethod -Method GET -Uri $nextUri -Headers $Headers -ErrorAction Stop
        } catch {
            $statusCode = $_.Exception.Response?.StatusCode.value__
            throw "GET request failed (HTTP $statusCode) for URI: $nextUri`n$_"
        }

        if ($null -ne $response.value) {
            $results.AddRange([object[]]$response.value)
        }

        $nextUri = if ($response.PSObject.Properties['nextLink']) { $response.nextLink } else { $null }

    } while ($nextUri)

    return $results
}

# ─── Helper: POST with exponential backoff on 429 / 503 ───────────────────────
function Invoke-AzPostWithRetry {
    param (
        [string]$Uri,
        [hashtable]$Headers,
        [string]$Body,
        [int]$MaxRetries = 4
    )

    $attempt = 0

    do {
        $attempt++
        try {
            return Invoke-RestMethod -Method POST -Uri $Uri -Headers $Headers -Body $Body -ErrorAction Stop
        } catch {
            $statusCode = $_.Exception.Response?.StatusCode.value__
            if ($statusCode -in @(429, 503) -and $attempt -lt $MaxRetries) {
                $waitSec = [math]::Pow(2, $attempt)
                Write-Warning "  Rate limited (HTTP $statusCode). Retrying in $waitSec seconds... (attempt $attempt of $MaxRetries)"
                Start-Sleep -Seconds $waitSec
            } else {
                throw "POST request failed (HTTP $statusCode) after $attempt attempt(s): $_"
            }
        }
    } while ($attempt -lt $MaxRetries)
}

# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — UTILIZATION
#
# Primary:  benefitUtilizationSummaries (2023-11 API) — covers both RI and SP
# Fallback: reservationSummaries (2023-05 API) — RI only if primary unavailable
#
# Utilization is computed as a capacity-weighted average:
#   Combined Utilization % = sum(usedHours) / sum(purchasedHours) * 100
#
# Weighting by hours rather than averaging percentages avoids over-representing
# small reservations and produces a number that reflects actual capacity waste.
# ═══════════════════════════════════════════════════════════════════════════════
Write-Host "[2/3] Fetching benefit utilization (RI + SP)..." -ForegroundColor Yellow

$utilUri = "$baseUri/$billingAccountScope/providers/Microsoft.CostManagement/benefitUtilizationSummaries" +
           "?api-version=2023-11-01" +
           "&grain=Monthly" +
           "&startDate=$StartDate" +
           "&endDate=$EndDate"

$useFallback = $false
try {
    $utilData = Invoke-AzPagedGet -Uri $utilUri -Headers $headers
    if (-not $utilData -or $utilData.Count -eq 0) {
        Write-Warning "  benefitUtilizationSummaries returned no data. Falling back to reservationSummaries."
        $useFallback = $true
    }
} catch {
    Write-Warning "  benefitUtilizationSummaries unavailable. Falling back to reservationSummaries (RI only)."
    Write-Warning "  Savings Plan utilization will not be included."
    $useFallback = $true
}

if ($useFallback) {
    $fallbackUri = "$baseUri/$billingAccountScope/providers/Microsoft.Consumption/reservationSummaries" +
                   "?grain=Monthly" +
                   "&api-version=2023-05-01" +
                   "&`$filter=properties/UsageDate ge '$StartDate' and properties/UsageDate le '$EndDate'"
    $utilData = Invoke-AzPagedGet -Uri $fallbackUri -Headers $headers
}

# Aggregate across all returned records.
# Multiple monthly records for the same benefit (if date range spans months) are
# intentionally summed — we want total used vs total purchased for the full period.
$totalUsedHours      = 0.0
$totalPurchasedHours = 0.0
$riRecordCount       = 0
$spRecordCount       = 0
$unmappedCount       = 0

foreach ($item in $utilData) {
    $props = $item.properties
    $kind  = $item.kind   # "reservation" | "savingsPlan" — present on benefitUtilizationSummaries

    # Field names differ slightly between the two APIs
    $used      = [double]($props.usedHours       ?? $props.usedQuantity      ?? 0)
    $purchased = [double]($props.reservedHours   ?? $props.purchasedHours    ?? $props.purchasedQuantity ?? 0)

    if ($purchased -gt 0) {
        $totalUsedHours      += $used
        $totalPurchasedHours += $purchased

        switch ($kind) {
            'reservation' { $riRecordCount++ }
            'savingsPlan' { $spRecordCount++ }
            default       {
                # reservationSummaries fallback does not populate 'kind'
                if ($useFallback) { $riRecordCount++ } else { $unmappedCount++ }
            }
        }
    }
}

$combinedUtilization = if ($totalPurchasedHours -gt 0) {
    [math]::Round(($totalUsedHours / $totalPurchasedHours) * 100, 2)
} else {
    Write-Warning "  No purchased hours found in utilization response. Returning 0% utilization."
    0.0
}

# ═══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — COVERAGE
#
# Uses the Cost Management query API with amortized cost + PricingModel grouping.
#
# Coverage % = (RI cost + SP cost) / (RI cost + SP cost + OnDemand cost) * 100
#
# Spot and DevTest are excluded from the denominator because those resources are
# never eligible for RI/SP discounts and would artificially deflate coverage.
#
# Using amortized cost (not actual) ensures RI/SP purchases are spread across the
# period rather than booked as a lump sum on the purchase date.
# ═══════════════════════════════════════════════════════════════════════════════
Write-Host "[3/3] Fetching amortized cost for coverage calculation..." -ForegroundColor Yellow

$coverageBody = @{
    type       = 'AmortizedCost'
    timeframe  = 'Custom'
    timePeriod = @{
        from = "${StartDate}T00:00:00Z"
        to   = "${EndDate}T23:59:59Z"
    }
    dataset    = @{
        granularity = 'None'
        aggregation = @{
            totalCost = @{
                name     = 'Cost'
                function = 'Sum'
            }
        }
        grouping    = @(
            @{ type = 'Dimension'; name = 'PricingModel' }
        )
    }
} | ConvertTo-Json -Depth 10

$coverageUri = "$baseUri/$billingAccountScope/providers/Microsoft.CostManagement/query?api-version=2023-11-01"
$coverageRaw = Invoke-AzPostWithRetry -Uri $coverageUri -Headers $headers -Body $coverageBody

# Cost Management query returns a columns-array + rows-array structure (not named properties)
$columns           = $coverageRaw.properties.columns
$rows              = $coverageRaw.properties.rows
$costByPricingModel = @{}

foreach ($row in $rows) {
    $pricingModel = $null
    $cost         = $null
    for ($i = 0; $i -lt $columns.Count; $i++) {
        switch ($columns[$i].name) {
            'Cost'         { $cost         = [double]$row[$i] }
            'PricingModel' { $pricingModel = [string]$row[$i] }
        }
    }
    if ($pricingModel -and $null -ne $cost) {
        $costByPricingModel[$pricingModel] = $cost
    }
}

$riCost       = [double]($costByPricingModel['Reservation']    ?? 0)
$spCost       = [double]($costByPricingModel['SavingsPlan']    ?? 0)
$onDemandCost = [double]($costByPricingModel['OnDemand']       ?? 0)
$spotCost     = [double]($costByPricingModel['Spot']           ?? 0)
$devTestCost  = [double]($costByPricingModel['DevTestPricing'] ?? 0)

$coveredCost  = $riCost + $spCost
$eligibleCost = $riCost + $spCost + $onDemandCost   # Spot + DevTest intentionally omitted

$combinedCoverage = if ($eligibleCost -gt 0) {
    [math]::Round(($coveredCost / $eligibleCost) * 100, 2)
} else {
    Write-Warning "  No eligible cost found in amortized cost response. Returning 0% coverage."
    0.0
}

# ═══════════════════════════════════════════════════════════════════════════════
# OUTPUT
# ═══════════════════════════════════════════════════════════════════════════════
$currency = if ($coverageRaw.properties.columns | Where-Object { $_.name -eq 'Currency' }) {
    $rows[0][($columns.name.IndexOf('Currency'))]
} else { 'USD' }

Write-Host ""
Write-Host "══════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  RESULTS" -ForegroundColor Cyan
Write-Host "══════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""

$utilColor     = if ($combinedUtilization -ge 80) { 'Green' } elseif ($combinedUtilization -ge 60) { 'Yellow' } else { 'Red' }
$coverageColor = if ($combinedCoverage -ge 60)    { 'Green' } elseif ($combinedCoverage -ge 30)    { 'Yellow' } else { 'Red' }

Write-Host "  Combined RI + SP Utilization : " -NoNewline
Write-Host "$combinedUtilization%" -ForegroundColor $utilColor
Write-Host "  Combined RI + SP Coverage    : " -NoNewline
Write-Host "$combinedCoverage%" -ForegroundColor $coverageColor
Write-Host ""

if ($useFallback) {
    Write-Host "  NOTE: Utilization sourced from reservationSummaries fallback (RI only)." -ForegroundColor DarkYellow
    Write-Host "        SP utilization is not reflected in the utilization metric above." -ForegroundColor DarkYellow
    Write-Host ""
}

Write-Host "  ── Utilization Detail ───────────────────────────────────────"
Write-Host "  Reservation records : $riRecordCount"
Write-Host "  Savings Plan records: $spRecordCount"
if ($unmappedCount -gt 0) {
    Write-Host "  Unmapped records    : $unmappedCount  (check manually — kind field absent)" -ForegroundColor DarkYellow
}
Write-Host "  Total purchased (normalized hours) : $([math]::Round($totalPurchasedHours, 0))"
Write-Host "  Total used (normalized hours)      : $([math]::Round($totalUsedHours, 0))"
Write-Host "  Wasted hours                       : $([math]::Round($totalPurchasedHours - $totalUsedHours, 0))"
Write-Host ""

Write-Host "  ── Coverage Detail ──────────────────────────────────────────"
Write-Host "  Pricing model breakdown ($currency):"
Write-Host "    Reservation  : $([math]::Round($riCost, 2))"
Write-Host "    Savings Plan : $([math]::Round($spCost, 2))"
Write-Host "    On-Demand    : $([math]::Round($onDemandCost, 2))"
Write-Host "    Spot         : $([math]::Round($spotCost, 2))  (excluded from coverage denominator)"
Write-Host "    Dev/Test     : $([math]::Round($devTestCost, 2))  (excluded from coverage denominator)"
Write-Host ""
Write-Host "  Covered eligible spend  : $([math]::Round($coveredCost, 2)) $currency"
Write-Host "  Total eligible spend    : $([math]::Round($eligibleCost, 2)) $currency"
Write-Host "  Uncovered eligible spend: $([math]::Round($onDemandCost, 2)) $currency"
Write-Host "══════════════════════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host ""

# Return structured object for downstream use (pipeline, Export-Csv, etc.)
[PSCustomObject]@{
    BillingAccountId        = $BillingAccountId
    StartDate               = $StartDate
    EndDate                 = $EndDate
    Currency                = $currency
    CombinedUtilizationPct  = $combinedUtilization
    CombinedCoveragePct     = $combinedCoverage
    ReservationRecords      = $riRecordCount
    SavingsPlanRecords      = $spRecordCount
    PurchasedHoursTotal     = [math]::Round($totalPurchasedHours, 0)
    UsedHoursTotal          = [math]::Round($totalUsedHours, 0)
    WastedHours             = [math]::Round($totalPurchasedHours - $totalUsedHours, 0)
    ReservationCost         = [math]::Round($riCost, 2)
    SavingsPlanCost         = [math]::Round($spCost, 2)
    OnDemandCost            = [math]::Round($onDemandCost, 2)
    SpotCost                = [math]::Round($spotCost, 2)
    DevTestCost             = [math]::Round($devTestCost, 2)
    CoveredEligibleSpend    = [math]::Round($coveredCost, 2)
    TotalEligibleSpend      = [math]::Round($eligibleCost, 2)
    UncoveredEligibleSpend  = [math]::Round($onDemandCost, 2)
    UtilizationDataSource   = if ($useFallback) { 'reservationSummaries (fallback, RI only)' } else { 'benefitUtilizationSummaries (RI + SP)' }
}
