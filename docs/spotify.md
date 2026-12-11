# Spotify

Voice and chat control of Spotify: `music_play`, `music_control`, `music_now`, `music_save`,
`music_playlist_create`, `music_devices`, `music_stats`, the `/music` command and `/api/v1/music/*`.
Login uses the Authorization Code flow with PKCE, so there is no client secret. Listening data stays on this
machine; only what a turn needs goes to the model, and the assistant never reads your history unless you ask.

Playback control needs **Spotify Premium** (otherwise Spotify answers 403 `PREMIUM_REQUIRED`; `/doctor` checks it).

## Setup

1. Open <https://developer.spotify.com/dashboard> and create an app. Choose "Web API".
2. Add the redirect URI **exactly** as in `config.yaml`: `http://127.0.0.1:8787/spotify/callback`.
   Spotify requires a loopback **IP** (`127.0.0.1`), not `localhost`, and the port must be the dashboard's port
   (`dashboard.port`, default 8787). The callback is served by the dashboard on this machine.
3. In the app's User Management add your Spotify account (Development Mode only works for listed users, max 25).
4. Copy the Client ID into `config.yaml`:

   ```yaml
   spotify:
     enabled: true
     client_id: "<your client id>"
     redirect_uri: "http://127.0.0.1:8787/spotify/callback"
     default_device: "Kitchen Speaker"   # optional
     playlists: {focus: "Deep Focus Mix"}  # optional aliases (name, URI or link)
   ```

5. Restart the assistant, then send `/music login`, open the link in a browser **on the same computer** and
   approve. The refresh token is stored in `data/spotify_token.json` (mode 0600) and refreshed automatically.
   `/music logout` removes it.

## Use

`/music` (status), `/music play <query>`, `/music pause`, `/music next`, `/music devices`. Or just ask: "play my focus
playlist in the kitchen", "turn it down", "save this song", "make a playlist from my favourites".
A name is looked up in your playlists (and `spotify.playlists`) first, then in Spotify search.
Spotify needs an open player (the app or a Connect speaker) to play on; `music_devices` lists what is online.

## Morning music (optional)

```yaml
spotify:
  after_briefing: {playlist: "Morning Coffee", device: "Kitchen Speaker", volume: 30}
  french_days_playlist: "Chansons"   # used instead on French days (needs the learning feature)
```

Shortly after the morning briefing is posted, the playlist starts quietly (once per day).

## Phone as device

Spotify lists a phone in Connect only while its Spotify app is in the foreground, so "play on my phone" cannot rely
on the device list. The assistant remembers the phone once it has been seen (`data/spotify_devices.json`, name +
`Smartphone`), so `device: "phone"` / "Handy" / that name (or `default_device` set to it) always maps to it;
`music_devices` marks it "asleep — will be woken" while it is offline. Optionally set `spotify.phone_name`.

When the phone is not listed and the request came from the phone app:

1. The app gets an `open_app` device action for Spotify **with the Spotify URI** of what to play, so Spotify itself
   starts that playlist/track (no Connect needed). It runs at once when the app (or the assistant overlay) is on
   screen, otherwise a "Tap to open Spotify" notification appears.
2. The server polls the device list for ~8 s; when the phone shows up it also calls `play` on it via the Web API.

Tips on the phone: Spotify, Settings, Devices: enable **Spotify Connect in background**; Samsung, Settings, Apps,
Spotify, Battery: **Unrestricted**.

## Notes

- Scopes requested: playback state/control, currently playing, playlists (read/modify), library read/modify, top
  items, recently played, and `user-read-private` (only so `/doctor` can see the Premium plan).
- Spotify removed recommendations, audio features, related artists and featured playlists for new apps; none are used.
