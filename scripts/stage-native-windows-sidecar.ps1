[CmdletBinding()]
param(
    [string]$SourceDirectory = "",
    [string]$Rustc = "rustc"
)

$ErrorActionPreference = "Stop"
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
if (-not $SourceDirectory) {
    $SourceDirectory = Join-Path $root "dist\UsSeusBackend"
}
$source = [IO.Path]::GetFullPath($SourceDirectory)
$sourceExe = Join-Path $source "UsSeusBackend.exe"
$sourceInternal = Join-Path $source "_internal"
$binaryRoot = [IO.Path]::GetFullPath((Join-Path $root "src-tauri\binaries"))

function Assert-ChildPath([string]$Path, [string]$Parent) {
    $fullPath = [IO.Path]::GetFullPath($Path)
    $fullParent = [IO.Path]::GetFullPath($Parent).TrimEnd('\') + '\'
    if (-not $fullPath.StartsWith($fullParent, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to modify a path outside the staging directory."
    }
    return $fullPath
}

if (-not (Test-Path -LiteralPath $sourceExe -PathType Leaf)) {
    throw "PyInstaller backend executable was not found. Build UsSeusBackend.spec first."
}
if (-not (Test-Path -LiteralPath $sourceInternal -PathType Container)) {
    throw "PyInstaller onedir runtime payload was not found."
}

$rustInfo = & $Rustc -Vv
if ($LASTEXITCODE -ne 0) {
    throw "rustc failed while detecting the Windows target triple."
}
$hostLine = $rustInfo | Where-Object { $_ -match '^host:\s+' } | Select-Object -First 1
if (-not $hostLine) {
    throw "rustc did not report a host target triple."
}
$targetTriple = ($hostLine -replace '^host:\s+', '').Trim()
if ($targetTriple -notmatch 'windows') {
    throw "The detected target is not a Windows target."
}

$targetExe = Assert-ChildPath (Join-Path $binaryRoot "UsSeusBackend-$targetTriple.exe") $binaryRoot
$targetInternal = Assert-ChildPath (Join-Path $binaryRoot "_internal") $binaryRoot
New-Item -ItemType Directory -Force -Path $binaryRoot | Out-Null
Copy-Item -LiteralPath $sourceExe -Destination $targetExe -Force
if (Test-Path -LiteralPath $targetInternal) {
    Remove-Item -LiteralPath $targetInternal -Recurse -Force
}
Copy-Item -LiteralPath $sourceInternal -Destination $targetInternal -Recurse

$payloadFiles = Get-ChildItem -LiteralPath $targetInternal -Recurse -File
$blocked = $payloadFiles | Where-Object {
    $relative = $_.FullName.Substring($targetInternal.Length).TrimStart('\', '/')
    $publicCaBundle = $relative -in @(
        'certifi\cacert.pem',
        'grpc\_cython\_credentials\roots.pem'
    )
    $credentialDocument = $_.Name -match '(?:credential|client[_-]?secret|access[_-]?token|refresh[_-]?token|password)' -and
        $_.Extension -match '^\.(?:json|ya?ml|toml|ini|cfg|conf|txt)$'
    $_.Name -match '^\.env(?:\.|$)' -or
    $_.Extension -match '^\.(?:db|sqlite|sqlite3|key|p12|pfx)$' -or
    ($_.Extension -eq '.pem' -and -not $publicCaBundle) -or
    $credentialDocument -or
    $relative -match '^(?:data|logs)[\\/]'
}
if ($blocked) {
    $blockedNames = ($blocked | Select-Object -ExpandProperty Name -Unique) -join ', '
    throw "Blocked runtime-state or secret-like files were staged: $blockedNames"
}

Write-Output "Target triple: $targetTriple"
Write-Output "Tauri sidecar: $targetExe"
Write-Output "Runtime payload: $targetInternal"
Write-Output "Runtime files: $($payloadFiles.Count)"
