param(
    [string] $Drawing,
    [ValidateSet('mm', 'cm', 'm', 'in', 'ft')]
    [string] $SourceUnit,
    [string] $Workspace
)

$ErrorActionPreference = 'Stop'
$workspaceRoot = if ($Workspace) {
    (Get-Item -LiteralPath $Workspace -ErrorAction Stop).FullName
} else {
    [IO.Directory]::GetParent($PSScriptRoot).FullName
}
if (!(Test-Path -LiteralPath $workspaceRoot -PathType Container)) {
    throw '工作区必须是已有目录。'
}
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '找不到项目 Python 环境。请先按照 README 安装依赖。'
}

$launch = @('-B', '-X', 'utf8', '-m', 'engraving.desktop', '--workspace', $workspaceRoot)
if ($Drawing) {
    $path = (Resolve-Path -LiteralPath $Drawing).ProviderPath
    $launch += @('--open', $path)
    if ($SourceUnit) {
        $launch += @('--source-unit', $SourceUnit)
    }
}
& $python @launch
exit $LASTEXITCODE

