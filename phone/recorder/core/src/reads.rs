use std::collections::VecDeque;

use crate::RATE;

/// How many of the last reads to look at: about a second of them.
const LOOK_AT: usize = 10;
/// Sound that comes this much later than it should was not late: something before it is missing.
const JUMP_NS: u64 = 50_000_000;
/// The microphone and the clock never run quite equally fast. This is more than they differ on any phone.
const DRIFT_PER_MILLION: u64 = 200;

/// Works out when sound was captured on a phone that only says "here are the next samples".
///
/// A read can come late, because the phone was busy, but never early. So of the last reads, the one that came soonest
/// after its sound tells the time, and the others don't make a gap in the recording.
#[derive(Debug, Default)]
pub struct Reads {
    /// Samples since the microphone was opened.
    samples: u64,
    /// When the first sample was captured, seen from the last reads: one for each read.
    starts: VecDeque<u64>,
    start: Option<u64>,
}

impl Reads {
    /// `count` samples were read at `now`. Gives the time at which the first of them was captured.
    pub fn read(&mut self, count: usize, now: u64) -> u64 {
        let before = nanoseconds(self.samples);
        self.samples += count as u64;
        if self.starts.len() == LOOK_AT {
            self.starts.pop_front();
        }
        self.starts.push_back(now.saturating_sub(nanoseconds(self.samples)));
        let soonest = self.starts.iter().copied().min().unwrap_or(now);
        let start = match self.start {
            Some(start) if soonest > start => {
                let jumped = self.starts.len() == LOOK_AT && soonest - start > JUMP_NS;
                let step = nanoseconds(count as u64) * DRIFT_PER_MILLION / 1_000_000;
                if jumped { soonest } else { soonest.min(start + step) }
            }
            _ => soonest,
        };
        self.start = Some(start);
        start + before
    }
}

/// How long that many samples last.
pub fn nanoseconds(samples: u64) -> u64 {
    samples * (1_000_000_000 / RATE)
}

#[cfg(test)]
mod tests {
    use super::*;

    const MS: u64 = 1_000_000;
    const OPENED: u64 = 5_000_000 * MS;

    /// Reads a tenth of a second at a time. `late` says how long after its sound each read came, in milliseconds.
    fn read_all(late: impl IntoIterator<Item = u64>) -> Vec<u64> {
        let mut reads = Reads::default();
        (1..).zip(late).map(|(n, late)| reads.read(1600, OPENED + (n * 100 + late) * MS) - OPENED).collect()
    }

    #[test]
    fn a_late_read_makes_no_gap() {
        let at = read_all([5, 5, 5, 400, 300, 200, 100, 5, 5, 30, 5, 5]);
        for (n, at) in (0..).zip(at) {
            assert!(at.abs_diff(n * 100 * MS + 5 * MS) < MS, "piece {n} at {at}");
        }
    }

    #[test]
    fn a_late_first_read_is_put_right_by_the_next() {
        let at = read_all([90, 5, 5]);
        assert_eq!(at[1..], [105 * MS, 205 * MS]);
    }

    #[test]
    fn missing_sound_moves_what_follows() {
        // Two seconds were dropped after the fifth read, so everything after it comes two seconds "late".
        let at = read_all((0..30).map(|n| if n < 5 { 5 } else { 2005 }));
        assert_eq!(at[4], 405 * MS);
        assert_eq!(at[29], (2900 + 2005) * MS);
        // It can't be told from a late read at once, but it can within a second.
        assert_eq!(at[14], (1400 + 2005) * MS);
    }

    #[test]
    fn a_slow_microphone_is_followed_without_a_jump() {
        // 100 millionths slow for three hours: the last sound is captured 1.08 seconds later than its samples say.
        let mut reads = Reads::default();
        let mut last = 0;
        for n in 1..=108_000_u64 {
            let now = OPENED + n * 100_010_000;
            let at = reads.read(1600, now);
            assert!(at >= last);
            assert!(at - last < 101 * MS || last == 0);
            assert!((now - at).abs_diff(100 * MS) < MS);
            last = at;
        }
    }
}
