# Box state for sidecars

Sidecars such as the audio bridge (`audio-bridge/`) need to know which tag is on which box, including
right after they (re)start. MQTT events alone can't tell them: TeddyCloud doesn't retain them, so a client
that starts later has missed the last `TagValid`. Two interfaces solve this together, and both carry one
global sequence number.

## `GET /api/boxState`

Web API (same authentication as the other `/api/*` routes). Lists every known box:

```json
{
  "seq": 42,
  "boxes": [
    {
      "seq": 42,
      "box": "a0b1c2d3e4f5",
      "tag_uid": "E0040350130F8C3D",
      "tag_valid": true,
      "playback": true,
      "stream_active": false,
      "updated": 1764412345
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `seq` | Sequence number of the last state change, the same on every entry. |
| `box` | The box's certificate common name, as in the MQTT topics. |
| `tag_uid` | UID of the valid tag on the box (formatted like the `TagValid` topic), `""` if none. |
| `tag_valid` | A valid tag is on the box right now. |
| `playback` | The box reported playback start and no stop since. |
| `stream_active` | A server-side stream (web radio, live source) is being encoded for this box. |
| `updated` | Unix time of this box's last state change, `0` if none since startup. |

## `State` MQTT event

`<mqtt.topic>/box/<box>/State`, published on every change: tag placed, tag removed, playback started,
playback stopped. Its payload is one entry from above, as JSON. It has the same QoS as the other box
events and is not retained.

## Resync

1. Subscribe to `<mqtt.topic>/box/+/State` and `<mqtt.topic>/status`.
2. Fetch `/api/boxState` and apply it. Every box, listed or not, is now at the snapshot's `seq`.
3. Apply a `State` event only if its `seq` is greater than the last one applied **for that box**. MQTT does
   not order messages of different topics, so two boxes' events can arrive in either order.

The sequence number starts at 0 every time TeddyCloud starts. When `<mqtt.topic>/status` turns `online`,
drop the per-box sequence numbers and fetch a new snapshot, retrying until TeddyCloud's web server is up.
TeddyCloud drops box events when its MQTT send buffer is full, so it is worth refetching the snapshot
every few minutes as well.
