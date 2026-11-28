package notify

import (
	"os"
	"os/exec"
	"runtime"
	"strings"
)

// SendPriority emits a high-priority native system notification on Windows, macOS, or Linux.
func SendPriority(title, message string) error {
	switch runtime.GOOS {
	case "windows":
		ps := `
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:DUSKER_NOTIFY_TITLE)
$body  = [System.Security.SecurityElement]::Escape($env:DUSKER_NOTIFY_BODY)
$xml = "<toast scenario='reminder'><visual><binding template='ToastGeneric'><text>$title</text><text>$body</text></binding></visual></toast>"
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("Windows PowerShell").Show($toast)
`
		cmd := exec.Command("powershell", "-NoProfile", "-Command", ps)
		cmd.Env = append(os.Environ(), "DUSKER_NOTIFY_TITLE="+title, "DUSKER_NOTIFY_BODY="+message)
		return cmd.Run()

	case "darwin":
		safeTitle := strings.ReplaceAll(title, `"`, `\"`)
		safeMsg := strings.ReplaceAll(message, `"`, `\"`)
		script := `display notification "` + safeMsg + `" with title "` + safeTitle + `" sound name "Glass"`
		return exec.Command("osascript", "-e", script).Run()

	default:
		return exec.Command("notify-send", "-u", "critical", title, message).Run()
	}
}
