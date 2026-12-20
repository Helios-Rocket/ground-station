/*
Helios stepper antenna tracker (Teensy MicroMod on the "Polaris" board).

Azimuth: stepper, relative quadrature encoder, zeroed by a limit switch (it homes on ENABLE).
Elevation: stepper (two drivers), absolute potentiometer.

Motion control is the IREC 2025 launch code (AxisController.h, tuned then); the serial
interface is the Helios ground station's tracker protocol (HeliosInterface.h). Tuning and
pins live in Constants/ConstantsReal.h; SET/GET/CONFIG tune it live over USB.
*/

#include <Arduino.h>
#include <TeensyTimerTool.h>

#include "Constants/ConstantsReal.h"

#include "AxisController.h"
#include "StepDriver.h"
#include "EncoderSensor.h"
#include "PotSensor.h"
#include "HeliosInterface.h"

////////////////////////////////////////////////////////////////////// Global Objects //////////////////////////////////////////////////////////////////////

Sensor *azimuthSensor = new EncoderSensor();
StepDriver azimuthMotorDriver;
AxisController azimuthController(&azimuthMotorDriver, azimuthEnable, azimuthSensor);

Sensor *elevationSensor = new PotSensor();
StepDriver elevationMotorDriver;
AxisController elevationController(&elevationMotorDriver, elevationEnable, elevationSensor);

AxisTuning azimuthTuning = {
    azimuthFF, azimuthkP, azimuthkI, azimuthkD, 0.0f,
    azimuthAcceptableError, azimuthAcceptableVelocityError,
    azimuthMaxVelocity, azimuthMaxAcceleration,
    azimuthMinimumAngle, azimuthMaximumAngle,
    azimuthGearRatio, homingVelocity};

AxisTuning elevationTuning = {
    elevationFF, elevationkP, elevationkI, elevationkD, elevationGravityCompFactor,
    elevationAcceptableError, elevationAcceptableVelocityError,
    elevationMaxVelocity, elevationMaxAcceleration,
    elevationMinimumAngle, elevationMaximumAngle,
    elevationGearRatio, homingVelocity};

HeliosInterface helios(&SerialUSB, trackerName, azimuthSensor, elevationSensor,
                       &azimuthController, &elevationController,
                       &azimuthTuning, &elevationTuning, linkTimeoutMs, azimuthSign);

TeensyTimerTool::PeriodicTimer interfaceTimer(TeensyTimerTool::TCK);
TeensyTimerTool::PeriodicTimer blinkTimer(TeensyTimerTool::TCK);
TeensyTimerTool::PeriodicTimer sensorVelocityTimer(TeensyTimerTool::TCK);

void configureHardware();

////////////////////////////////////////////////////////////////////// setup() / loop() //////////////////////////////////////////////////////////////////////

void setup()
{
  SerialUSB.begin(115200);
  SerialUSB.setTimeout(5);

  configureHardware();

  azimuthController.begin(); // starts disabled (drivers off) until ENABLE
  elevationController.begin();

  pinMode(LED_BUILTIN, OUTPUT);
  pinMode(LED_POLARIS, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  digitalWrite(LED_POLARIS, LOW);

  interfaceTimer.begin([] { helios.poll(); }, 10ms);
  blinkTimer.begin([] { digitalToggle(LED_POLARIS); }, 1s);
  sensorVelocityTimer.begin([] { azimuthSensor->updateVelocity(); elevationSensor->updateVelocity(); }, 100ms);

  SerialUSB.printf("ID HELIOS-TRACKER %s 1 %s\n", HELIOS_FIRMWARE, trackerName);
}

// everything runs from the timers (TCK timers are serviced from yield(), which loop() calls)
void loop() {}

////////////////////////////////////////////////////////////////////// Hardware //////////////////////////////////////////////////////////////////////

void configureHardware()
{
  azimuthSensor->setSensorPins(azimuthEncoderA, azimuthEncoderB, azimuthLimitSwitch);
  azimuthSensor->setPhysicalConversionConstant(azimuthConversionRatio);
  azimuthSensor->setZeroOffset(azimuthZeroOffsetDegrees);
  azimuthMotorDriver.setPins(azimuthDirection, azimuthStep);
  azimuthMotorDriver.setPhysicalConstants(DegreesPerStepAzimuth, microStepResolutionAzimuth);
  azimuthController.setLoopTimeStep(controlLoopTimeStep);
  applyTuning(azimuthController, azimuthTuning);

  elevationSensor->setSensorPins(elevationPotentiometer);
  elevationSensor->setPhysicalConversionConstant(elevationConversionRatio);
  elevationSensor->setZero(elevationMinimumValue); // absolute: the pot reading at 0 degrees
  elevationMotorDriver.setPins(elevationDirection, elevationStep, elevationDirection2, elevationStep2);
  elevationMotorDriver.setPhysicalConstants(DegreesPerStepElevation, microStepResolutionElevation);
  elevationController.setLoopTimeStep(controlLoopTimeStep);
  applyTuning(elevationController, elevationTuning);
}
