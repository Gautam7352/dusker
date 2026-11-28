package config

import (
	"os"
	"path/filepath"

	"gopkg.in/yaml.v3"
)

type Config struct {
	Collector struct {
		PollIntervalSeconds int `yaml:"poll_interval_seconds"`
	} `yaml:"collector"`
	Scheduler struct {
		MorningStartHour       int    `yaml:"morning_start_hour"`
		CheckinIntervalMinutes int    `yaml:"checkin_interval_minutes"`
		EveningReviewHour      int    `yaml:"evening_review_hour"`
		NotificationPriority   string `yaml:"notification_priority"`
	} `yaml:"scheduler"`
	Shortcuts struct {
		MasterPauseHoldMs int `yaml:"master_pause_hold_ms"`
		TalkPressCount    int `yaml:"talk_press_count"`
		TalkWindowMs      int `yaml:"talk_window_ms"`
	} `yaml:"shortcuts"`
}

func Default() Config {
	var c Config
	c.Collector.PollIntervalSeconds = 300
	c.Scheduler.MorningStartHour = 5
	c.Scheduler.CheckinIntervalMinutes = 180
	c.Scheduler.EveningReviewHour = 19
	c.Scheduler.NotificationPriority = "high"
	c.Shortcuts.MasterPauseHoldMs = 5000
	c.Shortcuts.TalkPressCount = 3
	c.Shortcuts.TalkWindowMs = 900
	return c
}

func Load(path string) (Config, error) {
	cfg := Default()
	if path == "" {
		return cfg, nil
	}
	abs, err := filepath.Abs(path)
	if err != nil {
		return cfg, err
	}
	data, err := os.ReadFile(abs)
	if err != nil {
		if os.IsNotExist(err) {
			return cfg, nil
		}
		return cfg, err
	}
	if err := yaml.Unmarshal(data, &cfg); err != nil {
		return cfg, err
	}
	if cfg.Collector.PollIntervalSeconds <= 0 {
		cfg.Collector.PollIntervalSeconds = 300
	}
	if cfg.Scheduler.CheckinIntervalMinutes <= 0 {
		cfg.Scheduler.CheckinIntervalMinutes = 180
	}
	if cfg.Shortcuts.MasterPauseHoldMs <= 0 {
		cfg.Shortcuts.MasterPauseHoldMs = 5000
	}
	if cfg.Shortcuts.TalkPressCount <= 0 {
		cfg.Shortcuts.TalkPressCount = 3
	}
	if cfg.Shortcuts.TalkWindowMs <= 0 {
		cfg.Shortcuts.TalkWindowMs = 900
	}
	return cfg, nil
}
