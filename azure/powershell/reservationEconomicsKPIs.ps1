#Requires -Modules Az.Accounts

<#
.SYNOPSIS
    Pulls Azure reservation inventory, utilization, coverage, and MCA pricing
    from Azure APIs and calculates RI-vs-savings-plan breakeven analysis.

.DESCRIPTION
    Consolidates data from four Azure API sources:
        1. Capacity API           - Reservation inventory (SKU, quantity, term, scope)
        2. Consumption API        - Utilization summaries (30-day grain)
        3. Consumption API        - Reservation recommendations (coverage data)
        4. Billing Price Sheet    - MCA on-demand and reservation unit prices

    Calculates per-reservation:
        - Utilization %
        - Coverage % (on-demand hours covered vs total eligible hours)
        - RI discount rate (derived from MCA price sheet)
        - SP discount rate (from lookup table — validate against Azure published rates)
        - Monthly RI cost vs equivalent SP cost
        - Delta (positive = savings plan wins)
        - Breakeven utilization threshold
        - Recommendation flag

.PARAMETER BillingAccountId
    MCA billing account ID.
    Found in: Azure Portal > Cost Management + Billing > Properties.
    Format: xxxxxxxxxx:xxxxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx_xxxx-xx-xx

.PARAMETER BillingProfileId
    MCA billing profile ID.
    Found in: Azure Portal > Cost Management + Billing > Billing Profiles > Properties.

.PARAMETER OutputCsv
    Path for the output CSV. Defaults to .\ri-analysis.csv

.PARAMETER LookbackDays
    Utilization lookback window in days. Defaults to 30.
    Accepted values: 7, 30.

