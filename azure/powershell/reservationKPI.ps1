#Requires -Modules Az.Accounts

<#
.SYNOPSIS
    Retrieves MCA on-demand (Consumption) unit prices for Azure reservations
    from the MCA Price Sheet API and outputs an enriched CSV for Excel modeling.

.DESCRIPTION
    Reads ProductName and Region from an input CSV, authenticates to Azure,
    pages through the MCA billing profile price sheet, filters to Consumption
    (on-demand) records, matches against the input rows, and writes results
    to an output CSV. The UnitPrice field in the output is your negotiated MCA
    rate — not the public retail rate.

.PARAMETER InputCsv
    Path to the input CSV. Must contain at minimum: ProductName, Region.
    Any additional columns (Reservation, Quantity, Utilization, etc.) are
    preserved in the output.

.PARAMETER OutputCsv
    Path for the enriched output CSV.

.PARAMETER BillingAccountId
    Your MCA billing account ID.
    Found in: Azure Portal > Cost Management + Billing > Properties.
    Format: xxxxxxxxxx:xxxxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx_xxxx-xx-xx

.PARAMETER BillingProfileId
    Your MCA billing profile ID.
    Found in: Azure Portal > Cost Management + Billing > Billing Profiles > Properties.

.EXAMPLE
    .\Get-MCAPriceSheet.ps1 `
        -InputCsv ".\reservations.csv" `
        -OutputCsv ".\reservations_with_pricing.csv" `
        -BillingAccountId "12345678:xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx_xxxx-xx-xx" `
        -BillingProfileId "ABCD-1234-BG7-TGB"

.NOTES
    Prerequisites:
        Install-Module -Name Az -Scope CurrentUser -AllowClobber

    Runs cleanly from Azure Cloud Shell using the existing authenticated session.
    Uses Invoke-AzRestMethod throughout to avoid token management issues.

    Output columns added to your existing data:
        UnitPrice          - Your MCA negotiated on-demand rate (use this in the model)
        MarketPrice        - Public retail rate (for reference only)
        MatchedProductName - Product name as it appears in the price sheet
        MatchedSkuName     - SKU name as it appears in the price sheet
        UnitOfMeasure      - Billing unit (e.g., "1 Hour")
        Currency           - Billing currency
        MatchStatus        - "Matched" or "No Match - Review"
#>

