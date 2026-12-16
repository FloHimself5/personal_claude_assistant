# Speech recognition tuning

Where: `media.stt_*` in `config.yaml` (defaults in `config.example.yaml`); code in `media/transcribe.py`
(both engines) and `media/stt_text.py` (language check, name corrections).

- **Hotwords** (`stt_hotwords`, default `[Jarvis]`): faster-whisper gets them as `hotwords`; mlx-whisper has no
  hotwords, so they go into its `initial_prompt` together with `stt_prompt`. To teach it a new word (a name, a
  place), add it to `stt_hotwords` or write a short sentence with it into `stt_prompt`.
- **Language hint**: the kiosk sends `lang=de|en` with each voice upload; it reaches the engine as `language`.
  Phone and Discord voice memos carry no hint and are auto-detected.
- **VAD / beam** (`stt_vad`, `stt_beam_size`): faster-whisper only; silence is cut, which helps short clips.
  Options the installed faster-whisper does not know are not passed.
- **Corrections** (`stt_corrections`, misheard -> right): applied to every transcript, but only when the word
  opens the utterance or follows a greeting (hey, hi, hello, okay, hallo, moin ...). "Hey Java, lights off"
  becomes "Hey Jarvis, ..."; "I am learning Java" is never touched. Add a pair to catch another mishearing;
  `{}` turns it off.
