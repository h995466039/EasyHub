param(
    [string]$BaseUrl = "http://127.0.0.1:8000",
    [int]$TimeoutSec = 5
)

$ErrorActionPreference = "Stop"
$url = $BaseUrl.TrimEnd("/") + "/api/v1/ready"
try {
    $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $TimeoutSec
    if ($response.StatusCode -eq 200) {
        Write-Output "OK $url"
        exit 0
    }
    Write-Output "UNEXPECTED $($response.StatusCode) $url"
    exit 1
} catch {
    Write-Output "FAIL $url : $($_.Exception.Message)"
    exit 1
}
