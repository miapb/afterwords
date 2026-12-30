//! The question about a call: a small window on top of other apps, in the corner where the recording widget
//! also is. The page in it decides what it says; its height follows what is in it.

pub const LABEL: &str = "question";
pub const WIDTH: f64 = 320.0;
/// Until the page has said how high it is.
pub const FIRST_HEIGHT: f64 = 90.0;
pub const MIN_HEIGHT: f64 = crate::widget::HEIGHT;
pub const MAX_HEIGHT: f64 = 700.0;
const MARGIN: f64 = 24.0;
const GAP: f64 = 8.0;
/// The recording widget and a gap.
const ABOVE_WIDGET: f64 = crate::widget::HEIGHT + GAP;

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

/// The new top of the question when the recording widget covers a part of it: just above the widget, or just under
/// it at the top of the screen. Both are left, top, width and height, physical, as is `ceiling`, the top of the
/// screen's work area. None when they don't touch. The widget is higher with a large Text size in Windows.
pub fn clear_of(
    question: (i32, i32, u32, u32),
    widget: (i32, i32, u32, u32),
    ceiling: f64,
    scale: f64,
) -> Option<i32> {
    let end = |at: i32, size: u32| at + size as i32;
    let apart = end(question.0, question.2) <= widget.0
        || end(widget.0, widget.2) <= question.0
        || end(question.1, question.3) <= widget.1
        || end(widget.1, widget.3) <= question.1;
    if apart {
        return None;
    }
    let gap = (GAP * scale).round() as i32;
    let above = widget.1 - gap - question.3 as i32;
    Some(if f64::from(above) >= ceiling {
        above
    } else {
        end(widget.1, widget.3) + gap
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn starts_in_the_bottom_right_corner_or_above_the_widget() {
        let work = (0.0, 0.0, 2880.0, 1548.0);
        assert_eq!(corner(work, 1.5, look("record").1), (1576.0, 918.0));
        assert_eq!(corner(work, 1.5, look("stop").1), (1576.0, 864.0));
    }

    #[test]
    fn is_not_covered_by_a_recording_widget_with_large_text() {
        // Where "Stop recording?" opens, 90 high, on a screen of 1920 x 1032.
        let question = (1576, 864, 320, 90);
        assert_eq!(clear_of(question, (1576, 962, 320, 46), 0.0, 1.0), None);
        assert_eq!(
            clear_of(question, (1176, 904, 720, 104), 0.0, 1.0),
            Some(806)
        );
        assert_eq!(
            clear_of(question, (1416, 939, 480, 69), 0.0, 1.0),
            Some(841)
        );
        // Dragged somewhere else, and at the top of the screen.
        assert_eq!(clear_of(question, (100, 904, 720, 104), 0.0, 1.0), None);
        assert_eq!(
            clear_of((1576, 60, 320, 90), (1176, 40, 720, 104), 0.0, 1.0),
            Some(152)
        );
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
