# Simson for Home Assistant

Make and answer calls from Home Assistant, with video. Turn any camera,
microphone, speaker and TV in the house into a phone. Hear on your speakers who is
calling. Use every Simson phone, trunk, SIM and WhatsApp number in automations.

Home Assistant signs in to Simson directly. There is no add-on to install.

## Start here

Requires Home Assistant 2025.4 or newer.

1. In HACS add [`architechlabs/simson-haos`](https://github.com/architechlabs/simson-haos) as a custom repository (type: Integration), install **Simson** and restart Home Assistant.
2. Open **Settings → Devices & services → Add integration → Simson**, sign in and choose your location.
3. On a dashboard choose **Add card → Simson phone**.
4. On each phone, tablet or computer that should make calls, open the dashboard and tap **Set up this device**. Allow the microphone, camera and notifications when asked.

That is all. The device has its own extension and connects by itself whenever Home Assistant opens. Open Home Assistant over HTTPS: browsers only allow the microphone and camera on a secure address.

**Updating from 0.1?** An administrator signs in once more: **Settings → Devices & services → Simson**, then follow the sign-in request. Cards and extensions you already use keep working.

## Turn a room into a phone

Add the card **Simson room**. Give the room a name, then choose:

| | |
|---|---|
| **They see** | Any camera in Home Assistant, including RTSP cameras and door stations |
| **They hear** | The camera's microphone, another camera, or a SIP phone in the room |
| **You see** | This dashboard, or any TV or cast device |
| **You hear** | The TV, any speaker, or a SIP phone |

The card then shows one button that calls the person you chose. A room can also answer by itself, for everyone or only for the phones you pick. Home Assistant carries the call, so it goes on when the dashboard is closed.

TVs and speakers play a few seconds late. For a real conversation choose a SIP phone for sound, and use the TV for the picture. The picture on a dashboard, including one shown on a TV over HDMI, has hardly any delay.

### SOS button

[![Import the SOS blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Farchitechlabs%2Fsimson-haos%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsimson%2Fsos_room_call.yaml)

Choose a button or sensor, a room and who to call. The room calls them one after another until somebody answers.

Or build your own. Each choice below applies to this call only, and everything you leave out comes from the room:

```yaml
action: simson.start_room_call
data:
  room: Living room
  to: "+23051234567"
  camera: camera.hallway
  microphone: camera
  speaker: media_player.kitchen
  screen: media_player.living_room_tv
```

## Entities for automations

| Device | What it offers |
|---|---|
| **Your location** | Call state, who is calling, number to call, outgoing line, calling phone, ring time and delay, an optional call time limit (off unless you set it), buttons to call, to end calls and to clear stuck calls, call events |
| **Each phone** | Registered or not, idle, ringing or in a call, last caller, ringing events, do not disturb, whom it answers by itself and after how long, and buttons to call it, call it on loudspeaker and hang up |
| **Each trunk, SIM gateway and WhatsApp line** | Online, offline or available, its number and dial code, and the phones that may use it |
| **Each number** | The phones it rings and the line it calls out on |
| **Each room** | Its call, start, answer and end buttons, camera, microphone, speaker, screen, who to call, answer by itself, incoming video as a camera |

```yaml
action: simson.call_number
data:
  number: "+919876543210"
  line: WhatsApp Reception   # or a trunk or SIM gateway; leave out to choose automatically
```

To call someone on WhatsApp or a trunk and have a desk phone pick up by itself:

```yaml
action: simson.call_number
data:
  number: "+919876543210"
  line: WhatsApp Reception
  from_extension: "1201"
  answer_automatically: caller   # none, caller, called or both
  max_duration: 120              # hang up after two minutes
```

`answer_automatically` and `max_duration` also work with `simson.call` and
`simson.call_extension`. Home Assistant ends a timed call, so it has to keep running.

## How a phone answers

Each phone's device page has **Do not disturb**, **Answers by itself** (nobody,
everyone or outside callers), **Answer delay**, **Answer app calls by itself** and
**Allow auto answer requests**. For particular phones or lines use one action:

```yaml
action: simson.set_answering
data:
  phone: "1201"
  ring_from: ["1202", "outside"]   # anyone, outside, nobody, extensions or line names
  answer_from: ["1202"]            # answer these by itself
  delay: 2
```

Whatever you leave out stays as it is. Simson applies these rules, so they work when
Home Assistant is off. Answering by itself, and on the loudspeaker, needs a phone that
supports it; look for auto answer or intercom in the phone's own settings and try it once.

## Say who is calling

Open **Settings → Devices & services → Simson → Add announcement**. Choose the
speakers and when to speak: when a phone rings, when someone answers, when a phone
answers by itself, when nobody answers or when the call ends. Under **More choices**
you can limit it to certain phones or callers, set the volume, play a sound first,
repeat while it rings, keep quiet at night or add your own condition.

The message is a template:

| Word | Meaning |
|---|---|
| `caller` | Your name for the number, else the name sent with the call, else the number |
| `caller_name`, `caller_number`, `caller_number_spoken` | The parts on their own; the spoken one is read digit by digit |
| `caller_type` | `phone`, `line` (from outside) or `app` |
| `phone`, `phone_extension`, `phones` | The phone that rings, or all of them |
| `line`, `line_number` | The number or line the call came in on |
| `auto_answer`, `event` | Whether it answers by itself, and what happened |

```jinja
{% if caller_type == 'line' %}Outside call from {{ caller }} on {{ line }}{% else %}{{ caller }} is calling {{ phones }}{% endif %}
```

To name numbers, open the Simson options and add one per line under **Names for
numbers**, such as `9812345678 = Grandma`.

To speak something right now, from any automation:

```yaml
action: simson.announce
data:
  speakers: media_player.kitchen
  message: Dinner is ready
  volume: 50
```

## Trigger on a ringing phone

Every phone has a **Ringing** event entity. The `simson_phone_event` bus event fires
for all of them, including calls from trunks, gateways and WhatsApp:

```yaml
trigger:
  - platform: event
    event_type: simson_phone_event
    event_data: {event: ringing, phone_extension: "1201", caller_type: line}
action:
  - service: light.turn_on
    target: {entity_id: light.desk}
    data: {flash: short}
```

It carries `caller_name`, `caller_number`, `caller_type`, `calling_extension`,
`line_name`, `line_number`, `phone_name`, `phone_extension`, `auto_answer` and `call_id`.

## Act on a call

Every action works from any automation or script. Where `phone` is optional, leave
it out and Home Assistant picks the phone that is ringing; when more than one could
be meant it asks you to say which.

| Action | What it does |
|---|---|
| `simson.answer_call` | The ringing phone picks up by itself |
| `simson.decline_call` | Ends the ringing call for the caller |
| `simson.silence_phone` | Stops one phone ringing, the others go on |
| `simson.move_call` | Sends a caller who is still waiting to another phone or person |
| `simson.hold_phone`, `simson.resume_phone` | Holds and resumes the call on a phone |
| `simson.send_digits` | Presses keys during a call |
| `simson.open_door` | Sends a door phone its open code |
| `simson.say` | Phones pick up and speak your message |
| `simson.call_user` | Calls a person on their own phone or tablet |
| `simson.release_phone`, `simson.clear_stuck_calls` | Ends everything on a phone, a line or the whole location |
| `simson.configure_room`, `simson.remove_room`, `simson.get_rooms` | Manage rooms (administrators) |
| `simson.set_user_notification`, `simson.test_user_notification` | Which of a person's devices are told about calls |

```yaml
# Someone rings the gate while the TV is on: move them to the living room phone.
action: simson.move_call
data:
  to: "1202"
  answer_automatically: true
```

```yaml
action: simson.say
data:
  to: ["1201", person.alex]
  message: "Dinner is ready, {{ states('sensor.who_cooked') }} made it"
```

A moved call has to be one that is still ringing; a call already in conversation
stays where it is. A message is spoken by the Simson voice service, so it needs no
speaker or text-to-speech in Home Assistant.

**Phones** get **Answer**, **Decline** and **Say a message** on their device page.
**Silence**, **Hold** and **Resume** are there too; enable them if you want them.
**People** with a Simson device get a **Call** button and a phone status.

### Door phones

Tell Home Assistant which phone is at the door, once:

```yaml
action: simson.set_door_phone
data:
  phone: "1300"
  camera: camera.gate
  open_code: "9#"
```

It then has an **Open door** button during calls, and its ringing events carry
`door_phone` and `camera_entity`.

### Ready-made automations

In **Settings → Automations → Blueprints → Import blueprint**, paste the address of a file in
[`blueprints/automation/simson`](blueprints/automation/simson): call someone when a
sensor trips, ring a phone when your door camera opens an address on your network,
show the door on a TV when it rings, or run your own actions when a
room's call starts and ends.

## If something does not work

- **No picture for one person.** During the call open **More → Connection details** on their card. It shows whether video arrives and how the device is connected. Networks that block direct connections need the Simson media relay.
- **"Sign in again".** The connection was made before a new permission existed. An administrator approves it once.
- **"No free line".** Remove a device you no longer use.
- **Configuration error on a card from Simson V1.** Remove the old `/simson/www/simson-card.js` entry under **Settings → Dashboards → Resources**.

The rest of this page is for administrators and developers.

## Use an existing extension

1. Choose a dedicated SIP extension at the connected location. The card defaults to **100**. Set **Home Assistant phone extension** in the Simson integration options to use a different enabled extension. Use a distinct extension for each screen that should ring independently.
2. Enable H.264 for that extension and the video door station if they should exchange SIP video. The location's media runtime needs its secure SIP WebSocket listener enabled.
3. Open Home Assistant over HTTPS and add **Simson phone**. Choose **Use an existing extension instead**. Enter this device's **SIP extension** and its existing **SIP password**, then choose **Connect**. Use a different extension for each device that should stay connected. The card saves the extension for this Home Assistant account and location in this browser. Use **Change extension** on the card to switch lines. On a trusted device, select **Remember on this browser** to save the password in encrypted browser storage and reconnect after reopening the dashboard. Use **Disconnect and forget** to remove the saved password.
4. Dial the extension shown on the card from a SIP phone at the location to reach the connected screen. From the card, dial an extension or routing code. For an outside number, select the assigned outbound route. For gateway routes, include the browser extension in the route's permitted callers in Simson.

The managed phone uses Cloudflare STUN on UDP port 3478 to discover a public address for browser media. Call signaling and audio go directly to the Simson voice service. A restricted network may require the optional TURN relay.

The card renews its registration and reconnects after network interruptions. Once connected, the phone stays available across Home Assistant dashboards in that tab and shows incoming calls in a popup when the call controls are off screen. Only one tab in the same browser profile can hold the line at a time where Web Locks are available. Select **Use this tab** to move an idle line. Some browsers require **Turn on ringing sound** after the dashboard reopens.

### Call people and receive mobile alerts

Link the same location in the [Simson V2 companion integration](browser-sip/INSTALL.md). Assign each person an enabled SIP extension and their own registered Companion device in the location’s Home Assistant notification settings. Use a dashboard path with that person’s assigned line. The caller needs their own assigned line to open **People**. Each contact shows the extension, an audio action, and a video action when both endpoint profiles support H.264.

For mobile alerts while the browser or app is closed, enable browser pickup for that endpoint on the Simson voice runtime. Simson keeps the incoming call ringing while the Companion notification opens the call controls. Assign the line to the same Home Assistant account that registered the device in the Companion app, and allow Home Assistant notifications in the device settings. Android has a dedicated incoming-call channel with a persistent alert while the call is ringing. iPhone and iPad use Time Sensitive Companion alerts with sound. The browser restores its secure connection when the call controls open and uses the device’s microphone and camera during the call.

The companion exposes a **Call [person]** button for users with one mapped extension and `simson_v2.call_user` for scripts, including an explicit destination extension when a person has multiple lines. Buttons ring via the configured calling phone. People in the browser card dial directly from that card.

For transfers on calls started from the card, enter the location’s configured **Transfer shortcode** in Simson’s integration options. The request uses the current SIP call’s keypad signaling. Simson’s configured phone-group policy determines which source and destination extensions may transfer. A card can also use `browser.transfer_code` in its manual profile.

**Video call** can receive H.264 directly from a SIP video door station with the local camera off. RTSP is only needed if you separately want to embed an RTSP-derived camera entity. A secure browser session, compatible H.264 offer, and usable media path are required.
The card remembers **Send my camera on video calls** for the signed-in user, browser, and line. During a call, the microphone mute and speaker mute controls operate independently. The camera can be turned off or on when the call negotiated video.

The dialer, phone controls, and call video cards share the same browser extension in one tab. Use `custom:simson-dialer-card`, `custom:simson-phone-controls-card`, and `custom:simson-video-card` to lay them out independently. With several linked locations, select a location or set the same `config_entry_id` on the cards that should share a session. Saved `custom:simson-relay-card` entries now open the browser phone too. Set `mode: relay` on a card to keep the physical-phone relay.

Use a manual profile for a custom listener or contact list.

```yaml
type: custom:simson-browser-phone-card
browser:
  realm: office.sip.example.net
  websocket: wss://office.sip.example.net:7443
  extension: "100"
  outbound_routes:
    - {name: Office gateway, prefix: "*809"}
    - {name: WhatsApp Business, prefix: "*833"}
  keep_connected: true
  contacts:
    - {name: Front door, extension: "202", video: true}
    - {name: Reception group, extension: "*81", mode: route}
```

Use the actual dial codes configured in Simson for your extension. The media server enforces routing, caller permissions and allowed
numbers. Install the optional [Simson V2 component](browser-sip/INSTALL.md)
for Companion notifications and site entities. Its phone assignment is under
**Settings → Devices & services → Simson V2 → Configure**.

## Services

```yaml
action: simson.call
data:
  from_extension: "1201"
  to_extension: "1202"
```

That action rings the source handset and connects it to the destination.
`simson.get_targets` lists extensions, groups, saved presets and outbound dial codes with their permitted source extensions.
Per-extension registration sensors expose the device and node IDs, supported codecs, video capability and last observation time.
Location sensors also expose registered extension count, outbound route count, and workspace call totals and duration.
Custom frontend cards can subscribe to the `simson:browser_call` window event.
It provides the extension, site ID, connection state, call phase, peer, caller label, camera, microphone mute, and speaker mute.
Lines made with **Set up this device** or for a room are managed here. All other extensions are managed in the Simson portal.

## Permissions

The connection shows these scopes on the consent screen:

| Scope | Lets Home Assistant |
|---|---|
| `workspace.read` | See locations, phones and who is online |
| `calls.read` | Read call history and active calls |
| `calls.control` | Start, answer, decline, move and end calls, speak messages, and set how phones answer |
| `automations.run` | List and run saved call presets |
| `events.read` | Receive live call events, including which phones ring and who is calling |
| `phones.connect` | Give this home's devices and rooms their own extension |

Home Assistant acts as you: it can never do more than your Simson role allows.

## Build your own call controls

For a custom card running in the signed-in user’s dashboard, call from the connected browser line. If several lines are connected, include `site_id` and `extension` to select one.

```js
const state = await window.simson.browser("state");
await window.simson.browser("dial", { destination: "102", video: true });
await window.simson.browser("dial", { destination: "9876543210", mode: "outside", prefix: "*833" });
window.addEventListener("simson:browser_call", ({ detail }) => renderMyCard(detail));
```

Call controls expose `answer`, `decline`, `hangup`, `mute`, `speaker`, `camera`, and `dtmf` with a `tone` such as `"5"`. Use `answer` with `{ camera: true }` to answer and share video. Use the Home Assistant service actions below for automations that run without an open dashboard.

A small runtime loaded on Home Assistant pages lets scripts and custom dashboards start handset relay calls and observe the calls started by that page. The browser phone has a separate SIP session and reports its state through the `simson:browser_call` event.

```js
window.simson.call("1201", "1202");                 // place a call
window.simson.call("1201", "1202", { video: true }); // video call
window.simson.hangup(callId);
window.simson.on("incoming", (call) => console.log(call));  // also: answered, ended, missed
window.simson.configure({ overlay: false });        // hide the built-in overlay, keep the events
window.simson.mount(element);                       // render the live-call view anywhere
window.simson.registerTransport(myTransport);       // plug in browser audio and video
```

Relay call updates are DOM events on `window` (`simson:incoming`, `simson:answered`,
`simson:ended`, `simson:missed`, `simson:media`). Home Assistant automations can
use the separate workspace-wide `simson_call_event` bus event.

**Microphone and camera.** When a call is placed through a transport that uses the
browser for audio, the browser asks for the microphone (and the camera for a video
call) at the same moment the call is placed, in parallel with setting it up. Nothing
waits for the connection first. The default transport rings the two phones and
connects them, so it needs no browser audio and asks for nothing.

**Cards.** `simson-card` (everything), `simson-dialer-card`, `simson-phones-card`,
`simson-live-call-card`, `simson-history-card`, `simson-browser-phone-card` and `simson-room-card`. Each can be placed alone.

## Development

```
python -m pytest
```

The API client, the one-time credential decryption (tested against a credential
sealed by the Simson server) and the call-event logic are independent of Home
Assistant and covered by tests. The card is checked in a real browser.

## Live events

Incoming, answered, ended and missed calls arrive the moment they happen over a
private event stream, not on the next refresh. Each one fires the `simson_call_event`
bus event and the **Calls** event entity, now with who is calling:

```yaml
trigger:
  - platform: event
    event_type: simson_call_event
    event_data: {event: incoming}
action:
  - service: notify.notify
    data:
      message: "{{ trigger.event.data.caller_name or 'Someone' }} is calling {{ trigger.event.data.callee_name or 'a phone' }}"
```

`caller_*` and `callee_*` are filled for calls started from Simson. Calls that
come from outside carry `null` for both; use `simson_phone_event` to learn who is
calling. When the stream drops, the integration
reconnects and requests available events after its last cursor. Normal refreshing
continues to check call state while the stream is unavailable. Connections
made before this feature need **Reconfigure / sign in again** once to grant
the new "live call events" permission.

## Background call alerts

Open **Background call alerts** on the phone card to check the site listener and see which of your Companion devices are selected for this extension. The integration stays connected independently of the dashboard. Check the phone’s notification permission and sound settings as well. Open to answer takes you to the mapped dashboard. Silence clears the alert on the assigned devices without rejecting the call. Audio and camera access require an active client.

## Room studio and room screen

Use the combined release with both components. In Simson enable browser pickup and map an extension to a Home Assistant user under **Integrations → Home Assistant → Call notifications**. Allow notifications and sounds on each Companion device. The HA host listens for events while the dashboard is closed. A persistent Android alert can be silenced or opened to answer. iOS delivery depends on system notification and Focus settings. A browser session is still required for audio and video.

1. As a Home Assistant administrator add **Simson room studio** to a dashboard and select a mapped line. Select the device nodes and drag them to arrange the diagram.
2. Choose the outgoing camera from Home Assistant camera entities with WebRTC support. Configure RTSP credentials in the camera integration. Camera audio requires an audio track. Enable video on the mapped line.
3. Choose the microphone and speaker independently. For SIP audio, choose a different enabled phone. The room rings it on a second call when you choose **Answer in room**. Its hangup ends the room call. When both roles use SIP, select the same phone to share one leg or choose a separate speaker phone. A split setup needs capacity for two additional calls.
4. For TV video or audio, select a Google Cast media player, an authorized HA screen account and a dashboard and view path. Copy the generated screen card configuration to that view. The screen and answering device need peer connectivity and WebRTC. Allow playback if prompted. No TURN relay is configured on the display hop.
5. Under Actions, select scripts, automations or configured Home Assistant REST commands for ringing, answered, ended and missed. These run independently of room pickup. Only connect actions safe for incoming callers to trigger. Scripts and REST commands receive call_id, site_id, endpoint_id, extension and state. Select a Simson route directly by its installed automation key name. Each route runs at most once a minute per location. Insert waits totaling up to 30 seconds. A change in call state or mapping cancels remaining steps. The integration starts these actions in order, without waiting for spawned scripts to finish. Keep secrets out of cards. The same step on an endpoint and phase has a five second cooldown. Replay events do not launch actions.
6. Check setup, save and confirm. On the assigned browser choose **Answer in room**. Standard Answer keeps media on the browser. A functional test is needed to verify codecs, speaker feedback and Cast support.

Room settings live in the HA config entry, keyed by endpoint. Reassigning to a different user clears the saved room. Restore the same registry and account mappings when restoring HA backups. Active calls and signaling do not survive a restart.
