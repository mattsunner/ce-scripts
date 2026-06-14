<#
.SYNOPSIS
    Pulls daily cost data from multiple Azure subscriptions and exports one CSV per subscription.
    Designed to run from Azure Cloud Shell.

.NOTES
    Requirements:
    - Az PowerShell module (pre-installed in Cloud Shell)
    - Cost Management Reader role on each subscription
    - Cost Management data lags 8-24 hours; same-day data will be partial
#>

# ============================================================
# CONFIGURATION -- Edit this section before running
# ============================================================

$subscriptions = @{
    "sub-id-1-replace-me" = "Client-A-Production"
    "sub-id-2-replace-me" = "Client-A-NonProd"
    "sub-id-3-replace-me" = "Client-B-Production"
}

# Date range -- adjust as needed. ISO 8601 format required.
$startDate = "2025-04-01"
$endDate   = "2025-04-26"   # Keep at least 1 day behind today to avoid partial data

# Dimensions to group by in the output
# Common options: ServiceName, ResourceGroup, ResourceId, ResourceLocation,
#                 MeterCategory, MeterSubCategory, ChargeType, PublisherType
# Note: More grouping dimensions = more rows, potentially hitting pagination sooner
$groupingDimensions = @("ServiceName", "ResourceGroup")

# Output directory (Cloud Shell home directory)
$outputDir = "$HOME/cost-exports"

# ============================================================
# END CONFIGURATION
# ============================================================

$apiVersion = "2023-11-01"

function Invoke-CostManagementQuery {
    param(
        [string]$SubscriptionId,
        [string]$StartDate,
        [string]$EndDate,
        [string[]]$GroupingDimensions
    )

    $scope   = "/subscriptions/$SubscriptionId"
    $uri     = "https://management.azure.com$scope/providers/Microsoft.CostManagement/query?api-version=$apiVersion"

    # Build grouping array
    $groupingArray = $GroupingDimensions | ForEach-Object {
        @{ type = "Dimension"; name = $_ }
    }

    $body = @{
        type      = "ActualCost"
        timeframe = "Custom"
        timePeriod = @{
            from = "${StartDate}T00:00:00+00:00"
            to   = "${EndDate}T23:59:59+00:00"
        }
        dataset = @{
            granularity = "Daily"
            aggregation = @{
                totalCost = @{
                    name     = "Cost"
                    function = "Sum"
                }
            }
            grouping = $groupingArray
        }
    } | ConvertTo-Json -Depth 10

    $allRows    = [System.Collections.Generic.List[object]]::new()
    $columnNames = $null
    $nextLink    = $null

    # First request
    $response = Invoke-AzRestMethod -Method POST -Uri $uri -Payload $body

    if ($response.StatusCode -notin 200, 201) {
        Write-Warning "  API returned HTTP $($response.StatusCode) for subscription $SubscriptionId"
        Write-Warning "  Response: $($response.Content)"
        return $null
    }

    $parsed      = $response.Content | ConvertFrom-Json
    $columnNames = $parsed.properties.columns | Select-Object -ExpandProperty name
    $parsed.properties.rows | ForEach-Object { $allRows.Add($_) }
    $nextLink    = $parsed.properties.nextLink

    # Paginate if needed (API caps at 1,000 rows per call)
    $page = 1
    while ($nextLink) {
        $page++
        Write-Host "    Fetching page $page..."
        $nextResponse = Invoke-AzRestMethod -Method POST -Uri $nextLink -Payload $body

        if ($nextResponse.StatusCode -notin 200, 201) {
            Write-Warning "  Pagination request failed at page $page (HTTP $($nextResponse.StatusCode))"
            break
        }

        $nextParsed = $nextResponse.Content | ConvertFrom-Json
        $nextParsed.properties.rows | ForEach-Object { $allRows.Add($_) }
        $nextLink = $nextParsed.properties.nextLink
    }

    if ($allRows.Count -eq 0) {
        Write-Warning "  No rows returned. Check date range and role assignments."
        return $null
    }

    # Reshape columnar response into PSCustomObjects for CSV export
    $records = [System.Collections.Generic.List[object]]::new()

    foreach ($row in $allRows) {
        $record = [ordered]@{}
        for ($i = 0; $i -lt $columnNames.Count; $i++) {
            $record[$columnNames[$i]] = $row[$i]
        }
        $records.Add([PSCustomObject]$record)
    }

    return $records
}

# ============================================================
# MAIN EXECUTION
# ============================================================

# Ensure output directory exists
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
Write-Host "Output directory: $outputDir"
Write-Host "Date range: $startDate to $endDate"
Write-Host "Grouping by: $($groupingDimensions -join ', ')"
Write-Host ("=" * 60)

$summary = [System.Collections.Generic.List[object]]::new()

foreach ($subId in $subscriptions.Keys) {
    $subName    = $subscriptions[$subId]
    $safeName   = $subName -replace '[^a-zA-Z0-9_-]', '_'
    $outputFile = Join-Path $outputDir "${safeName}_${startDate}_${endDate}.csv"

    Write-Host ""
    Write-Host "Processing: $subName ($subId)"

    # Switch subscription context
    try {
        Set-AzContext -SubscriptionId $subId -ErrorAction Stop | Out-Null
    } catch {
        Write-Warning "  Failed to set context for $subId -- check access. Skipping."
        $summary.Add([PSCustomObject]@{
            Subscription = $subName
            SubscriptionId = $subId
            Status = "FAILED - Context switch error"
            RowCount = 0
            File = "N/A"
        })
        continue
    }

    # Query cost data
    $records = Invoke-CostManagementQuery `
        -SubscriptionId    $subId `
        -StartDate         $startDate `
        -EndDate           $endDate `
        -GroupingDimensions $groupingDimensions

    if ($null -eq $records) {
        $summary.Add([PSCustomObject]@{
            Subscription   = $subName
            SubscriptionId = $subId
            Status         = "FAILED - No data returned"
            RowCount       = 0
            File           = "N/A"
        })
        continue
    }

    # Add subscription identifiers as columns for when you merge in Excel
    $records | ForEach-Object {
        $_ | Add-Member -NotePropertyName "SubscriptionId"   -NotePropertyValue $subId   -Force
        $_ | Add-Member -NotePropertyName "SubscriptionName" -NotePropertyValue $subName -Force
    }

    # Export to CSV
    $records | Export-Csv -Path $outputFile -NoTypeInformation -Encoding UTF8
    Write-Host "  Exported $($records.Count) rows to: $outputFile"

    $summary.Add([PSCustomObject]@{
        Subscription   = $subName
        SubscriptionId = $subId
        Status         = "OK"
        RowCount       = $records.Count
        File           = $outputFile
    })
}

# Print run summary
Write-Host ""
Write-Host ("=" * 60)
Write-Host "EXPORT SUMMARY"
Write-Host ("=" * 60)
$summary | Format-Table -AutoSize
Write-Host ""
Write-Host "Download files from Cloud Shell using the upload/download icon in the toolbar."
Write-Host "Files are in: $outputDir"
