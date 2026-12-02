# Lithion OS (QIDI Q2): heater guard (host-side, complements verify_heater)
#
# verify_heater only checks that a heater REACHES and HOLDS its target. It
# does not notice a heater that keeps heating while Klipper has switched it
# off - the signature of a welded/stuck-on SSR or a shorted MOSFET - nor a
# temperature that keeps climbing far above the target.
#
# This module samples the heater once per second and calls a Klipper
# shutdown (all MCU outputs to their shutdown values, print stopped,
# clear message on every UI) when either:
#   A) the heater output has been OFF for >= off_settle_time seconds and
#      the temperature still rose by more than off_rise over the last
#      rise_window seconds, or
#   B) the target is > 0, the temperature is more than over_margin above
#      the target and still rising by more than over_rise per rise_window.
#
# LIMITATION (important): if the SSR contacts are welded, Klipper cannot cut
# the mains power to the bed. A shutdown only removes the SSR control signal.
# The bed keeps heating until its own 150 C self-resetting switch opens
# (which cycles, it does not latch) or a person switches the mains off.
# The guard's job is to detect the fault early and say so loudly.
#
# Rev3 (Lithion OS 2026-12-02, review): optional max_target.
# When set, every target request for this heater above max_target is REFUSED at
# the heater API (heater.set_temp), so renamed raw commands (M104.1, M140.1,
# _SET_HEATER_TEMPERATURE_BASE), PID_CALIBRATE and any extra share one ceiling.
# The macros still clamp first; this is the hard backstop below max_temp.
#
# Rev5 (2026-12-02, review 2): non-finite targets (nan/inf) are always
# refused at the heater API (they would otherwise reach the PID controller), and an
# optional second limit applies until a flag macro variable is true:
#   max_target_unconfirmed: 110
#   confirm_macro: _QD_SETTINGS
#   confirm_variable: bed_thermistor_confirmed
# The effective limit is read at every request (unconfirmed if the flag is missing).
# Rev6 (review): the 1 s check also lowers an EXISTING target that is above
# the current effective limit (e.g. the confirmation flag was switched back off, or a
# PID autotune step moved the target), with a console message.
#
# Copyright (C) 2026  the Lithion OS project contributors
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, math

class Q2HeaterGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.heater_name = config.get_name().split()[-1]
        self.off_settle_time = config.getfloat('off_settle_time', 60., minval=10.)
        self.rise_window = config.getfloat('rise_window', 30., minval=5.)
        self.off_rise = config.getfloat('off_rise', 2.0, above=0.)
        self.over_margin = config.getfloat('over_margin', 15., above=0.)
        self.over_rise = config.getfloat('over_rise', 1.0, above=0.)
        self.min_temp_check = config.getfloat('min_check_temp', 40.)
        self.max_target = config.getfloat('max_target', None, above=0.)
        self.max_target_unconfirmed = config.getfloat('max_target_unconfirmed', None, above=0.)
        self.confirm_macro = config.get('confirm_macro', None)
        self.confirm_variable = config.get('confirm_variable', None)
        if self.max_target_unconfirmed is not None and (
                self.max_target is None or self.confirm_macro is None
                or self.confirm_variable is None
                or self.max_target_unconfirmed > self.max_target):
            raise config.error("q2_heater_guard: max_target_unconfirmed needs max_target "
                               "(>= it), confirm_macro and confirm_variable")
        self.heater = None
        self._orig_set_temp = None
        self.samples = collections.deque()
        self.last_on_time = None
        self.tripped = None
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._handle_ready)
        self.printer.register_event_handler("klippy:shutdown", self._handle_shutdown)
    def _handle_ready(self):
        pheaters = self.printer.lookup_object('heaters')
        self.heater = pheaters.lookup_heater(self.heater_name)
        self._install_target_limit()
        self.last_on_time = self.reactor.monotonic()
        self.timer = self.reactor.register_timer(self._check, self.reactor.NOW)
    def effective_limit(self):
        if self.max_target_unconfirmed is None:
            return self.max_target
        confirmed = False
        m = self.printer.lookup_object('gcode_macro ' + self.confirm_macro, None)
        if m is not None:
            confirmed = m.variables.get(self.confirm_variable) is True
        return self.max_target if confirmed else self.max_target_unconfirmed
    def _install_target_limit(self):
        heater, name = self.heater, self.heater_name
        if self.max_target is not None and self.max_target > heater.max_temp:
            raise self.printer.config_error(
                "q2_heater_guard %s: max_target %.1f above max_temp %.1f"
                % (name, self.max_target, heater.max_temp))
        orig = heater.set_temp
        self._orig_set_temp = orig
        printer = self.printer
        def guarded_set_temp(degrees):
            try:
                d = float(degrees)
            except (TypeError, ValueError):
                d = float('nan')
            if not math.isfinite(d):
                raise printer.command_error(
                    "Q2 HEATER GUARD: %s target %r refused - not a finite"
                    " temperature" % (name, degrees))
            limit = self.effective_limit()
            if limit is not None and d > limit:
                raise printer.command_error(
                    "Q2 HEATER GUARD: %s target %.1f C refused - above the"
                    " allowed maximum %.1f C" % (name, d, limit))
            orig(degrees)
        heater.set_temp = guarded_set_temp
    def _handle_shutdown(self):
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None
    def _check(self, eventtime):
        temp, target = self.heater.get_temp(eventtime)
        limit = self.effective_limit()
        if limit is not None and target > limit and self._orig_set_temp is not None:
            self._orig_set_temp(limit)
            target = limit
            gc = self.printer.lookup_object('gcode', None)
            if gc is not None:
                gc.respond_info("Q2 HEATER GUARD: %s target lowered to the current limit %.1f C"
                                % (self.heater_name, limit))
        pwm = self.heater.last_pwm_value
        if pwm > 0. or target > 0. and temp < target:
            self.last_on_time = eventtime
        self.samples.append((eventtime, temp))
        while self.samples and self.samples[0][0] < eventtime - self.rise_window:
            self.samples.popleft()
        old_t, old_temp = self.samples[0]
        if eventtime - old_t < self.rise_window * 0.8 or temp < self.min_temp_check:
            return eventtime + 1.
        rise = temp - old_temp
        msg = None
        if (pwm == 0. and eventtime - self.last_on_time >= self.off_settle_time
                and rise > self.off_rise):
            msg = ("Q2 HEATER GUARD: %s is heating while switched OFF "
                   "(%.1f C, +%.1f C in %.0f s). Possible stuck-ON SSR/MOSFET -"
                   " SWITCH OFF THE MAINS POWER NOW"
                   % (self.heater_name, temp, rise, eventtime - old_t))
        elif (target > 0. and temp > target + self.over_margin
                and rise > self.over_rise):
            msg = ("Q2 HEATER GUARD: %s at %.1f C is %.1f C above its target "
                   "%.1f C and still rising. Possible stuck-ON SSR/MOSFET -"
                   " SWITCH OFF THE MAINS POWER NOW"
                   % (self.heater_name, temp, temp - target, target))
        if msg is not None:
            self.tripped = msg
            self.printer.invoke_shutdown(msg)
            return self.reactor.NEVER
        return eventtime + 1.
    def get_status(self, eventtime):
        return {'tripped': self.tripped, 'max_target': self.max_target,
                'effective_max_target': self.effective_limit()}

def load_config_prefix(config):
    return Q2HeaterGuard(config)
