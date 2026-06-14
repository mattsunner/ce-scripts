param(
    [Parameter(Mandatory)]
    [string]$ReservationOrderId
)

$token = (Get-AzAccessToken -ResourceUrl "https://management.azure.com").Token
if ($token -is [System.Security.SecureString]) {
    $token = [System.Net.NetworkCredential]::new('', $token).Password
}

$uri = "https://management.azure.com/providers/Microsoft.Capacity/reservationOrders/$ReservationOrderId/providers/Microsoft.Consumption/reservationSummaries?grain=Monthly&api-version=2024-08-01"
$headers = @{ Authorization = "Bearer $token" }

$r = Invoke-RestMethod -Uri $uri -Method Get -Headers $headers
$r.value[0].properties | ConvertTo-Json
