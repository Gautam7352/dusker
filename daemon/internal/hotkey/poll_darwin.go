//go:build darwin

package hotkey

/*
#cgo LDFLAGS: -framework ApplicationServices
#include <ApplicationServices/ApplicationServices.h>
bool isF9Down() {
    return CGEventSourceKeyState(kCGEventSourceStateCombinedSessionState, (CGKeyCode)101);
}
*/
import "C"

func IsF9Pressed() bool {
	return bool(C.isF9Down())
}
