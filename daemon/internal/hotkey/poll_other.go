//go:build !windows && !darwin

package hotkey

func IsF9Pressed() bool {
	return false
}
