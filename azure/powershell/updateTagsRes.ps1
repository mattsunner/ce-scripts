<#
.SYNOPSIS
  Safely add/merge a single tag to multiple Azure resources across subscriptions.

.PARAMETER inputCsv
  Path to CSV with SubscriptionId,ResourceId (full resource ID path).

.PARAMETER tagKey
  Tag name.

.PARAMETER tagValue
  Tag value.

.EXAMPLE
  .\updateTagsRes.ps1 -inputCsv .\resource-list.csv -tagKey Environment -tagValue Prod -WhatIf

.NOTES
  CSV format: SubscriptionId,ResourceId
  ResourceId should be the full Azure resource ID, e.g.:
  /subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/{provider}/{type}/{name}

#>
[CmdletBinding(SupportsShouldProcess=$true, ConfirmImpact='Medium')]
Param (
  [Parameter(Mandatory)][ValidateNotNullOrEmpty()][ValidateScript({ Test-Path $_ })][string]$inputCsv,
  [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$tagKey,
  [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$tagValue
)

Import-Module Az.Resources -ErrorAction Stop

# Ensure auth
try {
  if (-not (Get-AzContext)) {
    Connect-AzAccount | Out-Null
  }
} catch {
  Write-Error "Cannot authenticate to Azure: $_"
  exit 1
}

# Load CSV
$csv = Import-Csv $inputCsv
$results = @()

foreach ($batch in $csv | Group-Object SubscriptionId) {
  $sub = $batch.Name
  try {
    Set-AzContext -SubscriptionId $sub -ErrorAction Stop
  } catch {
    Write-Warning "Cannot set context to subscription $($sub): $($_)"
    continue
  }

  foreach ($row in $batch.Group) {
    $resId = $row.ResourceId
    $record = [PSCustomObject]@{
      Subscription = $sub
      ResourceId   = $resId
      Status       = $null
      Message      = $null
    }

    if ($PSCmdlet.ShouldProcess($resId, "Merge tag $tagKey=$tagValue")) {
      try {
        # Fetch existing tags from Resource
        $resource = Get-AzResource -ResourceId $resId -ErrorAction Stop
        $tags = @{}
        if ($resource.Tags) {
          # Copy existing tags to new hashtable
          foreach ($key in $resource.Tags.Keys) {
            $tags[$key] = $resource.Tags[$key]
          }
        }
        $tags[$tagKey] = $tagValue

        # Retry wrapper
        $maxRetries = 3
        $success = $false
        for ($attempt = 1; $attempt -le $maxRetries; $attempt++) {
          try {
            Update-AzTag -ResourceId $resId -Tag $tags -Operation Merge -ErrorAction Stop
            $success = $true
            break
          } catch {
            if ($attempt -eq $maxRetries) {
              throw
            }
            Start-Sleep -Seconds ([math]::Pow(2, $attempt))
          }
        }

        if ($success) {
          $record.Status  = 'Success'
        } else {
          $record.Status  = 'Failed'
          $record.Message = "Unknown error during tag update."
        }
      } catch {
        $record.Status  = 'Failed'
        $record.Message = $_.Exception.Message
      }
    }

    $results += $record
  }
}

# Summary
Write-Host "`n=== Summary ===" -ForegroundColor Cyan
$results | Format-Table -AutoSize

# Show full error messages for failed items
$failed = $results | Where-Object { $_.Status -eq 'Failed' }
if ($failed) {
  Write-Host "`n=== Failed Operations (Full Details) ===" -ForegroundColor Red
  $failed | Format-List Subscription, ResourceId, Status, Message
}

# Optionally:
# $results | Export-Csv updated-tags-report.csv -NoType

if ($failed) { exit 1 }
