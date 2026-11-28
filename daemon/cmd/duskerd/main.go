package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"syscall"
	"time"

	"github.com/dusker/daemon/internal/config"
	"github.com/dusker/daemon/internal/hotkey"
	"github.com/dusker/daemon/internal/notify"
	"github.com/dusker/daemon/internal/scheduler"
)

type agentStatus struct {
	TrackingPaused   bool   `json:"tracking_paused"`
	TalkModeEnabled  bool   `json:"talk_mode_enabled"`
	LastMorningDate  string `json:"last_morning_date"`
	LastCheckinAt    string `json:"last_checkin_at"`
	LastUserUpdateAt string `json:"last_user_update_at"`
}

func runPythonAgent(agentDir, configPath string, args ...string) ([]byte, error) {
	fullArgs := append([]string{"run", "dusker", "--config", configPath}, args...)
	cmd := exec.Command("uv", fullArgs...)
	cmd.Dir = agentDir
	return cmd.CombinedOutput()
}

func launchInteractiveTerminal(agentDir, configPath string, args ...string) {
	subArgs := append([]string{"run", "dusker", "--config", configPath}, args...)
	if runtime.GOOS == "windows" {
		cmdLine := append([]string{"/C", "start", "Dusker Check-In", "uv"}, subArgs...)
		cmd := exec.Command("cmd", cmdLine...)
		cmd.Dir = agentDir
		_ = cmd.Start()
		return
	}
	if runtime.GOOS == "darwin" {
		joined := "cd " + agentDir + " && uv"
		for _, a := range subArgs {
			joined += " " + a
		}
		script := fmt.Sprintf(`tell application "Terminal" to do script %q`, joined)
		_ = exec.Command("osascript", "-e", script).Start()
		return
	}
	cmd := exec.Command("uv", subArgs...)
	cmd.Dir = agentDir
	_ = cmd.Start()
}

func syncStatusFromDB(agentDir, configPath string, st *scheduler.State) {
	out, err := runPythonAgent(agentDir, configPath, "status")
	if err != nil {
		return
	}
	var parsed agentStatus
	if err := json.Unmarshal(out, &parsed); err != nil {
		return
	}
	st.Paused = parsed.TrackingPaused
	if parsed.LastMorningDate != "" {
		st.LastMorningDate = parsed.LastMorningDate
	}
	if t, err := time.Parse(time.RFC3339, parsed.LastUserUpdateAt); err == nil {
		st.LastUserUpdate = t
	}
	if t, err := time.Parse(time.RFC3339, parsed.LastCheckinAt); err == nil {
		st.LastCheckin = t
	}
}

func main() {
	cfgFlag := flag.String("config", "config.yaml", "Path to config.yaml")
	agentDirFlag := flag.String("agent-dir", "agent", "Path to Python agent directory")
	flag.Parse()

	absCfg, _ := filepath.Abs(*cfgFlag)
	absAgent, _ := filepath.Abs(*agentDirFlag)

	cfg, err := config.Load(absCfg)
	if err != nil {
		log.Fatalf("config load failed: %v", err)
	}

	log.Printf("duskerd starting (os=%s, poll=%ds, checkin=%dm)",
		runtime.GOOS, cfg.Collector.PollIntervalSeconds, cfg.Scheduler.CheckinIntervalMinutes)

	// Ensure vault exists on startup
	if _, err := runPythonAgent(absAgent, absCfg, "init-vault"); err != nil {
		log.Printf("warning: init-vault failed: %v", err)
	}

	state := scheduler.State{LastUserUpdate: time.Now()}
	syncStatusFromDB(absAgent, absCfg, &state)

	detector := hotkey.NewF9Detector(
		cfg.Shortcuts.MasterPauseHoldMs,
		cfg.Shortcuts.TalkPressCount,
		cfg.Shortcuts.TalkWindowMs,
	)

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)

	hotkeyTicker := time.NewTicker(50 * time.Millisecond)
	schedTicker := time.NewTicker(15 * time.Second)
	defer hotkeyTicker.Stop()
	defer schedTicker.Stop()

	for {
		select {
		case <-sigCh:
			log.Println("duskerd shutting down cleanly")
			return

		case now := <-hotkeyTicker.C:
			ev := detector.Step(hotkey.IsF9Pressed(), now)
			switch ev {
			case hotkey.EventMasterPauseToggle:
				out, err := runPythonAgent(absAgent, absCfg, "pause", "--state", "toggle")
				if err == nil {
					var res struct {
						TrackingPaused bool `json:"tracking_paused"`
					}
					_ = json.Unmarshal(out, &res)
					state.Paused = res.TrackingPaused
					msg := "Tracking and scheduled prompts resumed."
					if state.Paused {
						msg = "Master pause active: all tracking and prompts paused."
					}
					_ = notify.SendPriority("Dusker Master Shortcut (5s F9)", msg)
					log.Println(msg)
				}
			case hotkey.EventTalkToggle:
				out, err := runPythonAgent(absAgent, absCfg, "talk-toggle", "--state", "toggle")
				if err == nil {
					var res struct {
						TalkModeEnabled bool `json:"talk_mode_enabled"`
					}
					_ = json.Unmarshal(out, &res)
					if res.TalkModeEnabled {
						_ = notify.SendPriority("Dusker Talk-to-Agent (3x F9)", "Talk mode enabled. Launching Sarvam voice session.")
						launchInteractiveTerminal(absAgent, absCfg, "talk")
					} else {
						_ = notify.SendPriority("Dusker Talk-to-Agent (3x F9)", "Talk mode disabled.")
					}
				}
			}

		case now := <-schedTicker.C:
			syncStatusFromDB(absAgent, absCfg, &state)
			action := scheduler.EvaluateTick(state, now, cfg)
			switch action {
			case scheduler.ActionCollect:
				_, _ = runPythonAgent(absAgent, absCfg, "collect")
				state.LastCollect = now
			case scheduler.ActionMorningCheckin:
				state.LastMorningDate = now.Format("2006-01-02")
				state.LastCheckin = now
				_ = notify.SendPriority("Dusker Morning Plan", "Good morning! What 1-3 priorities do you want to accomplish today?")
				launchInteractiveTerminal(absAgent, absCfg, "checkin", "--mode", "morning", "--no-notify")
			case scheduler.ActionIntervalCheck:
				state.LastCheckin = now
				_ = notify.SendPriority("Dusker Check-In", "No update logged recently. Quick status check-in ready.")
				launchInteractiveTerminal(absAgent, absCfg, "checkin", "--mode", "interval", "--no-notify")
			case scheduler.ActionEveningCheckin:
				state.LastEveningDate = now.Format("2006-01-02")
				state.LastCheckin = now
				_ = notify.SendPriority("Dusker Evening Standup", "Ready for your end-of-day standup review.")
				launchInteractiveTerminal(absAgent, absCfg, "checkin", "--mode", "evening", "--no-notify")
			}
		}
	}
}