[CmdletBinding()]
param (
    [Parameter(Mandatory)]
    [ValidateScript({ Test-Path $_ -PathType Leaf })]
    [string]$InputCsv,

    [Parameter(Mandatory)]
    [string]$OutputCsv,

    [Parameter(Mandatory)]
    [string]$BillingAccountId,

    [Parameter(Mandatory)]
    [string]$BillingProfileId
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# ── Region normalization table ────────────────────────────────────────────────
# The reservations export uses display names; the Price Sheet API keys off
# ARM region names. Extend this map if you have regions not listed below.

$regionMap = @{
    "East US"                    = "eastus"
    "East US 2"                  = "eastus2"
    "West US"                    = "westus"
    "West US 2"                  = "westus2"
    "West US 3"                  = "westus3"
    "Central US"                 = "centralus"
    "North Central US"           = "northcentralus"
    "South Central US"           = "southcentralus"
    "West Central US"            = "westcentralus"
    "North Europe"               = "northeurope"
    "West Europe"                = "westeurope"
    "UK South"                   = "uksouth"
    "UK West"                    = "ukwest"
    "Southeast Asia"             = "southeastasia"
    "East Asia"                  = "eastasia"
    "Australia East"             = "australiaeast"
    "Australia Southeast"        = "australiasoutheast"
    "Japan East"                 = "japaneast"
    "Japan West"                 = "japanwest"
    "Canada Central"             = "canadacentral"
    "Canada East"                = "canadaeast"
    "Brazil South"               = "brazilsouth"
    "Korea Central"              = "koreacentral"
    "Korea South"                = "koreasouth"
    "France Central"             = "francecentral"
    "France South"               = "francesouth"
    "Germany West Central"       = "germanywestcentral"
    "Norway East"                = "norwayeast"
    "Switzerland North"          = "switzerlandnorth"
    "UAE North"                  = "uaenorth"
    "South Africa North"         = "southafricanorth"
    "Central India"              = "centralindia"
    "South India"                = "southindia"
    "West India"                 = "westindia"
    "Global"                     = "global"
}

function Get-ArmRegionName {
    param([string]$DisplayName)
    $trimmed = $DisplayName.Trim()
    if ($regionMap.ContainsKey($trimmed)) {
        return $regionMap[$trimmed]
    }
    # If it already looks like an ARM name (no spaces, lowercase), pass through.
    return $trimmed.ToLower() -replace '\s+', ''
}

# ── Authentication ────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "Checking Azure session..."
$context = Get-AzContext
if (-not $context) {
    Write-Host "No active session found. Launching Connect-AzAccount..."
    Connect-AzAccount
}
Write-Host "  Authenticated as: $($context.Account) | Subscription: $($context.Subscription.Name)"

# ── Load and validate input CSV ───────────────────────────────────────────────

Write-Host ""
Write-Host "Loading input CSV: $InputCsv"
$inputRows = Import-Csv -Path $InputCsv

$requiredColumns = @("ProductName", "Region")
foreach ($col in $requiredColumns) {
    if ($col -notin $inputRows[0].PSObject.Properties.Name) {
        throw "Input CSV is missing required column: '$col'."
    }
}

$originalColumns    = $inputRows[0].PSObject.Properties.Name
$uniqueCombinations = $inputRows | Select-Object ProductName, Region -Unique

Write-Host "  $($inputRows.Count) rows loaded"
Write-Host "  $($uniqueCombinations.Count) unique ProductName / Region combinations"

# ── Fetch price sheet with pagination ─────────────────────────────────────────

$apiVersion    = "2023-09-01"
$priceSheetUri = "https://management.azure.com/providers/Microsoft.Billing/billingAccounts/{0}/billingProfiles/{1}/pricesheet/default?api-version={2}" -f $BillingAccountId, $BillingProfileId, $apiVersion

Write-Host ""
Write-Host "Fetching MCA price sheet (Consumption records only)..."
Write-Host "  This may take several minutes for large billing profiles."

$priceRecords = [System.Collections.Generic.List[PSObject]]::new()
$uri  = $priceSheetUri
$page = 0

do {
    $page++
    Write-Host "  Page $page..." -NoNewline

    try {
        $rawResponse = Invoke-AzRestMethod -Uri $uri -Method GET
    }
    catch {
        throw "Price Sheet API error: $($_.Exception.Message)"
    }

    # Handle async 202 pattern - large billing profiles return a download URL
    if ($rawResponse.StatusCode -eq 202) {
        $locationUri = $rawResponse.Headers["Location"]
        if (-not $locationUri) {
            throw "Received 202 but no Location header returned. Cannot continue."
        }
        Write-Host ""
        Write-Host "  API returned 202 Accepted. Polling async download location..."
        $pollAttempts = 0
        do {
            Start-Sleep -Seconds 5
            $pollAttempts++
            Write-Host "  Polling attempt $pollAttempts..."
            $rawResponse = Invoke-AzRestMethod -Uri $locationUri -Method GET
        } while ($rawResponse.StatusCode -eq 202 -and $pollAttempts -lt 24)

        if ($rawResponse.StatusCode -ne 200) {
            throw "Async price sheet download did not complete after $pollAttempts attempts."
        }
    }

    $response = $rawResponse.Content | ConvertFrom-Json

    # Diagnostic dump on first page so you can see the actual structure
    if ($page -eq 1) {
        Write-Host ""
        Write-Host "  First page response top-level keys: $($response.PSObject.Properties.Name -join ', ')"
        if ($response.properties) {
            Write-Host "  properties keys: $($response.properties.PSObject.Properties.Name -join ', ')"
        }
    }

    # Resolve pricesheets array — handle both known response shapes
    if ($response.properties -and $response.properties.pricesheets) {
        $pageItems = $response.properties.pricesheets
        $nextLink  = $response.properties.nextLink
    }
    elseif ($response.value) {
        $pageItems = $response.value
        $nextLink  = $response.nextLink
    }
    else {
        Write-Host ""
        Write-Host "  Unexpected response structure. Raw content (first 500 chars):"
        Write-Host "  $($rawResponse.Content.Substring(0, [Math]::Min(500, $rawResponse.Content.Length)))"
        throw "Cannot locate price sheet records in API response. See structure dump above."
    }

    if (-not $pageItems) {
        Write-Host " (empty page, stopping)"
        break
    }

    $consumptionItems = $pageItems | Where-Object { $_.priceType -eq "Consumption" }

    foreach ($item in $consumptionItems) {
        $priceRecords.Add($item)
    }

    Write-Host " $($consumptionItems.Count) Consumption records (running total: $($priceRecords.Count))"

    $uri = $nextLink

} while ($uri)

Write-Host ""
Write-Host "Price sheet fetch complete. $($priceRecords.Count) on-demand records loaded."

# ── Match input rows to price sheet ───────────────────────────────────────────

Write-Host ""
Write-Host "Matching input rows against price sheet..."

$outputRows     = [System.Collections.Generic.List[PSObject]]::new()
$matchedCount   = 0
$unmatchedCount = 0

foreach ($row in $inputRows) {

    $armRegion   = Get-ArmRegionName -DisplayName $row.Region
    $productName = $row.ProductName.Trim()

    # Pass 1: exact match on productName + armRegionName
    $match = $priceRecords | Where-Object {
        $_.armRegionName -eq $armRegion -and
        $_.productName   -eq $productName
    } | Select-Object -First 1

    # Pass 2: case-insensitive contains on productName
    if (-not $match) {
        $match = $priceRecords | Where-Object {
            $_.armRegionName -eq $armRegion -and
            $_.productName -like "*$productName*"
        } | Select-Object -First 1
    }

    # Pass 3: contains match on skuName (for SKU-level naming in the export)
    if (-not $match) {
        $match = $priceRecords | Where-Object {
            $_.armRegionName -eq $armRegion -and
            $_.skuName -like "*$productName*"
        } | Select-Object -First 1
    }

    # Build output row: preserve all original columns, append pricing fields
    $outputProps = [ordered]@{}

    foreach ($col in $originalColumns) {
        $outputProps[$col] = $row.$col
    }

    if ($match) {
        $matchedCount++
        $outputProps["UnitPrice"]          = $match.unitPrice
        $outputProps["MarketPrice"]        = $match.marketPrice
        $outputProps["MatchedProductName"] = $match.productName
        $outputProps["MatchedSkuName"]     = $match.skuName
        $outputProps["UnitOfMeasure"]      = $match.unitOfMeasure
        $outputProps["Currency"]           = $match.currency
        $outputProps["MatchStatus"]        = "Matched"
    }
    else {
        $unmatchedCount++
        $outputProps["UnitPrice"]          = $null
        $outputProps["MarketPrice"]        = $null
        $outputProps["MatchedProductName"] = "NO MATCH"
        $outputProps["MatchedSkuName"]     = "NO MATCH"
        $outputProps["UnitOfMeasure"]      = $null
        $outputProps["Currency"]           = $null
        $outputProps["MatchStatus"]        = "No Match - Review"
    }

    $outputRows.Add([PSCustomObject]$outputProps)
}

# ── Export results ────────────────────────────────────────────────────────────

$outputRows | Export-Csv -Path $OutputCsv -NoTypeInformation -Encoding UTF8

Write-Host ""
Write-Host "Output written to: $OutputCsv"
Write-Host "  Matched:   $matchedCount"
Write-Host "  Unmatched: $unmatchedCount"

if ($unmatchedCount -gt 0) {
    Write-Host ""
    Write-Host "The following rows had no price sheet match."
    Write-Host "Check ProductName formatting against the price sheet skuName/productName values."
    Write-Host ""
    $outputRows |
        Where-Object { $_.MatchStatus -ne "Matched" } |
        Select-Object ProductName, Region |
        Sort-Object ProductName |
        Format-Table -AutoSize
}

Write-Host ""
Write-Host "Done."

