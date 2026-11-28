//go:build windows

package hotkey

import "syscall"

const vkF9 = 0x78

var (
	user32           = syscall.NewLazyDLL("user32.dll")
	procAsyncKeyStat = user32.NewProc("GetAsyncKeyState")
)

func IsF9Pressed() bool {
	ret, _, _ := procAsyncKeyStat.Call(uintptr(vkF9))
	return (ret & 0x8000) != 0
}