.EXAMPLE
    .\reservationEconomicsKPIs.ps1 `
        -BillingAccountId "12345678:xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx_xxxx-xx-xx" `
        -BillingProfileId "ABCD-1234-BG7-TGB" `
        -OutputCsv ".\ri-analysis.csv"

.NOTES
    Runs from Azure Cloud Shell using the existing authenticated session.
    SP discount rates in the lookup table are approximations based on Azure
    published rates. Validate against your specific SKU families before
    presenting to stakeholders.

    REQUIRED PERMISSIONS
    --------------------
    Azure RBAC (assign in Subscriptions / Management Groups):
        Reservation Reader  — Tenant or Management Group scope
                              Covers: Microsoft.Capacity/reservations (inventory)
                              To cover all reservations at once, assign at the
                              tenant root management group.

    MCA Billing Roles (assign in Cost Management + Billing portal):
        Billing Account Reader  — Billing Account scope
                                  Covers: utilization summaries and reservation
                                  recommendations (Microsoft.Consumption endpoints)
        Billing Profile Reader  — Billing Profile scope
                                  Covers: price sheet download (pricesheet/default)

    NOTES ON PERMISSIONS
    --------------------
    - Subscription-level Cost Management Reader is NOT sufficient for the
      billing account-scoped Consumption APIs; roles must be granted at the
      billing account level or the calls will return 403.
    - If reservations are scoped to specific subscriptions and you are using a
      service principal, it also needs Reader on those subscriptions for the
      Capacity API to return results.
    - The price sheet endpoint for large billing profiles returns 202 Accepted
      and polls async; Billing Profile Reader is the minimum required role.
#>

[CmdletBinding()]
param (
    [Parameter(Mandatory)]
    [string]$BillingAccountId,

    [Parameter(Mandatory)]
    [string]$BillingProfileId,

    [Parameter()]
    [string]$OutputCsv = ".\ri-analysis.csv",

    [Parameter()]
    [ValidateSet(7, 30)]
    [int]$LookbackDays = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# ── Region normalization ───────────────────────────────────────────────────────

$regionMap = @{
    "East US"              = "eastus"
    "East US 2"            = "eastus2"
    "West US"              = "westus"
    "West US 2"            = "westus2"
    "West US 3"            = "westus3"
    "Central US"           = "centralus"
    "North Central US"     = "northcentralus"
    "South Central US"     = "southcentralus"
    "West Central US"      = "westcentralus"
    "North Europe"         = "northeurope"
    "West Europe"          = "westeurope"
    "UK South"             = "uksouth"
    "UK West"              = "ukwest"
    "Southeast Asia"       = "southeastasia"
    "East Asia"            = "eastasia"
    "Australia East"       = "australiaeast"
    "Australia Southeast"  = "australiasoutheast"
    "Japan East"           = "japaneast"
    "Japan West"           = "japanwest"
    "Canada Central"       = "canadacentral"
    "Canada East"          = "canadaeast"
    "Brazil South"         = "brazilsouth"
    "Korea Central"        = "koreacentral"
    "Korea South"          = "koreasouth"
    "France Central"       = "francecentral"
    "Germany West Central" = "germanywestcentral"
    "Norway East"          = "norwayeast"
    "Switzerland North"    = "switzerlandnorth"
    "UAE North"            = "uaenorth"
    "South Africa North"   = "southafricanorth"
    "Central India"        = "centralindia"
    "South India"          = "southindia"
    "West India"           = "westindia"
    "Global"               = "global"
}

# ── Savings plan discount rate reference table ─────────────────────────────────
# Source: Azure published savings plan rates by compute family and term.
# These are approximate. Validate against:
# https://azure.microsoft.com/en-us/pricing/offers/savings-plan-compute/
# Structure: ComputeFamily_Term -> SP discount rate

$spRateTable = @{
    # General purpose
    "Dv2_1Year"    = 0.33; "Dv2_3Year"    = 0.45
    "Dv3_1Year"    = 0.33; "Dv3_3Year"    = 0.45
    "Dv4_1Year"    = 0.33; "Dv4_3Year"    = 0.45
    "Dv5_1Year"    = 0.33; "Dv5_3Year"    = 0.45
    "Dsv3_1Year"   = 0.33; "Dsv3_3Year"   = 0.45
    "Dsv4_1Year"   = 0.33; "Dsv4_3Year"   = 0.45
    "Dsv5_1Year"   = 0.33; "Dsv5_3Year"   = 0.45
    "Das_1Year"    = 0.33; "Das_3Year"    = 0.45
    # Memory optimized
    "Ev3_1Year"    = 0.33; "Ev3_3Year"    = 0.45
    "Ev4_1Year"    = 0.33; "Ev4_3Year"    = 0.45
    "Ev5_1Year"    = 0.33; "Ev5_3Year"    = 0.45
    "Esv3_1Year"   = 0.33; "Esv3_3Year"   = 0.45
    "Esv4_1Year"   = 0.33; "Esv4_3Year"   = 0.45
    "Esv5_1Year"   = 0.33; "Esv5_3Year"   = 0.45
    "Eas_1Year"    = 0.33; "Eas_3Year"    = 0.45
    # Compute optimized
    "Fv2_1Year"    = 0.33; "Fv2_3Year"    = 0.45
    "Fsv2_1Year"   = 0.33; "Fsv2_3Year"   = 0.45
    # GPU
    "NC_1Year"     = 0.36; "NC_3Year"     = 0.52
    "NV_1Year"     = 0.36; "NV_3Year"     = 0.52
    "ND_1Year"     = 0.36; "ND_3Year"     = 0.52
    "NCv3_1Year"   = 0.36; "NCv3_3Year"   = 0.52
    "NCas_1Year"   = 0.36; "NCas_3Year"   = 0.52
    # Default fallback rates if family not matched
    "Default_1Year" = 0.33
    "Default_3Year" = 0.45
}

# ── Helper functions ──────────────────────────────────────────────────────────

function Get-ArmRegionName {
    param([string]$DisplayName)
    $trimmed = $DisplayName.Trim()
    if ($regionMap.ContainsKey($trimmed)) { return $regionMap[$trimmed] }
    return $trimmed.ToLower() -replace '\s+', ''
}

function Get-SpDiscountRate {
    param([string]$SkuName, [string]$Term)
    # Normalize term to 1Year / 3Year
    $termKey = if ($Term -match "3") { "3Year" } else { "1Year" }
    # Extract compute family prefix from SKU name (first word before space or underscore)
    $family = ($SkuName -split '[\s_]')[0]
    $lookupKey = "{0}_{1}" -f $family, $termKey
    if ($spRateTable.ContainsKey($lookupKey)) { return $spRateTable[$lookupKey] }
    # Fallback
    return $spRateTable["Default_$termKey"]
}

function Invoke-PagedAzRestMethod {
    param([string]$Uri)
    $results = [System.Collections.Generic.List[PSObject]]::new()
    do {
        $raw      = Invoke-AzRestMethod -Uri $Uri -Method GET
        $parsed   = $raw.Content | ConvertFrom-Json
        $hasProps = $parsed.PSObject.Properties.Name -contains 'properties'
        $items    = if ($parsed.PSObject.Properties.Name -contains 'value') { $parsed.value }
                    elseif ($hasProps -and ($parsed.properties.PSObject.Properties.Name -contains 'pricesheets')) { $parsed.properties.pricesheets }
                    else { $null }
        if ($items) { foreach ($i in $items) { $results.Add($i) } }
        $Uri = if ($parsed.PSObject.Properties.Name -contains 'nextLink') { $parsed.nextLink }
               elseif ($hasProps -and ($parsed.properties.PSObject.Properties.Name -contains 'nextLink')) { $parsed.properties.nextLink }
               else { $null }
    } while ($Uri)
    return $results
}

# ── Authentication ────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "Checking Azure session..."
$context = Get-AzContext
if (-not $context) {
    Write-Host "No active session. Launching Connect-AzAccount..."
    Connect-AzAccount
}
Write-Host "  Authenticated as: $($context.Account)"

# ── 1. Fetch reservation inventory ───────────────────────────────────────────

Write-Host ""
Write-Host "Fetching reservation inventory..."

$reservationUri = "https://management.azure.com/providers/Microsoft.Capacity/reservations?api-version=2022-11-01&`$filter=state eq 'Active'"
$reservations   = @(Invoke-PagedAzRestMethod -Uri $reservationUri)

