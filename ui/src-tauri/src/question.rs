//! The question about a call: a small window on top of other apps, in the corner where the recording widget
//! also is. The page in it decides what it says; its height follows what is in it.

pub const LABEL: &str = "question";
pub const WIDTH: f64 = 400.0;
/// Until the page has said how high it is.
pub const FIRST_HEIGHT: f64 = crate::widget::HEIGHT;
pub const MIN_HEIGHT: f64 = crate::widget::HEIGHT;
pub const MAX_HEIGHT: f64 = 700.0;
const MARGIN: f64 = 24.0;
/// The recording widget and a gap.
const ABOVE_WIDGET: f64 = crate::widget::HEIGHT + 8.0;

/// The title of the window, and how far above the corner it is: the widget can be there during a recording.
pub fn look(kind: &str) -> (&'static str, f64) {
    match kind {
        "stop" => ("Stop recording?", ABOVE_WIDGET),
        _ => ("Start recording with AfterWords?", 0.0),
    }
}

/// Where the window starts, in logical pixels: the bottom right corner of the screen's work area, or
/// `above` it. `work` is that area in physical pixels: x, y, width, height.
pub fn corner(work: (f64, f64, f64, f64), scale: f64, above: f64) -> (f64, f64) {
    let (x, y, width, height) = work;
    (
        (x + width) / scale - WIDTH - MARGIN,
        (y + height) / scale - FIRST_HEIGHT - MARGIN - above,
    )
}

/// The new top and height, both physical, when the page says how high it is. The bottom edge stays.
/// None for a height that makes no sense, or that the window has.
pub fn fit(top: i32, height: u32, wanted: f64, scale: f64) -> Option<(i32, u32)> {
    if !wanted.is_finite() {
        return None;
    }
    let wanted = wanted.ceil().clamp(MIN_HEIGHT * scale, MAX_HEIGHT * scale) as u32;
    (wanted != height).then(|| (top + height as i32 - wanted as i32, wanted))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn starts_in_the_bottom_right_corner_or_above_the_widget() {
        let work = (0.0, 0.0, 2880.0, 1548.0);
        assert_eq!(corner(work, 1.5, look("record").1), (1496.0, 962.0));
        assert_eq!(corner(work, 1.5, look("stop").1), (1496.0, 908.0));
    }

    #[test]
    fn grows_upwards_and_stays_within_reason() {
        assert_eq!(fit(800, 190, 230.4, 1.0), Some((759, 231)));
        assert_eq!(fit(800, 190, 150.0, 1.0), Some((840, 150)));
        assert_eq!(fit(800, 190, 190.0, 1.0), None);
        assert_eq!(fit(800, 190, 9000.0, 1.0), Some((290, 700)));
        assert_eq!(fit(800, 190, 0.0, 2.0), Some((898, 92)));
        assert_eq!(fit(800, 190, f64::NAN, 1.0), None);
    }
}
