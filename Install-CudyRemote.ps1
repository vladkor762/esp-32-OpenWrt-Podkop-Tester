param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^([0-9]{1,3}\.){3}[0-9]{1,3}$')]
    [string] $RouterIP,

    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string] $WanInterface = 'wan'
)
$ErrorActionPreference = 'Stop'
$bytes = [System.Net.IPAddress]::Parse($RouterIP).GetAddressBytes()
if ($bytes.Length -ne 4 -or -not (
    $bytes[0] -eq 10 -or
    ($bytes[0] -eq 192 -and $bytes[1] -eq 168) -or
    ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31)
)) { throw 'Enter the private LAN IPv4 address of your Cudy.' }

$ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
$scp = (Get-Command scp.exe -ErrorAction Stop).Source
$installer = Join-Path $PSScriptRoot 'router/install.sh'
$api = Join-Path $PSScriptRoot 'router/cudy-api.cgi'
foreach ($file in @($installer, $api)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing $file. Download and extract the entire project."
    }
}

$target = "root@$RouterIP"
$uploadDir = '/tmp/cudy-remote-install'
& $ssh $target "mkdir -p $uploadDir"
if ($LASTEXITCODE -ne 0) { throw 'SSH setup failed. Nothing was installed.' }
# Legacy SCP mode is needed for OpenWrt without an SFTP server.
& $scp -O $installer $api "${target}:${uploadDir}/"
if ($LASTEXITCODE -ne 0) { throw 'Copy failed. Nothing was installed.' }
& $ssh $target "cd $uploadDir && sh install.sh $RouterIP $WanInterface"
if ($LASTEXITCODE -ne 0) { throw 'Installation did not complete. Review the error above.' }