Write-Host "  $($reservations.Count) active reservations found"

# ── 2. Fetch utilization summaries ───────────────────────────────────────────

Write-Host ""
Write-Host "Fetching utilization summaries (monthly grain)..."

# Pull last 2 months to ensure we have a full period; take the most recent per reservation
$startDate      = (Get-Date).AddDays(-60).ToString("yyyy-MM-dd")
$endDate        = (Get-Date).ToString("yyyy-MM-dd")
$utilizationUri = "https://management.azure.com/providers/Microsoft.Billing/billingAccounts/{0}/providers/Microsoft.Consumption/reservationSummaries?grain=monthly&`$filter=properties/usageDate ge '{1}' AND properties/usageDate le '{2}'&api-version=2023-05-01" -f $BillingAccountId, $startDate, $endDate

$utilizationRaw = @(Invoke-PagedAzRestMethod -Uri $utilizationUri)

# Key by reservationId, keep most recent record per reservation
$utilizationMap = @{}
foreach ($rec in $utilizationRaw) {
    $id = $rec.properties.reservationId
    if (-not $utilizationMap.ContainsKey($id) -or
        $rec.properties.usageDate -gt $utilizationMap[$id].properties.usageDate) {
        $utilizationMap[$id] = $rec
    }
}

Write-Host "  $($utilizationMap.Count) reservations with utilization data"

# ── 3. Fetch reservation recommendations (coverage) ──────────────────────────

Write-Host ""
Write-Host "Fetching reservation recommendations for coverage data..."

$lookback          = if ($LookbackDays -eq 7) { "Last7Days" } else { "Last30Days" }
$recommendationUri = "https://management.azure.com/providers/Microsoft.Billing/billingAccounts/{0}/providers/Microsoft.Consumption/reservationRecommendations?api-version=2023-05-01&`$filter=properties/lookBackPeriod eq '{1}'&`$expand=properties/skuProperties" -f $BillingAccountId, $lookback

try {
    $recommendations = @(Invoke-PagedAzRestMethod -Uri $recommendationUri)
    Write-Host "  $($recommendations.Count) recommendation records fetched"
}
catch {
    Write-Host "  Warning: Could not fetch recommendations. Coverage will be marked as unavailable."
    Write-Host "  Error: $($_.Exception.Message)"
    $recommendations = @()
}

