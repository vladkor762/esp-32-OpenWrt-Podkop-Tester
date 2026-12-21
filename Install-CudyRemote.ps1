param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^([0-9]{1,3}\.){3}[0-9]{1,3}$')]
    [string] $RouterIP,

    [ValidatePattern('^[a-zA-Z0-9_-]{1,32}$')]
    [string] $WanInterface = 'wan',

    [ValidatePattern('^[a-zA-Z0-9_-]{1,32}$')]
    [string] $LanInterface = 'lan'
)
$ErrorActionPreference = 'Stop'
$bytes = [System.Net.IPAddress]::Parse($RouterIP).GetAddressBytes()
if ($bytes.Length -ne 4 -or -not (
    $bytes[0] -eq 10 -or
    ($bytes[0] -eq 192 -and $bytes[1] -eq 168) -or
    ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31)
)) { throw 'Enter the private LAN IPv4 address of your OpenWrt router.' }
$RouterIP = $bytes -join '.'

$ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
$scp = (Get-Command scp.exe -ErrorAction Stop).Source
$router = Join-Path $PSScriptRoot 'router'
if (-not (Test-Path -LiteralPath (Join-Path $router 'install.sh') -PathType Leaf)) {
    throw 'Missing router files. Download and extract the whole project.'
}

$target = "root@$RouterIP"
$uploadDir = (& $ssh $target "umask 077; mktemp -d /tmp/testertool.XXXXXXXX" | Select-Object -Last 1)
if ($LASTEXITCODE -ne 0 -or $uploadDir -notmatch '^/tmp/testertool\.[A-Za-z0-9]{8}$') {
    throw 'SSH setup failed. Nothing was installed.'
}
# Legacy SCP mode is needed for an OpenWrt router without an SFTP server.
& $scp -O -r $router "${target}:${uploadDir}/"
if ($LASTEXITCODE -ne 0) {
    throw "Copy failed. Nothing was installed. Temporary directory on the router: $uploadDir"
}
& $ssh $target "trap 'rm -rf $uploadDir' EXIT; sh $uploadDir/router/install.sh $RouterIP $WanInterface $LanInterface"
if ($LASTEXITCODE -ne 0) {
    throw 'Installation did not complete. Review the error above.'
}
