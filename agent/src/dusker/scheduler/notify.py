"""Cross-platform priority system notifications for Windows & macOS."""

from __future__ import annotations

import os
import platform
import subprocess


def send_priority_notification(title: str, message: str) -> bool:
    """Send a high-priority native system notification on Windows or macOS."""
    sys_name = platform.system().lower()
    if sys_name == "windows":
        ps = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:DUSKER_NOTIFY_TITLE)
$body  = [System.Security.SecurityElement]::Escape($env:DUSKER_NOTIFY_BODY)
$xml = @"
<toast scenario="reminder">
  <visual>
    <binding template="ToastGeneric">
      <text>$title</text>
      <text>$body</text>
    </binding>
  </visual>
</toast>
"@
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("Windows PowerShell").Show($toast)
"""
        env = dict(os.environ)
        env["DUSKER_NOTIFY_TITLE"] = title
        env["DUSKER_NOTIFY_BODY"] = message
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            env=env,
            timeout=6,
            check=False,
        )
        return proc.returncode == 0

    if sys_name == "darwin":
        safe_title = title.replace('"', '\\"')
        safe_msg = message.replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}" sound name "Glass"'
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5, check=False)
        return proc.returncode == 0

    return False
