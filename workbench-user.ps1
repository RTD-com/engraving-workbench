[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('VerifyPackage', 'CheckRuntime', 'Init', 'Status', 'Install', 'Rollback', 'Uninstall', 'Launch')]
    [string] $Action,
    [Parameter(Mandatory)]
    [string] $Python,
    [Parameter(Mandatory)]
    [ValidatePattern('\A[0-9a-fA-F]{64}\z')]
    [string] $PythonSha256,
    [string] $Root,
    [string] $Workspace,
    [string] $Package,
    [string] $Sha256,
    [string] $Runtime,
    [string] $RuntimeManifest,
    [string] $RuntimeSha256,
    [string] $Version
)

$ErrorActionPreference = 'Stop'

function Assert-LiteralPath([string] $Literal, [string] $Label) {
    if ($Literal -notmatch '\A[A-Za-z]:\\[^\\]') {
        throw "$Label : enter an ordinary absolute local path."
    }
    $parts = $Literal.Substring(3).Split('\')
    foreach ($part in $parts) {
        if (!$part -or $part.EndsWith(' ') -or $part.EndsWith('.') -or $part -match '~[0-9]+(?:\.|$)' -or
            $part.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0) {
            throw "$Label : aliases, relative components and special characters are not allowed."
        }
        $stem = $part.Split('.')[0].TrimEnd(' ')
        if ($stem -match '\A(?:CON|PRN|AUX|NUL|CLOCK\$|COM[0-9\u00b9\u00b2\u00b3]|LPT[0-9\u00b9\u00b2\u00b3])\z') {
            throw "$Label : a Windows device name is not a file or folder."
        }
    }
}

function Get-OrdinaryEntry([string] $Literal, [bool] $Directory, [string] $Label) {
    Assert-LiteralPath $Literal $Label
    $cursor = $Literal.Substring(0, 3)
    $parts = $Literal.Substring(3).Split('\')
    for ($i = 0; $i -lt $parts.Length; $i++) {
        $cursor = [IO.Path]::Combine($cursor, $parts[$i])
        $flags = [IO.File]::GetAttributes($cursor)
        $needsDir = $Directory -or $i -lt $parts.Length - 1
        $isDir = ($flags -band [IO.FileAttributes]::Directory) -ne 0
        if (($flags -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or $needsDir -ne $isDir) {
            throw "$Label : links, reparse points and unexpected entry types are refused."
        }
    }
    return $cursor
}

function Assert-NotUnder([string] $Leaf, [string] $Area) {
    if ($Area -and ($Leaf.Equals($Area, [System.StringComparison]::OrdinalIgnoreCase) -or
        $Leaf.StartsWith($Area + '\', [System.StringComparison]::OrdinalIgnoreCase))) {
        throw 'The trusted management Python must not come from the workspace or candidate install root.'
    }
}

$managed = @('Init', 'Status', 'Install', 'Rollback', 'Uninstall', 'Launch') -contains $Action
$withPackage = @('VerifyPackage', 'CheckRuntime', 'Install') -contains $Action
$withRuntime = @('CheckRuntime', 'Install', 'Rollback', 'Launch') -contains $Action
$verb = @{ VerifyPackage = 'verify-package'; CheckRuntime = 'check-runtime'; Init = 'init'; Status = 'status'
           Install = 'install'; Rollback = 'rollback'; Uninstall = 'uninstall'; Launch = 'launch' }
$parameters = @($verb[$Action])
if ($managed) {
    $Root = Get-OrdinaryEntry $Root $true 'Root'
    $Workspace = Get-OrdinaryEntry $Workspace $true 'Workspace'
    $parameters += @('--root', $Root, '--workspace', $Workspace)
}
if ($withPackage) {
    $Package = Get-OrdinaryEntry $Package $false 'Package'
    if ($Sha256 -notmatch '\A[0-9a-fA-F]{64}\z') { throw 'An independently obtained package SHA-256 is required.' }
    $parameters += @('--package', $Package, '--sha256', $Sha256.ToLowerInvariant())
}
if ($withRuntime) {
    $Runtime = Get-OrdinaryEntry $Runtime $true 'Runtime'
    $RuntimeManifest = Get-OrdinaryEntry $RuntimeManifest $false 'RuntimeManifest'
    if ($RuntimeSha256 -notmatch '\A[0-9a-fA-F]{64}\z') { throw 'An independently obtained runtime manifest SHA-256 is required.' }
    $parameters += @('--runtime', $Runtime, '--runtime-manifest', $RuntimeManifest, '--runtime-sha256', $RuntimeSha256.ToLowerInvariant())
}
if ($Action -eq 'Rollback') {
    if ($Version -notmatch '\A(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}\z') { throw 'Choose one registered X.Y.Z version.' }
    $parameters += @('--version', $Version)
}
$exe = Get-OrdinaryEntry $Python $false 'Python'
Assert-NotUnder $exe $Root
Assert-NotUnder $exe $Workspace
if ($withRuntime) { Assert-NotUnder $exe $Runtime }
if ([IO.Path]::GetFileName($exe) -ne 'python.exe' -or
    (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash -ne $PythonSha256) {
    throw 'The explicitly approved Python executable or its SHA-256 does not match.'
}

$scriptHome = Get-OrdinaryEntry $PSScriptRoot $true 'Trusted checkout'
Assert-NotUnder $scriptHome $Root
Assert-NotUnder $scriptHome $Workspace
$entry = Get-OrdinaryEntry (Join-Path $scriptHome 'scripts\windows_candidate.py') $false 'Management entry'
$null = Get-OrdinaryEntry (Join-Path $scriptHome 'scripts\install_candidate.py') $false 'Candidate verifier'
$system32 = Get-OrdinaryEntry ([Environment]::SystemDirectory) $true 'Windows system folder'
$priorPath = $env:Path
$probe = 'import os, struct, sys; sys.exit(0 if os.name == "nt" and sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8 else 1)'
$baseArgs = @('-I', '-S', '-B', '-X', 'utf8')
Push-Location -LiteralPath $scriptHome
try {
    $env:Path = [IO.Path]::GetDirectoryName($exe) + ';' + $system32
    & $exe @baseArgs '-c' $probe
    if ($LASTEXITCODE -ne 0) { throw 'Use a trusted 64-bit Windows CPython 3.12 management interpreter.' }
    & $exe @baseArgs $entry @parameters
    $exitCode = $LASTEXITCODE
} finally {
    $env:Path = $priorPath
    Pop-Location
}
exit $exitCode
