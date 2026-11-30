# Ideas and open points

## Sources

- **Google Cast receiver**: show up as a Cast target in phone apps, like the AirPlay and Spotify Connect
  speakers. Open question: apps such as Spotify and YouTube only cast to devices with Google's device
  certificates. An open-source receiver may only work for apps that send plain media URLs, or through
  Music Assistant, which can cast itself.
- **AirPlay 2**: grouping speakers from the phone and lower protocol delay. Needs shairport-sync 4.x built
  with AirPlay 2 support and nqptp.
- **Music Assistant content per figure**: like Spotify URL streams, but naming a Music Assistant item
  (`/ma/<kind>/<id>.wav`), which covers local files and radio too. Needs a Music Assistant API token.

## Control

- **Skipping AirPlay by knocking**: needs the DACP remote-control browser that the Avahi stub declines.
- **Stopping a muted source**: when a newer source takes over, actually pause the old one (e.g. Music
  Assistant) instead of only muting it.
- **Resuming Spotify URL figures where they stopped**, also after another figure played.
- **URL player login**: take the login from an already logged-in Spotify speaker of the bridge
  automatically instead of asking for a pairing code (was done by hand once).

## TeddyCloud and the box

- **"Download interrupted" on the box**: give live streams more lead (`ffmpeg_stream_buffer_ms`) or tune
  the low-latency profile; measure the box's real buffer need.
- **Latency measurements on a real box** (spec 8.1, t0–t5), see `docs/audio-bridge/measurements.md`.
- **Report upstream bugs**: double free in `toniefile_create`'s append path, the box registration stall
  while MQTT is connected (`mqtt_get_box`), the `rand_init` race on simultaneous first TLS handshakes.

## Housekeeping

- Cosmetic tracebacks at shutdown (subprocess transports and an mDNS task after the event loop closed).
