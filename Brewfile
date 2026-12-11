# macOS tools the project uses outside `uv sync`.  Install: brew bundle   (docs/platforms.md has the full list)
# Python packages come from `uv sync`; the Claude Code CLI ships inside claude-agent-sdk.

# --- required --------------------------------------------------------------------------------
brew "uv"                 # Python + virtualenv + lock file
brew "git"                # clone/update, debugger worktrees, boot rollback
brew "ffmpeg"             # voice memos (mlx-whisper decodes with it), Opus spoken replies, demo GIF

# --- optional features -----------------------------------------------------------------------
brew "node"               # only for sub-agents whose MCP servers start with npx/node
brew "blueutil"           # Spotify morning playlist: connect Bluetooth speakers (spotify.speakers)
brew "switchaudio-osx"    # … and switch the Mac's audio output to the speaker
cask "tailscale"          # private HTTPS address for the phone app/dashboard (tailscale serve)

# --- development: Android app, screenshots, icons ---------------------------------------------
cask "android-studio"     # Android SDK (platform 37) + JDK 17 (bundled JBR) for android/
tap "mobile-dev-inc/tap"
brew "mobile-dev-inc/tap/maestro"   # UI flows for scripts/screenshots
brew "gifski"             # demo GIF
brew "oxipng"             # PNG optimisation
brew "pngquant"           # PNG optimisation (large files)
brew "imagemagick"        # ad-hoc image work on screenshots
brew "gh"                 # GitHub CLI (releases, PRs)
