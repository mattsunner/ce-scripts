param(
    [Parameter(Mandatory)]
    [string]$SubscriptionId,

    [int]$Days = 30
)

$token = (Get-AzAccessToken -ResourceUrl "https://management.azure.com").Token
if ($token -is [System.Security.SecureString]) {
    $token = [System.Net.NetworkCredential]::new('', $token).Password
}

$endDate   = (Get-Date).ToString("yyyy-MM-dd")
$startDate = (Get-Date).AddDays(-$Days).ToString("yyyy-MM-dd")

$body = @{
    type      = "AmortizedCost"
    timeframe = "Custom"
    timePeriod = @{ from = $startDate; to = $endDate }
    dataset = @{
        granularity = "None"
        aggregation = @{
            totalCost = @{ name = "Cost"; function = "Sum" }
        }
        grouping = @(
            @{ type = "Dimension"; name = "ChargeType" },
            @{ type = "Dimension"; name = "PricingModel" }
        )
    }
} | ConvertTo-Json -Depth 10

$uri     = "https://management.azure.com/subscriptions/$SubscriptionId/providers/Microsoft.CostManagement/query?api-version=2024-01-01"
$headers = @{ Authorization = "Bearer $token"; "Content-Type" = "application/json" }

$response = Invoke-RestMethod -Uri $uri -Method Post -Headers $headers -Body $body

$columns = $response.properties.columns.name
Write-Host "Columns returned: $($columns -join ', ')" -ForegroundColor Cyan

$response.properties.rows | ForEach-Object {
    $row = $_
    $obj = [ordered]@{}
    for ($i = 0; $i -lt $columns.Count; $i++) {
        $obj[$columns[$i]] = $row[$i]
    }
    [PSCustomObject]$obj
} | Format-Table -AutoSize
