"""Accessibility-tree first GUI interaction tool for Windows & macOS."""

from __future__ import annotations

import platform
import subprocess
from typing import Any


def _inspect_windows_tree(window_hint: str) -> dict[str, Any]:
    ps = r"""
Add-Type -AssemblyName UIAutomationClient
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = [System.Windows.Automation.Condition]::TrueCondition
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
$out = @()
foreach ($w in $wins) {
    $name = $w.Current.Name
    if ($name -and ($env:DUSKER_WIN_HINT -eq '' -or $name -like "*$env:DUSKER_WIN_HINT*")) {
        $out += $name
        if ($out.Count -ge 15) { break }
    }
}
$out -join "`n"
"""
    import os

    env = dict(os.environ)
    env["DUSKER_WIN_HINT"] = window_hint or ""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        env=env,
        timeout=6,
        check=False,
    )
    items = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return {"platform": "windows", "elements": items}


def _inspect_macos_tree(window_hint: str) -> dict[str, Any]:
    script = (
        'tell application "System Events" to get name of every application process whose visible is true'
    )
    proc = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        timeout=6,
        check=False,
    )
    raw = [x.strip() for x in proc.stdout.split(",") if x.strip()]
    if window_hint:
        raw = [x for x in raw if window_hint.lower() in x.lower()]
    return {"platform": "darwin", "elements": raw[:15]}


def gui_interact(
    action: str,
    target: str,
    text: str | None = None,
) -> dict[str, Any]:
    """Execute accessibility-tree inspection or confirmed GUI interaction."""
    sys_name = platform.system().lower()
    if action == "inspect_tree":
        if sys_name == "windows":
            return _inspect_windows_tree(target)
        if sys_name == "darwin":
            return _inspect_macos_tree(target)
        return {"platform": sys_name, "elements": [], "note": "Unsupported OS for UI tree"}

    if sys_name == "darwin":
        if action == "click":
            safe_target = target.replace('"', '\\"')
            proc = subprocess.run(
                ["osascript", "-e", f'tell application "{safe_target}" to activate'],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return {"status": "ok" if proc.returncode == 0 else "error", "stderr": proc.stderr.strip()}
        if action == "type_text":
            safe_txt = (text or "").replace('"', '\\"')
            proc = subprocess.run(
                ["osascript", "-e", f'tell application "System Events" to keystroke "{safe_txt}"'],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return {"status": "ok" if proc.returncode == 0 else "error", "stderr": proc.stderr.strip()}

    if sys_name == "windows":
        import os

        env = dict(os.environ)
        env["DUSKER_GUI_TARGET"] = target
        env["DUSKER_GUI_TEXT"] = text or ""
        if action == "click":
            cmd = "$ws = New-Object -ComObject WScript.Shell; $ws.AppActivate($env:DUSKER_GUI_TARGET)"
        elif action == "type_text":
            cmd = "$ws = New-Object -ComObject WScript.Shell; $ws.SendKeys($env:DUSKER_GUI_TEXT)"
        elif action == "hotkey":
            cmd = "$ws = New-Object -ComObject WScript.Shell; $ws.SendKeys($env:DUSKER_GUI_TARGET)"
        else:
            return {"error": f"Unknown action: {action}"}
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
            check=False,
        )
        return {"status": "ok" if proc.returncode == 0 else "error", "stderr": proc.stderr.strip()}

    return {"error": f"GUI action {action} not supported on {sys_name}"}
