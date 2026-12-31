"""Review-only short-glance statistics, independent of continuous HIGH timers.

Adapted from the supplied standalone tracker's 30s window idea. Only measured
away intervals count; neutral/invalid time is never turned into away time.
Long continuous episodes already handled by TemporalPolicy are excluded.
"""
from collections import Counter, deque
from dataclasses import dataclass, field

WINDOW_SECONDS = 30.0
REENTRY_GRACE = .5
MAX_GAP = .6
CONTINUOUS_SECONDS = 2.0
AWAY_LIMIT = 5.0
GLANCE_LIMIT = 10
DOMINANT_MIN_GLANCES = 3
DOMINANT_MIN_AWAY = 4.0
DOMINANT_SHARE = .7
ALERT_COOLDOWN = 10.0
TIME_EPSILON = 1e-6  # Float UNIX timestamps can round an exact 600ms gap upward.


@dataclass
class Glance:
    start: float
    # Disjoint intervals; simultaneous eyes/head never multiply total duration.
    intervals: list = field(default_factory=list)
    sustained: bool = False


class GazeWindow:
    def __init__(self):
        self.completed = deque()
        self.current = None
        self.last_t = None
        self.previous = frozenset()
        self.neutral_since = None
        self.direction_since = {}
        self.last_alert = None
        self.new_evidence = False

    def break_continuity(self):
        # Invalid tracking is not evidence that a glance completed or returned.
        self.current = None
        self.previous = frozenset()
        self.neutral_since = None
        self.direction_since.clear()

    def update(self, t, directions, *, valid=True):
        directions = frozenset(directions)
        if self.last_t is not None and t <= self.last_t:
            # A clock rollback must not retain future evidence or cooldowns.
            self.__init__()
            self.last_t = t
            return None
        gap = None if self.last_t is None else t-self.last_t
        self.last_t = t
        if gap is not None and gap > MAX_GAP+TIME_EPSILON:
            self.break_continuity()
        while self.completed and self.completed[0].intervals[-1][1] <= t-WINDOW_SECONDS:
            self.completed.popleft()
        if not valid:
            self.break_continuity()
            return None

        if directions:
            if self.current is None:
                self.current = Glance(t)
            common = self.previous & directions
            if common and gap is not None and 0 < gap <= MAX_GAP+TIME_EPSILON:
                self.current.intervals.append((t-gap, t, common))
            self.neutral_since = None
            self.direction_since = {label: self.direction_since.get(label, t) for label in directions}
            if any(t-start >= (1.0 if label.startswith('LIEC_') else CONTINUOUS_SECONDS)-1e-9
                   for label, start in self.direction_since.items()):
                self.current.sustained = True
                self.current.intervals.clear()  # HIGH policy owns this long episode.
            # Bound memory even on malformed/high-rate callers.
            if len(self.current.intervals) > 2048:
                self.break_continuity()
                return None
        else:
            self.direction_since.clear()
            if self.current is not None:
                if self.neutral_since is None:
                    self.neutral_since = t
                if t-self.neutral_since >= REENTRY_GRACE-1e-9:
                    if not self.current.sustained and self.current.intervals:
                        self.completed.append(self.current)
                        self.new_evidence |= (self.last_alert is None
                                              or self.current.intervals[-1][1] > self.last_alert)
                    self.current = None
                    self.neutral_since = None
        self.previous = directions
        stats = self.stats(t)
        if self.current is not None:
            # Endless short returns (<grace) must not postpone review forever.
            # Only the total-time rule can use an open cluster. Never claim
            # multiple completed glances or promote it to continuous HIGH.
            if self.current.sustained:
                return None
            stats = self.stats(t, include_current=True)
            if stats['away_seconds'] < AWAY_LIMIT-1e-9:
                return None
        reason = None
        if stats['away_seconds'] >= AWAY_LIMIT-1e-9:
            reason = 'total_away'
        elif stats['glance_count'] >= GLANCE_LIMIT:
            reason = 'frequent_glances'
        elif (stats['dominant_glances'] >= DOMINANT_MIN_GLANCES
              and stats['away_seconds'] >= DOMINANT_MIN_AWAY-1e-9
              and stats['dominant_share'] >= DOMINANT_SHARE):
            reason = 'repeated_direction'
        pending_evidence = (self.current is not None and not self.current.sustained
                            and bool(self.current.intervals)
                            and (self.last_alert is None or self.current.intervals[-1][1] > self.last_alert))
        if (reason and (self.new_evidence or pending_evidence)
                and (self.last_alert is None or t-self.last_alert >= ALERT_COOLDOWN)):
            self.last_alert = t
            self.new_evidence = False
            return {**stats, 'reason': reason}
        return None

    def stats(self, t, *, include_current=False):
        cutoff = t-WINDOW_SECONDS
        total, counts, by_dir = 0., Counter(), Counter()
        glances = 0
        glances_to_measure = list(self.completed)
        if include_current and self.current and not self.current.sustained:
            glances_to_measure.append(self.current)
        for glance in glances_to_measure:
            seen = set()
            for start, end, labels in glance.intervals:
                duration = max(0., min(end,t)-max(start,cutoff))
                if duration <= 0:
                    continue
                total += duration
                seen.update(labels)
                # Split shared time so directional shares cannot exceed 100%.
                for label in labels:
                    by_dir[label] += duration/len(labels)
            if seen and glance.start >= cutoff:
                glances += 1
                counts.update(seen)
        dominant = max(sorted(by_dir), key=by_dir.get) if by_dir else None
        return {'window_seconds': WINDOW_SECONDS, 'away_seconds': round(total, 6),
                'glance_count': glances, 'dominant_direction': dominant,
                'dominant_share': by_dir[dominant]/total if total else 0.,
                'dominant_glances': counts[dominant] if dominant else 0}
