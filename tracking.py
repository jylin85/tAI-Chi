"""
Temporal memory for joint angles (pure numpy; no MediaPipe needed).

MediaPipe estimates every frame's landmarks fresh, so a joint can flicker in and out of "visible"
and its angle can jitter by several degrees. JointTracker sits on top and adds memory:

  * SMOOTHING   One Euro filter per joint: heavy smoothing while the angle is nearly still (Tai Chi is
                slow, so most of the time), light smoothing while it moves, so it doesn't lag.
  * DROPOUT     If a joint's raw value disappears (low visibility), keep reporting its last smoothed value
                for up to `hold_s` seconds, then declare it lost. Short flickers never reach the coach.
  * SPIKES      A single-frame jump bigger than `max_jump` degrees is ignored as an outlier unless it
                persists for `jump_frames` frames (then it is accepted as real movement).

It deliberately does NOT dead-reckon (add up frame-to-frame changes): that accumulates error. It filters
the absolute estimate and uses the previous value only as a prior.
"""
import math

import numpy as np

FRESH, HELD, LOST = 0, 1, 2


def _alpha(cutoff, dt):
    tau = 1.0 / (2 * math.pi * cutoff)
    return 1.0 / (1.0 + tau / dt)


class JointTracker:
    def __init__(self, n=8, min_cutoff=1.0, beta=0.03, d_cutoff=1.0,
                 hold_s=0.7, max_jump=45.0, jump_frames=4):
        self.n, self.min_cutoff, self.beta, self.d_cutoff = n, min_cutoff, beta, d_cutoff
        self.hold_s, self.max_jump, self.jump_frames = hold_s, max_jump, jump_frames
        self.reset()

    def reset(self):
        self.est = np.full(self.n, np.nan)       # smoothed angle
        self.dx = np.zeros(self.n)               # smoothed angular velocity (deg/s)
        self.last_good = np.full(self.n, -np.inf)  # time of last accepted raw sample
        self.jumps = np.zeros(self.n, int)

    def update(self, raw, t):
        """raw: array of n angles (NaN = not measurable this frame); t: seconds (monotonic).
        Returns (angles, state): angles are smoothed (NaN where LOST); state is FRESH/HELD/LOST per joint."""
        state = np.full(self.n, LOST)
        for j in range(self.n):
            v = raw[j]
            age = t - self.last_good[j]
            if not np.isnan(v):
                if np.isnan(self.est[j]) or age > self.hold_s:      # (re)start after a gap
                    self.est[j], self.dx[j], self.last_good[j], self.jumps[j] = v, 0.0, t, 0
                    state[j] = FRESH
                elif abs(v - self.est[j]) > self.max_jump:           # spike or genuine jump?
                    self.jumps[j] += 1
                    if self.jumps[j] >= self.jump_frames:
                        self.est[j], self.dx[j], self.last_good[j], self.jumps[j] = v, 0.0, t, 0
                        state[j] = FRESH
                    else:
                        state[j] = HELD
                else:
                    self.jumps[j] = 0
                    dt = max(t - self.last_good[j], 1e-3)
                    dx = (v - self.est[j]) / dt
                    a_d = _alpha(self.d_cutoff, dt)
                    self.dx[j] = a_d * dx + (1 - a_d) * self.dx[j]
                    a = _alpha(self.min_cutoff + self.beta * abs(self.dx[j]), dt)
                    self.est[j] = a * v + (1 - a) * self.est[j]
                    self.last_good[j] = t
                    state[j] = FRESH
            elif not np.isnan(self.est[j]) and age <= self.hold_s:
                state[j] = HELD
        return np.where(state < LOST, self.est, np.nan), state

    def lost_for(self, t):
        """Seconds since each joint last had a good raw sample (inf if never)."""
        return t - self.last_good
