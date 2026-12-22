"""Fit one continuous flight of the bird carrying a carving on the upper deck."""
import math

import numpy as np

from module.base.lang import game_lang
from tasks.explore.minigames.data import minigame_spec

# PL10223 and PL10224. The same bird crosses x=649 twice every 3.9 seconds,
# in opposite directions. Its vertical displacement has twice that frequency.
_PERIOD = 3.9
_RATE = math.tau / _PERIOD
_PHASES = np.arange(720) * math.pi / 360.


def fit_arc(samples):
    """Fit the head positions at their observed times. Return seconds to the next crossing, side and RMS pixels."""
    if not 3 <= len(samples) <= 4 or any(len(sample) != 3 for sample in samples):
        return None
    t, x, y = np.asarray(samples, dtype=np.float64).T
    if (not np.isfinite((t, x, y)).all() or t[-1]-t[0] > 1.9 or np.any(np.diff(t) < .09)
            or np.any(np.diff(t) > .62) or not np.all((x >= 443) & (x <= 853) & (y >= 20) & (y <= 215))):
        return None
    angle = _PHASES[:, None] - _RATE * (t-t[-1])
    # PL10221 21:53: the same arc sat lower on the screen (heads down to y=203); PL10219 10:52 (wave 7b)
    # higher (heads from y=20 to 145) as the camera rose with the tower. Fit the vertical centre with
    # the phase, between 63 and 153.
    level = y + 58.*np.sin(2.*angle)
    centre = np.clip(level.mean(axis=1), 63., 153.)
    residual = (649. + 191.*np.cos(angle) - x)**2 + (level - centre[:, None])**2
    loss = residual.mean(axis=1)
    best = int(loss.argmin())
    if loss[best] > 13.**2 or residual[best].max() > 19.**2:
        return None
    phase = (_PHASES[best]+math.pi/2.) % math.tau
    return float((phase % math.pi) / _RATE), 'left' if phase >= math.pi else 'right', math.sqrt(loss[best])


# Release from the right turn. The live score counter (bottom left) gave the true outcome of 54 recorded
# releases on PL10219, 10221, 10223 and 10224 (12-13/14). With tau the time from the press to the bird's next
# centre crossing, fitted on the frames around it: from the right, 7 of 8 presses at tau .87-.99 stacked
# (the turn itself is at .975), 4 of 17 at .71-.86. From the left, hits and misses overlapped at .75-.96.
RIGHT_LEAD = .93
_BOARDS = {
    10219: ('12', 'TestDieDieLe_2'), 10221: ('16', 'TestDieDieLe_4'), 10222: ('20', 'TestDieDieLe_5'),
    10223: ('17', 'TestDieDieLe_6'), 10224: ('14', 'TestDieDieLe_7'),
}


class CarrierTrack:
    """One approach per visible throw counter. A pause, missing head or discontinuity discards the track."""

    def __init__(self, side='right'):
        self.side = side
        self.samples = []
        self.pending = None

    @classmethod
    def for_board(cls, spec):
        if game_lang() != 'cn' or spec.id not in _BOARDS or spec != minigame_spec(spec.id):
            return None
        params = spec.parsed_params()
        if ((params.get('TargetMaxCount'), params.get('JengaArchiveName')) != _BOARDS[spec.id]
                or params.get('SculptureCreateHeight') != '0.7' or params.get('CameraUpHeight') != '0.35'):
            return None
        return cls()

    def reset(self):
        self.samples.clear()
        self.pending = None

    def missed(self):
        """A screenshot without the head: the next one may be of the other pass."""
        self.reset()

    def find(self, image):
        from tasks.explore.minigames.totem import carrier

        return carrier(image)

    def observe(self, point, now, interval):
        """Use four recent samples when available. A new point must belong to this uninterrupted flight."""
        self.pending = None
        if point is None or len(point) != 2 or not .1 <= interval <= .56 or not math.isfinite(now):
            self.reset()
            return None
        x, y = point
        # The right lead was measured on receipt times, the left one on the estimated capture time.
        t = now if self.side == 'right' else now - .25 * interval
        if (not 443 <= x <= 853 or not 20 <= y <= 215
                or self.samples and not .09 <= t-self.samples[-1][0] <= .62):
            self.reset()
            return None
        if self.samples and math.dist(self.samples[-1][1:], point) < 3.:
            self.reset()
            return None
        # PL10221 21:53:33: (648,140) -> (754,83) in .25 s of receipt time. Receipt jitter needs a wider bound.
        if self.samples and math.dist(self.samples[-1][1:], point) > 520.*(t-self.samples[-1][0]) + 20.:
            # A jump starts a new track from this head rather than losing it.
            self.reset()
        self.samples = self.samples[-3:] + [(t, x, y)]
        if len(self.samples) < 3 or (x > 512 if self.side == 'left' else x < 600):
            return None
        fitted = fit_arc(self.samples)
        if not fitted:
            return None
        crossing, side, error = fitted
        if side != self.side:
            return None
        # The left lead of .78s came from the left-handed successes closest to the model.
        delay = crossing - (now-t) - (RIGHT_LEAD if side == 'right' else .78)
        if not .055 <= delay <= .50:
            return None
        self.pending = side, error
        return delay
