[CmdletBinding()]
param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]] $AppArgs = @()
)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$pythonPath = if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
    Join-Path $repoRoot '.venv\Scripts\python.exe'
} else { Join-Path $repoRoot '.venv/bin/python' }
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw 'TuneMoves environment is missing. Run: python scripts/bootstrap.py --desktop'
}
& $pythonPath -m tunemoves gui @AppArgs
exit $LASTEXITCODE