# Build coverage lookup keyed by SKU + region
$coverageMap = @{}
foreach ($rec in $recommendations) {
    $p   = $rec.properties
    $key = "{0}|{1}" -f $p.skuName, $p.resourceType
    if ($p.PSObject.Properties.Name -contains "totalHours" -and $p.totalHours -gt 0 -and
        $p.PSObject.Properties.Name -contains "onDemandHours") {
        $coverageMap[$key] = [math]::Round(
            ($p.totalHours - $p.onDemandHours) / $p.totalHours * 100, 2
        )
    }
}

# ── 4. Fetch MCA price sheet ──────────────────────────────────────────────────

Write-Host ""
Write-Host "Fetching MCA price sheet..."
Write-Host "  This may take several minutes for large billing profiles."

$apiVersion    = "2023-09-01"
$priceSheetUri = "https://management.azure.com/providers/Microsoft.Billing/billingAccounts/{0}/billingProfiles/{1}/pricesheet/default?api-version={2}" -f $BillingAccountId, $BillingProfileId, $apiVersion

$priceSheetRaw = [System.Collections.Generic.List[PSObject]]::new()
$psUri         = $priceSheetUri
$psPage        = 0

do {
    $psPage++
    Write-Host "  Page $psPage..." -NoNewline

    try {
        $psRaw = Invoke-AzRestMethod -Uri $psUri -Method GET
    }
    catch {
        throw "Price Sheet API error: $($_.Exception.Message)"
    }

    if ($psRaw.StatusCode -eq 202) {
        $locationUri = $psRaw.Headers["Location"]
        if (-not $locationUri) { throw "Received 202 but no Location header returned." }
        Write-Host ""
        Write-Host "  202 Accepted — polling async download..."
        $pollAttempts = 0
        do {
            Start-Sleep -Seconds 5
            $pollAttempts++
            Write-Host "  Polling attempt $pollAttempts..."
            $psRaw = Invoke-AzRestMethod -Uri $locationUri -Method GET
        } while ($psRaw.StatusCode -eq 202 -and $pollAttempts -lt 24)
        if ($psRaw.StatusCode -ne 200) {
            throw "Async price sheet download did not complete after $pollAttempts attempts."
        }
    }

    $psResponse = $psRaw.Content | ConvertFrom-Json

    $psHasProps = $psResponse.PSObject.Properties.Name -contains 'properties'
    $psItems = if ($psHasProps -and ($psResponse.properties.PSObject.Properties.Name -contains 'pricesheets')) {
        $psResponse.properties.pricesheets
    } elseif ($psResponse.PSObject.Properties.Name -contains 'value') {
        $psResponse.value
    } else {
        Write-Host ""
        Write-Host "  Unexpected response structure. Top-level keys: $($psResponse.PSObject.Properties.Name -join ', ')"
        Write-Host "  Raw (first 500 chars): $($psRaw.Content.Substring(0, [Math]::Min(500, $psRaw.Content.Length)))"
        throw "Cannot locate price sheet records in API response."
    }

    # Capture both Consumption (OD) and Reservation price types
    $relevant = $psItems | Where-Object { $_.priceType -eq "Consumption" -or $_.priceType -eq "Reservation" }
    foreach ($item in $relevant) { $priceSheetRaw.Add($item) }

    $psNextLink = if ($psHasProps -and ($psResponse.properties.PSObject.Properties.Name -contains 'nextLink')) {
        $psResponse.properties.nextLink
    } elseif ($psResponse.PSObject.Properties.Name -contains 'nextLink') {
        $psResponse.nextLink
    } else { $null }

    Write-Host " $($relevant.Count) records (running total: $($priceSheetRaw.Count))"
    $psUri = $psNextLink

} while ($psUri)

# Build price lookups keyed by skuName + armRegionName
$odPriceMap = @{}
$riPriceMap = @{}
foreach ($item in $priceSheetRaw) {
    $key = "{0}|{1}" -f $item.skuName, $item.armRegionName
    if ($item.priceType -eq "Consumption") { $odPriceMap[$key] = $item }
    if ($item.priceType -eq "Reservation") { $riPriceMap[$key] = $item }
}

