# Water Meter Camera for Home Assistant

Point a cheap network camera at your water meter and get litres, flow and leak
warnings in Home Assistant. It follows the meter's fastest pointer in the video
and counts every turn. Everything runs inside Home Assistant, with no cloud, no
extra computer and no changes to the meter.

![The camera's view of a water meter, with a green ring and a mark that follow the turning pointer](docs/camera-view.gif)

You don't measure or mark anything in the picture. You open a tap during the
setup, and it finds the pointer by looking for what turns.

## What you need

- **A water meter with a pointer that turns when water runs.** Most mechanical
  meters have one. Meters with only number wheels or a digital display won't
  work.
- **A camera that sees the pointer clearly and stays put.** It should give at
  least 2 pictures a second, and more is better. An old network camera with
  MJPEG video works well.
- **Steady light**, or a camera with infrared night vision.
- Home Assistant 2026.10 or newer. Older ones have not been tried.

This is the camera above, a D-Link DCS-932L looking straight down at the meter.
Its infrared light is what makes the purple glow in the photo:

<img src="docs/camera-mount.jpg" width="360" alt="A small network camera held just above a water meter, looking down at its dial">

## Install

**HACS:** open the three-dot menu, choose *Custom repositories*, and add
`https://github.com/randriksen/ha-water-meter-camera` with the type
*Integration*. Download *Water Meter Camera* and restart Home Assistant.

**By hand:** copy `custom_components/water_meter_camera` to
`/config/custom_components/` and restart Home Assistant.

## Set up

1. Add the camera to Home Assistant. The
   [MJPEG IP Camera](https://www.home-assistant.io/integrations/mjpeg/)
   integration is best, because it gives real video. Other cameras are asked for
   one picture at a time, up to four times a second, and many are slower than that.
2. Go to **Settings > Devices & services > Add integration** and choose
   *Water Meter Camera*.
3. Choose the camera, and say how many litres one turn of the fastest pointer is:

   | Printed by the pointer | Litres for one turn |
   |---|---|
   | x0.0001 m³ | 1 |
   | x0.001 m³ | 10 |
   | x0.01 m³ | 100 |

   If you're not sure, fill a 10 litre bucket and count the turns.
4. Open a tap so that the pointer goes round once every 5 to 15 seconds, and
   press Submit. It watches for 40 seconds and then searches, which can take a
   minute or two on a small computer.
5. Check that the green ring is around the right pointer. You can type in what the
   meter shows now, so that Home Assistant shows the same number. This example is a
   drawn meter:

   ![A drawn meter with a green ring around the pointer that was found](docs/found.jpg)

Then fill a bucket with a known amount and compare. To see water in the Energy
dashboard, add **Used** under **Settings > Dashboards > Energy > Water**.

## What you get

| Entity | What it is |
|---|---|
| Used | Litres since it was set up. Never goes down. Use this in the Energy dashboard |
| Flow | Litres a minute, right now |
| Today, This month | Litres so far |
| Meter | The same number as on the meter, once you have typed it into **Reading** |
| Water running | On when water has run in the last minute |
| Pointer seen | Off when the camera or the light fails, so that water is not being counted |

Two automations are worth having. The names of your entities may differ.

```yaml
- alias: Water has been running for an hour
  triggers:
    - trigger: state
      entity_id: binary_sensor.water_meter_water_running
      to: "on"
      for: "01:00:00"
  actions:
    - action: notify.notify
      data:
        message: Check for an open tap, a running toilet or a leak.
- alias: Water is not being counted
  triggers:
    - trigger: state
      entity_id: binary_sensor.water_meter_pointer_seen
      to: "off"
      for: "02:00:00"
  actions:
    - action: notify.notify
      data:
        message: The camera can't see the water meter.
```

## What was the water used for?

This is off until you turn it on under **Configure > Settings**. It then keeps a
log of each use, and guesses whether it was the shower, a toilet, a tap, the
dishwasher or the washing machine.

- **You teach it.** The last ten uses each have a menu, *Recent use 1* to *10*. Say
  what one was, and it recognises the next one with about the same amount and flow.
  Toilets are easy, because they fill the same way every time.
- **It says Unknown when it isn't sure.**
- **Machines:** choose a sensor that shows when the dishwasher runs, and the power
  sensor of the washing machine's plug. Each wash then gets its litres, and similar
  washes are grouped into likely programs.
- **Two things at once** usually become one use.

### Think about who lives there

Water shows when people are at home, get up at night and shower. Tell everyone whose
water runs through your meter, and think about whether you need the log at all.

Unless you turn it off, the log forgets the time of day once a use is more than an
hour old and no longer among the last ten. That covers the log of uses only. Washes
keep their start time, and Home Assistant's own history of all the entities is
kept for as long as you have set in the
[recorder](https://www.home-assistant.io/integrations/recorder/).

## When something is wrong

- **Nothing was found:** get a sharper picture, turn off on-screen text near the
  pointer, move a lamp that reflects in the glass, and keep the flow steady.
- **The camera slips a little:** it follows along by itself. *Pointer seen* shows how
  far, as `camera_moved`. Fasten the camera if that number keeps growing.
- **The camera moved a lot:** choose **Configure > Learn the pointer again**. The count
  continues.
- **It loses the pointer when a lamp is on, or at night:** choose **Configure >
  Learn the pointer in another light** while the light is like that, with the tap
  open. It remembers up to four.
- **It counts too little at full flow:** the camera is too slow. The pointer must not
  move more than about half a turn between two pictures.
- **Water that runs while the camera or Home Assistant is off** is lost, apart
  from the last part of a turn. Correct the number with **Reading**.

Bug reports are welcome. Please download the diagnostics from the integration's
page and attach them. They hold no pictures, addresses or times. **Don't post a
picture of your meter without covering its serial number.**

## Status

New, and only used on one real meter so far: a Sensus seen by an infrared D-Link
camera. There, 10 litres in a bucket gave 10.06 turns with the first version of the
counter. The search for the pointer came later. It was checked against a recording
from that meter and nine made-up ones, including light and dark pointers, glare and
blur. Other real meters may show things nobody has thought of.

It does not read the number wheels.

## Similar projects

- [AI-on-the-edge-device](https://github.com/jomjol/AI-on-the-edge-device) reads
  the numbers and pointers with an ESP32 camera at the meter.
- [nohn/watermeter](https://github.com/nohn/watermeter) reads numbers and pointers
  from still pictures, as a web service.
- [ondras12345/water-meter](https://github.com/ondras12345/water-meter) uses an
  optical sensor on the meter instead of a camera.

## Developing

`reader.py`, `counter.py`, `uses.py` and `washes.py` hold the logic and know nothing
about Home Assistant. The tests draw made-up meters, so they need no camera.

```
uv venv --python 3.14
uv pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

The tests need Linux, macOS or WSL, because Home Assistant does.

## License

MIT. Not affiliated with Sensus, D-Link or any other maker.
