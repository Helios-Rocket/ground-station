# Stepper antenna tracker

The second Helios tracker: a Teensy MicroMod on the "Polaris" board, with two stepper axes.

| Axis | Drive | Position |
|---|---|---|
| Azimuth | stepper | relative quadrature encoder (600 lines, 40T on a 480T gear), zeroed by a limit switch |
| Elevation | stepper, two drivers | absolute potentiometer (0° and 180° = the readings in `ConstantsReal.h`) |

It speaks the ground station's tracker protocol (the same as the servo tracker): see
[HeliosInterface.h](include/HeliosInterface.h) and [docs/PROTOCOLS.md](../../docs/PROTOCOLS.md).
In the station, configure it like any other tracker (`type: tracker`, `codec: default`).

## Where it came from

[github.com/Helios-Rocket/groundstation-TrackerController](https://github.com/Helios-Rocket/groundstation-TrackerController),
commit `465bf72` ("launch code commit", IREC 2025). That is the last version for this hardware.
Upstream `main` since is an unfinished rewrite for other hardware (DC azimuth motor, AS5600
elevation encoder, all gains 0, no serial interface).

Changed here, on top of the launch code:

- **Serial interface**: [HeliosInterface.h](include/HeliosInterface.h) replaces `StreamInterface.h`.
  The old `S;P;az;el;E` protocol couldn't take a negative angle (`-` made the parser return
  −1). It sent a pose 100 times a second with no line breaks, and a command split across two USB
  reads was lost.
- **Homing**: azimuth homes on **ENABLE** if it hasn't yet, and again on **HOME**. Moves are refused
  until it has homed.
- **Link watchdog**: with no command for 5 s (`linkTimeoutMs`), it holds where it is. The station
  sends STATUS every second.
- **Live tuning**: `SET az.kp 0.3`, `GET el.ki`, `CONFIG`, `DEBUG AZ|EL|OFF`. Send them from the
  station's Debug panel to this tracker.
- **Azimuth limits**: `azimuthMinimumAngle`/`azimuthMaximumAngle`, −180…180 to start with. The
  launch code had none.
- **Removed**: the IMU (it was only read for the old `G;I` command), the subscale build, and debug
  scaffolding.
- **Kept as it was**: the motion controller, sensors, step generation and every tuning value. The
  azimuth sign also stays: positive pan is clockwise seen from above (`azimuthSign`).

## Build and upload

```bash
cd firmware/Stepper_Tracker
pio run -e real -t upload      # PlatformIO; or ~/.platformio/penv/bin/pio
```

## Bring-up and tuning

Have someone at the tracker with a hand on the power, then use the station's Debug panel (send to
this tracker):

1. `HELLO`. It answers `ID HELIOS-TRACKER stepper-1.0 1 stepper`. Then `STATUS`: check the elevation
   reading against an inclinometer at about 0°, 45° and 90°.
2. **Enable** in the Trackers panel. Azimuth drives toward its limit switch (state HOMING), sets its
   zero, then goes to pan 0. **Watch the direction and speed of this first move**, and disable if
   it goes the wrong way. If the axis is already sitting on the switch, nudge it off first: the zero
   is set when the switch closes, not while it stays closed.
3. Small steps with the sliders (they send AXES). `DEBUG EL` (or `AZ`) prints the controller's state,
   goal, error and command 10 times a second. Tune with `SET el.kp …` and so on, then `CONFIG`, and
   copy the values into `Constants/ConstantsReal.h`. They aren't saved on the tracker.
4. Set `azimuthMinimumAngle`/`azimuthMaximumAngle` inside the cable wrap.

Keys: `az.` or `el.` followed by `ff kp ki kd grav tol veltol vmax amax min max homing`.

### Things to know when tuning

- `setLoopTimeStep` computes `dt = 1 / 10000` (1/µs) instead of 0.01 s. So the integral term is 100×
  weaker than its `kI` suggests. The launch values were tuned with this, so it is left alone. If you
  fix it, divide `kI` by 100.
- Step rate = velocity ÷ (1.8° / `microStepResolution…`), with `40000` taken as microsteps per full step.
  Check it against the drivers' DIP switches. If they are set to 40000 pulses per revolution, every
  velocity and acceleration here is 200× faster at the motor than the units say. The tuned values
  already include whatever is true, but `homingVelocity` is the first thing to check.
- `tol` is 4°: within that, an axis counts as "there" and stops correcting. That's fine for an
  antenna's beam, but lower it if pointing looks sloppy.
- The elevation potentiometer is noted upstream as non-linear ("lookup table?"). Check the readings
  in step 1 before trusting high elevations.
- **DISABLE** lets the drivers go (coast). If the elevation isn't self-locking it can drop, so use
  **Stop** (hold) to freeze it.
