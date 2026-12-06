#requires -Version 5.1
<#
Checks the desktop shell layout regression: Eject, Move to, and return on close.
Uses Windows UIAutomation, so it needs no extra dependency.
Close TDPRT before running. The script starts the release build itself and kills it after.
Usage: powershell -ExecutionPolicy Bypass -File scripts/gui-regression.ps1
#>
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$repo = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $repo "ui\src-tauri\target\release\tdprt.exe"
$layoutFile = Join-Path $env:APPDATA "com.tdprt.desktop\layout.txt"
$backup = $null
$app = $null

function Assert($condition, $message) {
    if (-not $condition) { throw "FAIL: $message" }
}

function Get-AppWindows($processId) {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $condition = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $processId
    )
    @($root.FindAll([System.Windows.Automation.TreeScope]::Children, $condition) |
        Where-Object { $_.Current.ClassName -eq "Tauri Window" })
}

function Wait-AppWindow($processId, $name, $timeout = 30) {
    $deadline = (Get-Date).AddSeconds($timeout)
    do {
        $window = Get-AppWindows $processId |
            Where-Object { $_.Current.Name -eq $name } | Select-Object -First 1
        if ($window) { return $window }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    throw "FAIL: window '$name' did not appear"
}

function Wait-NoWindow($processId, $name, $timeout = 15) {
    $deadline = (Get-Date).AddSeconds($timeout)
    do {
        $window = Get-AppWindows $processId |
            Where-Object { $_.Current.Name -eq $name } | Select-Object -First 1
        if (-not $window) { return }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    throw "FAIL: window '$name' did not close"
}

function Find-Descendant($parent, $type, $name) {
    $condition = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $type
        )),
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::NameProperty, $name
        ))
    )
    $parent.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition)
}

function Wait-Descendant($parent, $type, $name, $timeout = 15) {
    $deadline = (Get-Date).AddSeconds($timeout)
    do {
        $element = Find-Descendant $parent $type $name
        if ($element) { return $element }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    throw "FAIL: control '$name' did not appear"
}

function Invoke-Button($parent, $name) {
    $button = Wait-Descendant $parent ([System.Windows.Automation.ControlType]::Button) $name
    $pattern = $null
    if ($button.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
        $pattern.Invoke()
        return
    }
    if ($button.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$pattern)) {
        $pattern.Toggle()
        return
    }
    if ($button.TryGetCurrentPattern([System.Windows.Automation.LegacyIAccessiblePattern]::Pattern, [ref]$pattern)) {
        $pattern.DoDefaultAction()
        return
    }
    throw "FAIL: button '$name' cannot be pressed"
}

function Select-Tab($parent, $name) {
    $tab = Wait-Descendant $parent ([System.Windows.Automation.ControlType]::TabItem) $name
    $tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
}

function Select-ComboItem($scope, $combo, $name) {
    $combo.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
    $item = Wait-Descendant $scope ([System.Windows.Automation.ControlType]::ListItem) $name
    $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
}

if (Get-Process tdprt -ErrorAction SilentlyContinue) {
    throw "FAIL: close the running TDPRT app first"
}
if (-not (Test-Path $exe)) {
    throw "FAIL: release build missing; run npm --prefix ui run tauri build"
}

try {
    if (Test-Path $layoutFile) {
        $backup = [System.IO.Path]::GetTempFileName()
        Copy-Item $layoutFile $backup
    }

    $app = Start-Process -FilePath $exe -PassThru
    $main = Wait-AppWindow $app.Id "TDPRT" 40

    foreach ($window in Get-AppWindows $app.Id) {
        if ($window.Current.Name -ne "TDPRT") {
            $window.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        }
    }
    $deadline = (Get-Date).AddSeconds(15)
    while (@(Get-AppWindows $app.Id).Count -gt 1 -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 250
    }
    Assert (@(Get-AppWindows $app.Id).Count -eq 1) "extra windows did not close"

    Invoke-Button $main "Settings"
    Select-Tab $main "Settings"
    Invoke-Button $main "Eject"

    $extra = Wait-AppWindow $app.Id "Settings"
    Assert (@(Get-AppWindows $app.Id).Count -eq 2) "Eject did not create exactly one extra window"
    $eject = Wait-Descendant $extra ([System.Windows.Automation.ControlType]::Button) "Eject"
    Assert (-not $eject.Current.IsEnabled) "Eject should be disabled when alone in a window"

    $move = Wait-Descendant $extra ([System.Windows.Automation.ControlType]::ComboBox) "Move Settings to"
    Select-ComboItem $extra $move "Main window"
    Wait-NoWindow $app.Id "Settings"
    $main = Wait-AppWindow $app.Id "TDPRT"
    Assert (Wait-Descendant $main ([System.Windows.Automation.ControlType]::TabItem) "Settings") `
        "Settings did not return to the main window"

    Select-Tab $main "Settings"
    Invoke-Button $main "Eject"
    $extra = Wait-AppWindow $app.Id "Settings"
    $eject = Wait-Descendant $extra ([System.Windows.Automation.ControlType]::Button) "Eject"
    Assert (-not $eject.Current.IsEnabled) "Eject should be disabled when alone in a window"

    $extra.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
    Wait-NoWindow $app.Id "Settings"
    $main = Wait-AppWindow $app.Id "TDPRT"
    Assert (Wait-Descendant $main ([System.Windows.Automation.ControlType]::TabItem) "Settings") `
        "closing the extra window did not return Settings to the main window"

    Write-Output "PASS: Eject, Move to, and return on close"
}
finally {
    if ($app) {
        & taskkill.exe /PID $app.Id /T /F 2>$null | Out-Null
    }
    Start-Sleep -Milliseconds 500
    if ($backup) {
        Copy-Item $backup $layoutFile -Force
        Remove-Item $backup -Force
    } elseif (Test-Path $layoutFile) {
        Remove-Item $layoutFile -Force
    }
}

