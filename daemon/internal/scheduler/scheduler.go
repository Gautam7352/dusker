package scheduler

import (
	"time"

	"github.com/dusker/daemon/internal/config"
)

type Action string

const (
	ActionNone           Action = ""
	ActionMorningCheckin Action = "morning"
	ActionIntervalCheck  Action = "interval"
	ActionEveningCheckin Action = "evening"
	ActionCollect        Action = "collect"
)

type State struct {
	Paused          bool
	LastMorningDate string
	LastEveningDate string
	LastUserUpdate  time.Time
	LastCheckin     time.Time
	LastCollect     time.Time
}

// EvaluateTick decides what single background or check-in action should run next.
func EvaluateTick(st State, now time.Time, cfg config.Config) Action {
	if st.Paused {
		return ActionNone
	}

	today := now.Format("2006-01-02")

	// 1. Morning prompt when user starts working after morning_start_hour (default 5 AM)
	if now.Hour() >= cfg.Scheduler.MorningStartHour && st.LastMorningDate != today {
		return ActionMorningCheckin
	}

	// 2. Interval check-in every N minutes (default 180m = 3h) if no update was given
	interval := time.Duration(cfg.Scheduler.CheckinIntervalMinutes) * time.Minute
	lastActivity := st.LastUserUpdate
	if st.LastCheckin.After(lastActivity) {
		lastActivity = st.LastCheckin
	}
	if !lastActivity.IsZero() && now.Sub(lastActivity) >= interval {
		return ActionIntervalCheck
	}

	// 3. Evening standup after evening_review_hour
	if now.Hour() >= cfg.Scheduler.EveningReviewHour && st.LastEveningDate != today {
		return ActionEveningCheckin
	}

	// 4. Periodic passive collection (ActivityWatch / Git / fallback probe)
	poll := time.Duration(cfg.Collector.PollIntervalSeconds) * time.Second
	if st.LastCollect.IsZero() || now.Sub(st.LastCollect) >= poll {
		return ActionCollect
	}

	return ActionNone
}
