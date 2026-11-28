package scheduler

import (
	"testing"
	"time"

	"github.com/dusker/daemon/internal/config"
)

func TestEvaluateTickRespectsPauseAndSchedules(t *testing.T) {
	cfg := config.Default()
	now := time.Date(2026, 11, 28, 9, 0, 0, 0, time.Local)

	// Paused suppresses everything
	if act := EvaluateTick(State{Paused: true}, now, cfg); act != ActionNone {
		t.Fatalf("expected ActionNone when paused, got %s", act)
	}

	// Morning check-in after 5AM when not done today
	if act := EvaluateTick(State{}, now, cfg); act != ActionMorningCheckin {
		t.Fatalf("expected ActionMorningCheckin, got %s", act)
	}

	// 3h no-update interval
	st := State{
		LastMorningDate: "2026-11-28",
		LastUserUpdate:  now.Add(-185 * time.Minute),
		LastCollect:     now,
	}
	if act := EvaluateTick(st, now, cfg); act != ActionIntervalCheck {
		t.Fatalf("expected ActionIntervalCheck after 3h, got %s", act)
	}
}
