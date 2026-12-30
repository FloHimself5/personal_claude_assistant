# macOS tools the project uses outside `uv sync`.  Install: brew bundle   (docs/platforms.md has the full list)
# Python packages come from `uv sync`; the Claude Code CLI ships inside claude-agent-sdk.

# --- required --------------------------------------------------------------------------------
brew "uv"                 # Python + virtualenv + lock file
brew "git"                # clone/update, debugger worktrees, boot rollback
brew "ffmpeg"             # voice memos (mlx-whisper decodes with it), Opus spoken replies, README videos

# --- optional features -----------------------------------------------------------------------
brew "node"               # only for sub-agents whose MCP servers start with npx/node
brew "blueutil"           # Spotify morning playlist: connect Bluetooth speakers (spotify.speakers)
brew "switchaudio-osx"    # … and switch the Mac's audio output to the speaker
cask "tailscale"          # private HTTPS address for the phone app/dashboard (tailscale serve)

# --- development: Android app, screenshots, icons ---------------------------------------------
cask "android-studio"     # Android SDK (platform 37) + JDK 17 (bundled JBR) for android/
brew "webp"               # img2webp: README videos (scripts/screenshots/make_media.py)
cask "google-chrome"      # README pictures of the kiosk and the web pages
brew "gh"                 # GitHub CLI (releases, PRs)
