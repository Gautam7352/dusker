package hotkey

import "time"

type Event int

const (
	EventNone Event = iota
	EventMasterPauseToggle
	EventTalkToggle
)

// F9Detector distinguishes a 5-second continuous hold (master pause)
// from a rapid triple-press (toggle Talk-to-Agent mode).
type F9Detector struct {
	holdDuration  time.Duration
	pressTarget   int
	pressWindow   time.Duration
	wasPressed    bool
	pressStart    time.Time
	holdFired     bool
	recentPresses []time.Time
}

func NewF9Detector(holdMs, pressTarget, windowMs int) *F9Detector {
	return &F9Detector{
		holdDuration: time.Duration(holdMs) * time.Millisecond,
		pressTarget:  pressTarget,
		pressWindow:  time.Duration(windowMs) * time.Millisecond,
	}
}

func (d *F9Detector) Step(pressed bool, now time.Time) Event {
	if pressed && !d.wasPressed {
		d.wasPressed = true
		d.pressStart = now
		d.holdFired = false
		return EventNone
	}

	if pressed && d.wasPressed {
		if !d.holdFired && now.Sub(d.pressStart) >= d.holdDuration {
			d.holdFired = true
			d.recentPresses = nil
			return EventMasterPauseToggle
		}
		return EventNone
	}

	if !pressed && d.wasPressed {
		d.wasPressed = false
		if d.holdFired {
			d.holdFired = false
			return EventNone
		}
		// Short press completed: count toward triple-press window
		cutoff := now.Add(-d.pressWindow)
		filtered := d.recentPresses[:0]
		for _, t := range d.recentPresses {
			if !t.Before(cutoff) {
				filtered = append(filtered, t)
			}
		}
		filtered = append(filtered, now)
		d.recentPresses = filtered
		if len(d.recentPresses) >= d.pressTarget {
			d.recentPresses = nil
			return EventTalkToggle
		}
	}

	return EventNone
}
