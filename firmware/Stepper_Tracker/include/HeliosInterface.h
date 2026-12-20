#pragma once
/*
The Helios ground station's tracker protocol (docs/PROTOCOLS.md, "Antenna tracker"), the same
one the servo tracker (firmware/Antenna_Tracker) speaks, so the station drives either.
USB serial, one ASCII command per line (\n or \r), answers one per line.

  HELLO              -> ID HELIOS-TRACKER <version> 1 <name>
  ENABLE / DISABLE   motors on (homes azimuth first if needed) / off (coast)   -> ACK
  AXES <pan> <tilt>  axis angles in degrees: pan from the azimuth zero, tilt = elevation
  POINT <az> <el>    the same, az wrapped to -180..180 (north is the station's job)
  JOG <dpan> <dtilt> move the targets by this much
  HOME               find the azimuth limit switch again, then go to 0, 0      -> ACK
  STOP               hold where it is now                                      -> ACK
  STATUS             -> POS now
  RESET              reboot                                                    -> ACK
  SET <key> <value> / GET <key> / CONFIG    live tuning (not saved: copy CONFIG's
                     output into Constants/ConstantsReal.h)                    -> CFG key value
  DEBUG AZ|EL|OFF    controller debug lines ("# ...") every 100 ms, for tuning

  POS <pan> <tilt> <state> <target pan> <target tilt>   every 100 ms and after each command
      state: disabled, homing, moving, idle, limit (last target was clamped), nolink
  ERR <text>         refused

The station sends STATUS every second; with no command for LINK_TIMEOUT_MS the tracker holds
where it is (state nolink) until the next one. It holds rather than letting go, so the
elevation doesn't drop.
*/

#include <Arduino.h>

#include "AxisController.h"
#include "Sensor.h"

#define HELIOS_FIRMWARE "stepper-1.0"

// Everything SET can change at run time, per axis.
struct AxisTuning
{
    float ff, kp, ki, kd, grav;   // feedforward, PID, gravity feedforward
    float tol, veltol;            // acceptable position (deg) and velocity (deg/s) error
    float vmax, amax;             // output deg/s, deg/s^2
    float minAngle, maxAngle;     // limits, degrees
    float gearRatio;
    float homingVel;
};

inline void applyTuning(AxisController &c, const AxisTuning &t)
{
    c.setPhysicalLimits(t.vmax, t.amax, t.gearRatio);
    c.setTuningParameters(t.ff, t.kp, t.ki, t.kd, t.grav, t.tol, t.veltol, t.homingVel);
    c.setLimits(t.minAngle, t.maxAngle);
}

class HeliosInterface
{
public:
    HeliosInterface(Stream *io, const char *name, Sensor *azSensor, Sensor *elSensor,
                    AxisController *az, AxisController *el, AxisTuning *azT, AxisTuning *elT,
                    uint32_t linkTimeoutMs, float azSign)
        : io(io), name(name), azS(azSensor), elS(elSensor), az(az), el(el), azT(azT), elT(elT),
          linkTimeout(linkTimeoutMs), azSign(azSign) {}

    // call every 10 ms
    void poll()
    {
        while (io->available() > 0)
        {
            char c = io->read();
            if (c == '\n' || c == '\r')
            {
                if (len > 0)
                {
                    buf[len] = 0;
                    lastRx = millis();
                    linkLost = false;
                    handle(buf);
                    len = 0;
                }
            }
            else if (len < sizeof(buf) - 1)
                buf[len++] = c;
            else
                len = 0; // overlong garbage: drop it
        }

        uint32_t now = millis();
        if (enabled && linkTimeout > 0 && !linkLost && now - lastRx > linkTimeout)
        {
            linkLost = true;
            hold();
        }
        if (now - lastPos >= 100)
        {
            lastPos = now;
            sendPos();
            if (debugAxis)
            {
                io->print("# ");
                (debugAxis == 1 ? az : el)->debugPrint(io);
            }
        }
    }

private:
    Stream *io;
    const char *name;
    Sensor *azS, *elS;
    AxisController *az, *el;
    AxisTuning *azT, *elT;
    uint32_t linkTimeout;
    float azSign; // pan over USB = azSign * the axis's own angle

    char buf[96];
    size_t len = 0;
    bool enabled = false, limited = false, linkLost = false;
    uint32_t lastRx = 0, lastPos = 0;
    uint8_t debugAxis = 0; // 0 off, 1 azimuth, 2 elevation

    static float wrap180(float a)
    {
        a = fmodf(a + 180.0f, 360.0f);
        return (a < 0 ? a + 360.0f : a) - 180.0f;
    }

    bool homing() { return !azS->isZeroed() || az->getState() == State::homing; }

    const char *stateName()
    {
        if (!enabled) return "disabled";
        if (linkLost) return "nolink";
        if (homing()) return "homing";
        State a = az->getState(), e = el->getState();
        if (a == State::running || a == State::stopping || e == State::running || e == State::stopping)
            return "moving";
        return limited ? "limit" : "idle";
    }

    void sendPos()
    {
        io->printf("POS %.2f %.2f %s %.2f %.2f\n", azSign * azS->getDistFrom0(), elS->getDistFrom0(),
                   stateName(), azSign * az->getGoal(), el->getGoal());
    }

    void ack(const char *cmd) { io->printf("ACK %s\n", cmd); }
    void err(const char *text) { io->printf("ERR %s\n", text); }

    void home()
    {
        az->setTarget(0.0f);  // where to go once the switch has set the zero
        az->homeController(); // drive toward the limit switch
        limited = el->setTarget(0.0f);
    }