Write-Host ""
Write-Host "Price sheet loaded. OD records: $($odPriceMap.Count) | RI records: $($riPriceMap.Count)"

# ── 5. Join and calculate metrics ────────────────────────────────────────────

Write-Host ""
Write-Host "Joining datasets and calculating metrics..."

$outputRows     = [System.Collections.Generic.List[PSObject]]::new()
$matchedCount   = 0
$unmatchedCount = 0

foreach ($res in $reservations) {
    $p          = $res.properties
    $skuName    = $p.displayName
    $armRegion  = Get-ArmRegionName -DisplayName (if ($p.PSObject.Properties.Name -contains 'location') { $p.location } else { 'global' })
    $quantity   = $p.quantity
    $term       = $p.term          # P1Y or P3Y
    $termLabel  = if ($term -match "3") { "3 Year" } else { "1 Year" }
    $resId      = $res.id -replace ".*/reservations/", "" -replace "/.*", ""

    # ── Utilization ──────────────────────────────────────────────────────────
    $utilRec      = $utilizationMap[$resId]
    $utilPct      = if ($utilRec) { [math]::Round($utilRec.properties.avgUtilizationPercentage, 2) } else { $null }
    $usedHours    = if ($utilRec) { $utilRec.properties.usedHours }    else { $null }
    $reservedHours = if ($utilRec) { $utilRec.properties.reservedHours } else { $null }

    # ── Coverage ──────────────────────────────────────────────────────────────
    $coverageKey  = "{0}|{1}" -f $skuName, (if ($p.PSObject.Properties.Name -contains 'reservedResourceType') { $p.reservedResourceType } else { 'VirtualMachines' })
    $coveragePct  = if ($coverageMap.ContainsKey($coverageKey)) { $coverageMap[$coverageKey] } else { "N/A" }

    # ── Pricing — three-pass match ────────────────────────────────────────────
    $priceKey     = "{0}|{1}" -f $skuName, $armRegion
    $odRecord     = $odPriceMap[$priceKey]
    $riRecord     = $riPriceMap[$priceKey]

    # Pass 2: contains match on skuName if exact fails
    if (-not $odRecord) {
        $odRecord = $odPriceMap.GetEnumerator() |
            Where-Object { $_.Key -like "*$skuName*|$armRegion" } |
            Select-Object -First 1 | ForEach-Object { $_.Value }
    }
    if (-not $riRecord) {
        $riRecord = $riPriceMap.GetEnumerator() |
            Where-Object { $_.Key -like "*$skuName*|$armRegion" } |
            Select-Object -First 1 | ForEach-Object { $_.Value }
    }

    $odUnitPrice  = if ($odRecord) { [double]$odRecord.unitPrice }  else { $null }
    $riUnitPrice  = if ($riRecord) { [double]$riRecord.unitPrice }  else { $null }
    $currency     = if ($odRecord) { $odRecord.currency }           else { "N/A" }
    $matchStatus  = if ($odRecord) { "Matched" } else { "No Match - Review" }
    if ($odRecord) { $matchedCount++ } else { $unmatchedCount++ }

    # ── Rates and costs ───────────────────────────────────────────────────────
    # OD monthly cost = unit price * quantity * 730 hours/month
    $hoursPerMonth  = 730
    $odMonthlyCost  = if ($odUnitPrice) { [math]::Round($odUnitPrice * $quantity * $hoursPerMonth, 2) } else { $null }

    # RI discount rate derived from price sheet
    $riDiscountRate = if ($odUnitPrice -and $riUnitPrice -and $odUnitPrice -gt 0) {
        [math]::Round(1 - ($riUnitPrice / $odUnitPrice), 4)
    } else { $null }

    # RI monthly cost = OD cost * (1 - discount rate)
    $riMonthlyCost  = if ($odMonthlyCost -and $riDiscountRate -ne $null) {
        [math]::Round($odMonthlyCost * (1 - $riDiscountRate), 2)
    } else { $null }

    # SP discount rate from lookup table
    $spDiscountRate = Get-SpDiscountRate -SkuName $skuName -Term $term

    # ── Delta calculation ─────────────────────────────────────────────────────
    # Delta = RI cost - SP cost for actual consumption
    # Positive delta = savings plan is cheaper
    $utilDecimal    = if ($utilPct -ne $null) { $utilPct / 100 } else { $null }

    $spMonthlyCost  = if ($odMonthlyCost -and $utilDecimal -ne $null) {
        [math]::Round($odMonthlyCost * $utilDecimal * (1 - $spDiscountRate), 2)
    } else { $null }

    $delta          = if ($riMonthlyCost -and $spMonthlyCost -ne $null) {
        [math]::Round($riMonthlyCost - $spMonthlyCost, 2)
    } else { $null }

    # ── Breakeven utilization ─────────────────────────────────────────────────
    # The utilization rate at which RI cost = SP cost
    # Derived by setting Delta = 0 and solving for U:
    # U_breakeven = (1 - RI_discount) / (1 - SP_discount)
    $breakevenUtil  = if ($riDiscountRate -ne $null) {
        [math]::Round(((1 - $riDiscountRate) / (1 - $spDiscountRate)) * 100, 2)
    } else { $null }

    # ── Recommendation flag ───────────────────────────────────────────────────
    $recommendation = if ($utilPct -eq $null -or $breakevenUtil -eq $null) {
        "Insufficient data"
    } elseif ($utilPct -lt $breakevenUtil -and $delta -gt 0) {
        "Review — SP may be cheaper"
    } elseif ($utilPct -ge $breakevenUtil) {
        "Hold RI — utilization above breakeven"
    } else {
        "Hold RI"
    }

    # ── Build output row ──────────────────────────────────────────────────────
    $row = [ordered]@{
        # Inventory
        ReservationId       = $resId
        ReservationName     = $p.displayName
        Status              = $p.provisioningState
        SKU                 = $skuName
        Region              = $p.location
        Scope               = $p.appliedScopeType
        Term                = $termLabel
        Quantity            = $quantity
        ExpirationDate      = $p.expiryDate
        # Utilization
        UtilizationPct      = $utilPct
        UsedHours           = $usedHours
        ReservedHours       = $reservedHours
        # Coverage
        CoveragePct         = $coveragePct
        # Pricing
        Currency            = $currency
        ODUnitPrice         = $odUnitPrice
        RIUnitPrice         = $riUnitPrice
        RIDiscountRate      = $riDiscountRate
        SPDiscountRate      = $spDiscountRate
        # Cost comparison
        ODMonthlyCost       = $odMonthlyCost
        RIMonthlyCost       = $riMonthlyCost
        SPMonthlyCost       = $spMonthlyCost
        Delta               = $delta
        # Breakeven
        BreakevenUtilPct    = $breakevenUtil
        # Summary
        Recommendation      = $recommendation
        PriceMatchStatus    = $matchStatus
    }

    $outputRows.Add([PSCustomObject]$row)
}

# ── 6. Export ─────────────────────────────────────────────────────────────────

$outputRows | Export-Csv -Path $OutputCsv -NoTypeInformation -Encoding UTF8

Write-Host ""
Write-Host "Output written to: $OutputCsv"
Write-Host "  Total reservations:  $($reservations.Count)"
Write-Host "  Price matched:       $matchedCount"
Write-Host "  Price unmatched:     $unmatchedCount"

# Summary by recommendation
$summaryGroups = $outputRows | Group-Object Recommendation
Write-Host ""
Write-Host "Recommendation summary:"
foreach ($grp in $summaryGroups | Sort-Object Name) {
    Write-Host ("  {0,-40} {1}" -f $grp.Name, $grp.Count)
}

# Flag unmatched for review
if ($unmatchedCount -gt 0) {
    Write-Host ""
    Write-Host "No price match found for the following — check SKU name formatting:"
    $outputRows |
        Where-Object { $_.PriceMatchStatus -ne "Matched" } |
        Select-Object ReservationName, SKU, Region |
        Sort-Object SKU |
        Format-Table -AutoSize
}

Write-Host ""
Write-Host "Done."
