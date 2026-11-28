package hotkey

import (
	"testing"
	"time"
)

func TestHoldF9FiveSecondsTriggersMasterPauseOnce(t *testing.T) {
	d := NewF9Detector(5000, 3, 900)
	t0 := time.Now()

	if ev := d.Step(true, t0); ev != EventNone {
		t.Fatalf("expected none on press down, got %v", ev)
	}
	if ev := d.Step(true, t0.Add(4900*time.Millisecond)); ev != EventNone {
		t.Fatalf("expected none before 5s, got %v", ev)
	}
	if ev := d.Step(true, t0.Add(5000*time.Millisecond)); ev != EventMasterPauseToggle {
		t.Fatalf("expected EventMasterPauseToggle at 5s, got %v", ev)
	}
	// Continuing to hold or releasing should not fire again
	if ev := d.Step(true, t0.Add(6000*time.Millisecond)); ev != EventNone {
		t.Fatalf("expected none while still holding, got %v", ev)
	}
	if ev := d.Step(false, t0.Add(6100*time.Millisecond)); ev != EventNone {
		t.Fatalf("expected none on release after hold, got %v", ev)
	}
}

func TestTriplePressF9TriggersTalkToggle(t *testing.T) {
	d := NewF9Detector(5000, 3, 900)
	t0 := time.Now()

	for i := 0; i < 2; i++ {
		base := t0.Add(time.Duration(i*200) * time.Millisecond)
		if ev := d.Step(true, base); ev != EventNone {
			t.Fatalf("unexpected event on press %d", i)
		}
		if ev := d.Step(false, base.Add(50*time.Millisecond)); ev != EventNone {
			t.Fatalf("unexpected event on release %d", i)
		}
	}
	// 3rd press
	base := t0.Add(400 * time.Millisecond)
	d.Step(true, base)
	if ev := d.Step(false, base.Add(50*time.Millisecond)); ev != EventTalkToggle {
		t.Fatalf("expected EventTalkToggle on 3rd release, got %v", ev)
	}
}