    void hold()
    {
        if (!homing()) az->setTarget(azS->getDistFrom0());
        el->setTarget(elS->getDistFrom0());
    }

    void move(float pan, float tilt)
    {
        bool a = az->setTarget(azSign * pan);
        bool e = el->setTarget(tilt);
        limited = a || e;
    }

    // --------------------------------------------------------------- tuning keys
    float *key(const char *k)
    {
        AxisTuning *t = nullptr;
        if (!strncasecmp(k, "az.", 3)) t = azT;
        else if (!strncasecmp(k, "el.", 3)) t = elT;
        else return nullptr;
        k += 3;
        struct { const char *n; float AxisTuning::*m; } keys[] = {
            {"ff", &AxisTuning::ff}, {"kp", &AxisTuning::kp}, {"ki", &AxisTuning::ki},
            {"kd", &AxisTuning::kd}, {"grav", &AxisTuning::grav}, {"tol", &AxisTuning::tol},
            {"veltol", &AxisTuning::veltol}, {"vmax", &AxisTuning::vmax}, {"amax", &AxisTuning::amax},
            {"min", &AxisTuning::minAngle}, {"max", &AxisTuning::maxAngle},
            {"homing", &AxisTuning::homingVel}};
        for (auto &e : keys)
            if (!strcasecmp(k, e.n)) return &(t->*e.m);
        return nullptr;
    }

    void sendCfg(const char *axis, AxisTuning *t)
    {
        const char *names[] = {"ff", "kp", "ki", "kd", "grav", "tol", "veltol", "vmax", "amax", "min", "max", "homing"};
        float vals[] = {t->ff, t->kp, t->ki, t->kd, t->grav, t->tol, t->veltol, t->vmax, t->amax,
                        t->minAngle, t->maxAngle, t->homingVel};
        for (size_t i = 0; i < sizeof(vals) / sizeof(vals[0]); i++)
            io->printf("CFG %s.%s %g\n", axis, names[i], vals[i]);
    }

    // --------------------------------------------------------------- commands
    void handle(char *line)
    {
        char *cmd = strtok(line, " \t");
        if (!cmd) return;
        for (char *p = cmd; *p; p++) *p = toupper(*p);
        char *a1 = strtok(nullptr, " \t");
        char *a2 = strtok(nullptr, " \t");
        bool two = a1 && a2;
        float x = a1 ? atof(a1) : 0, y = a2 ? atof(a2) : 0;

        if (!strcmp(cmd, "HELLO"))
        {
            io->printf("ID HELIOS-TRACKER %s 1 %s\n", HELIOS_FIRMWARE, name);
            return;
        }
        if (!strcmp(cmd, "STATUS")) { sendPos(); return; }
        if (!strcmp(cmd, "ENABLE"))
        {
            enabled = true;
            if (homing()) home();
            else hold();
            ack(cmd);
        }
        else if (!strcmp(cmd, "DISABLE"))
        {
            enabled = false;
            az->smoothStopController(); // off: the drivers let go (coast)
            el->smoothStopController();
            ack(cmd);
        }
        else if (!strcmp(cmd, "AXES") || !strcmp(cmd, "POINT") || !strcmp(cmd, "JOG"))
        {
            if (!two) { err("needs two numbers"); return; }
            if (!enabled) { err("disabled"); return; }
            if (homing()) { err("homing"); return; }
            if (!strcmp(cmd, "JOG")) move(azSign * az->getGoal() + x, el->getGoal() + y);
            else move(cmd[0] == 'P' ? wrap180(x) : x, y);
        }
        else if (!strcmp(cmd, "HOME"))
        {
            if (!enabled) { err("disabled"); return; }
            home();
            ack(cmd);
        }
        else if (!strcmp(cmd, "STOP"))
        {
            if (enabled) hold();
            ack(cmd);
        }
        else if (!strcmp(cmd, "RESET"))
        {
            ack(cmd);
            io->flush();
            delay(50);
            SCB_AIRCR = 0x05FA0004; // Teensy: reboot
        }
        else if (!strcmp(cmd, "ZERO"))
        {
            err("ZERO is done by the ground station (Zero on pad)");
            return;
        }
        else if (!strcmp(cmd, "SET") || !strcmp(cmd, "GET"))
        {
            float *v = a1 ? key(a1) : nullptr;
            if (!v) { err("unknown key (CONFIG lists them)"); return; }
            if (cmd[0] == 'S')
            {
                if (!a2) { err("SET needs a value"); return; }
                *v = atof(a2);
                applyTuning(*az, *azT);
                applyTuning(*el, *elT);
            }
            io->printf("CFG %s %g\n", a1, *v);
            return;
        }
        else if (!strcmp(cmd, "CONFIG"))
        {
            sendCfg("az", azT);
            sendCfg("el", elT);
            io->printf("CFG link_timeout_ms %lu\n", (unsigned long)linkTimeout);
            return;
        }
        else if (!strcmp(cmd, "SAVE"))
        {
            err("not saved on the tracker: copy CONFIG into Constants/ConstantsReal.h");
            return;
        }
        else if (!strcmp(cmd, "DEBUG"))
        {
            debugAxis = !a1 ? 0 : (toupper(a1[0]) == 'A' ? 1 : toupper(a1[0]) == 'E' ? 2 : 0);
            ack(cmd);
            return;
        }
        else
        {
            err("unknown command");
            return;
        }
        sendPos();
    }
};
