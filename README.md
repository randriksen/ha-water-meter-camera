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
5. Check that the green ring is around the right pointer. This example is a
   drawn meter:

   ![A drawn meter with a green ring around the pointer that was found](docs/found.jpg)
6. Type what the number wheels show, with the zeros in front. It looks for them in
   the picture and puts a green frame around each one it can read. This is
   optional, and can also be done later. See [Time offline](#time-offline).

Then fill a bucket with a known amount and compare. To see water in the Energy
dashboard, add **Used** under **Settings > Dashboards > Energy > Water**.

## What you get

| Entity | What it is |
|---|---|
| Used | Litres since it was set up. Never goes down. Use this in the Energy dashboard |
| Flow | Litres a minute, right now |
| Today, This month | Litres so far |
| Meter | The same number as on the meter, once you have typed it during the setup or into **Reading** |
| Water running | On when water has run in the last minute |
| Possible leak | On when the water shows signs of a [leak](#leaks) |
| Pointer seen | Off when the camera or the light fails, so that water is not being counted |

Two automations are worth having. The names of your entities may differ.

```yaml
- alias: Possible water leak
  triggers:
    - trigger: state
      entity_id: binary_sensor.water_meter_possible_leak
      to: "on"
  actions:
    - action: notify.notify
      data:
        message: >
          Possible water leak, about
          {{ state_attr('binary_sensor.water_meter_possible_leak', 'litres_an_hour') }} litres an hour.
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

## Leaks

**Possible leak** turns on when it sees one of these. The attribute `signs` tells
which, and `litres_an_hour` about how much.

| Sign | What it means | How long it takes |
|---|---|---|
| `never_still` | There has not been one hour without water in a whole day. A dripping tap, or a pipe | A day |
| `runs_long` | Water has run without a break. An open tap, or a burst pipe | 2 hours |
| `refills` | The same small amount again and again. Mostly a toilet that doesn't hold its water | 8 refills, often about an hour |

- It only looks at the water, so it can be wrong in both directions. A machine or
  garden watering without a [sensor](#appliances-and-other-things-with-a-sensor) can
  look like a leak, and a small one can hide in a house where water runs all night.
- The slowest leak it can see is about a tenth of a turn of the pointer an hour.
- It starts over after a restart, so `never_still` needs a whole day after that.
- **Don't trust it to stop water damage.** Use proper leak sensors for that.

## Time offline

The pointer can't tell how many times it went round while the camera or Home
Assistant was off. The number wheels can. If they can be read, it compares them with
its own count when it is back, and adds the water that was missed to **Used**,
**Today** and **This month**.

- **At first it is right to the last wheel it can read.** With whole cubic metres
  only, it adds what must have run at the very least. The rest comes the next time
  that wheel turns, and then it is right to within a few litres. On meters where the
  last wheel turns slowly, it can be some tens of litres off.
- **It reads the wheels that it can.** Glare on some of them is fine, but the more of
  the last ones it can read, the better.
- **Wheels that are hidden now can be used later.** Type a `?` for each of the last ones
  the camera can't see. When the glare is gone, it starts to use such a wheel after it has shown
  the right number three times. It stops again if the wheel stays hidden while half a turn
  to the next number runs. `wheels_read` on
  *Meter* shows which ones it reads, as in `xxxxx---`. A wheel for single litres
  turns all the time, and is only used if it could be read from the start.
- **Red wheels can be hard to read in the dark.** Red often looks pale in infrared light, so the
  white numbers disappear. A lamp may help.
- **It learns how the numbers look on your meter.** A number it has not seen there yet
  can be hard to tell from others. Then it adds the least it can be.
- **It doesn't add more than can have run** in that time, 5 m³ an hour, so one
  misread number after a short break does little harm.
- All the missed water is added to the hour and day when it comes back, and it is not in
  the log of uses. *Meter* shows when and how much, as `corrected_at` and
  `corrected_litres`.

Turn it on or off under **Configure > Read the number wheels**. Do this again if you
have learned the pointer again after the camera was moved.

## What was the water used for?

This is off until you turn it on under **Configure > Settings**. It then keeps a
log of each use, and guesses whether it was the shower, a tap, one of the places
you have named, or one of your appliances.

- **You teach it.** The last ten uses each have a menu, *Recent use 1* to *10*. Say
  what one was, and it recognises the next one with about the same amount and flow.
  Toilets are easy, because they fill the same way every time.
- **It says Unknown when it isn't sure.**
- **Name your own places,** such as each toilet, a bath or a hot tub.
- **Add anything that uses water and has a sensor,** as many as you like. See below.
- **Two things at once** usually become one use. While a garden valve is open, all
  the water counts as the garden's.

### Appliances and other things with a sensor

Choose one sensor for each, and give it a name. It gets its own total.

| Sensor | Such as | How it is used |
|---|---|---|
| Litres or m³ it has used | A water softener, a garden computer, a second water meter | Compared with the meter, so there is little to guess |
| Flow | A smart shower or valve | Water that runs while the flow is above zero belongs to it |
| A valve | Garden watering, such as GARDENA smart | Water that runs while it is open belongs to it. The log is cut when it opens and closes, so a shower just before is kept apart |
| Power | The plug of a dishwasher or washing machine | Water that runs while it is on probably belongs to it. Each run also gets its litres, and similar runs are grouped into likely programs |
| On or running | A machine that is in Home Assistant already | Water that runs while it is on probably belongs to it |

A sensor that only tells its litres when the whole program is done comes too late
for this. Choose one that shows when the machine runs instead.

### Think about who lives there

Water shows when people are at home, get up at night and shower. Tell everyone whose
water runs through your meter, and think about whether you need the log at all.

Unless you turn it off, the log forgets the time of day once a use is more than an
hour old and no longer among the last ten. That covers the log of uses only. Runs
of appliances keep their start time, and Home Assistant's own history of all the entities is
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
- **Water that runs while the camera or Home Assistant is off** is only added when
  the [number wheels](#time-offline) can be read. Otherwise, correct the number with
  **Reading**.

## Security and privacy

- It only talks to the camera you choose, and sends nothing anywhere else.
- For an MJPEG camera it uses the address and password you gave Home Assistant. It
  doesn't copy or log them. Old cameras often send the password unprotected, so
  keep the camera on your own network and give it a password you use nowhere else.
- Pictures are only used in memory. What it saves is how the pointer and the numbers
  look, the count, and the log if you turn it on.

Found a security problem? Please report it under **Security > Report a vulnerability**
on GitHub, not as an issue.

Bug reports are welcome. Please download the diagnostics from the integration's
page and attach them. They hold no pictures, addresses or times. **Don't post a
picture of your meter without covering its serial number.**

## Status

New, and only used on one real meter so far: a Sensus seen by an infrared D-Link
camera. There, 10 litres in a bucket gave 10.06 turns with the first version of the
counter. The search for the pointer came later. It was checked against a recording
from that meter and nine made-up ones, including light and dark pointers, glare and
blur. Other real meters may show things nobody has thought of.

The reading of the number wheels is newer still. On pictures from that meter it found
and read all five wheels. The last one took more than 100 litres to turn to the next
number, and replayed pictures of one such turn are read right. Time offline has only been
tested on made-up meters.

## Similar projects

- [AI-on-the-edge-device](https://github.com/jomjol/AI-on-the-edge-device) reads
  the numbers and pointers with an ESP32 camera at the meter.
- [nohn/watermeter](https://github.com/nohn/watermeter) reads numbers and pointers
  from still pictures, as a web service.
- [ondras12345/water-meter](https://github.com/ondras12345/water-meter) uses an
  optical sensor on the meter instead of a camera.

## Developing

`reader.py`, `wheels.py`, `reading.py`, `counter.py`, `leaks.py`,
`uses.py` and `runs.py` hold the logic and know nothing
about Home Assistant. The tests draw made-up meters, so they need no camera.

```
uv venv --python 3.14
uv pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

The tests need Linux, macOS or WSL, because Home Assistant does.

## License

MIT. Not affiliated with Sensus, D-Link or any other maker.
