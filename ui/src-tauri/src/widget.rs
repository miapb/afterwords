//! The recording widget: a small window on top of other apps while a recording runs and the main
//! window's own recording bar is not on screen. The decisions are pure; lib.rs carries them out.

pub const LABEL: &str = "widget";
// Wide enough for a clock with hours; the pill in it is as wide as what it holds.
pub const WIDTH: f64 = 320.0;
pub const HEIGHT: f64 = 46.0;
/// Room for the largest Text size of Windows, 225 %. The window can be dragged larger on Linux, so not there.
pub const MOST: f64 = if cfg!(windows) { 2.25 } else { 1.0 };
/// How far above the main window's bottom edge the middle of its own recording bar is.
#[cfg(windows)]
pub const BAR_FROM_BOTTOM: f64 = 49.0;
const MARGIN: f64 = 24.0;

/// Shown only while it is the one way to see and stop the recording.
pub fn wanted(recording: bool, main_in_use: bool) -> bool {
    recording && !main_in_use
}

/// The bottom right corner of the screen's work area, in logical pixels. `work` is that area in
/// physical pixels: x, y, width, height.
pub fn corner(work: (f64, f64, f64, f64), scale: f64) -> (f64, f64) {
    let (x, y, width, height) = work;
    (
        (x + width) / scale - WIDTH - MARGIN,
        (y + height) / scale - HEIGHT - MARGIN,
    )
}

/// The new left, top, width and height, all physical, when the page says how much larger than the screen's own
/// scale it is drawn, as with a large Text size in Windows. The bottom right corner stays. None when it fits.
pub fn fit(
    at: (i32, i32),
    size: (u32, u32),
    page: f64,
    scale: f64,
    most: f64,
) -> Option<(i32, i32, u32, u32)> {
    if !page.is_finite() {
        return None;
    }
    let page = page.clamp(scale, scale * most);
    let (width, height) = (
        (WIDTH * page).round() as u32,
        (HEIGHT * page).round() as u32,
    );
    ((width, height) != size).then(|| {
        (
            at.0 + size.0 as i32 - width as i32,
            at.1 + size.1 as i32 - height as i32,
            width,
            height,
        )
    })
}

/// The left and top that keep a window of `size` in the screen's work area, all physical.
pub fn on_screen(at: (i32, i32), size: (u32, u32), work: (f64, f64, f64, f64)) -> (i32, i32) {
    let (x, y, width, height) = work;
    let within = |at: i32, size: u32, start: f64, room: f64| {
        f64::from(at)
            .min(start + room - f64::from(size))
            .max(start)
            .round() as i32
    };
    (
        within(at.0, size.0, x, width),
        within(at.1, size.1, y, height),
    )
}

/// Where the window opens the next time, in logical pixels, for a window that was dragged to `at`: it opens at its
/// first size and then grows from the same bottom right corner. Both are physical.
pub fn kept(at: (i32, i32), size: (u32, u32), scale: f64) -> (f64, f64) {
    (
        (f64::from(at.0) + f64::from(size.0)) / scale - WIDTH,
        (f64::from(at.1) + f64::from(size.1)) / scale - HEIGHT,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grows_with_the_text_from_its_bottom_right_corner() {
        assert_eq!(fit((1576, 962), (320, 46), 1.0, 1.0, 2.25), None);
        assert_eq!(
            fit((1576, 962), (320, 46), 2.25, 1.0, 2.25),
            Some((1176, 904, 720, 104))
        );
        // Back to ordinary text, and on a screen scaled to 150 %.
        assert_eq!(
            fit((1176, 904), (720, 104), 1.0, 1.0, 2.25),
            Some((1576, 962, 320, 46))
        );
        assert_eq!(fit((0, 0), (480, 69), 1.5, 1.5, 2.25), None);
        assert_eq!(fit((0, 0), (320, 46), f64::NAN, 1.0, 2.25), None);
        assert_eq!(
            fit((720, 104), (320, 46), 9.0, 1.0, 2.25),
            Some((320, 46, 720, 104))
        );
    }

    #[test]
    fn never_grows_where_it_cannot() {
        assert_eq!(fit((0, 0), (320, 46), 2.25, 1.0, 1.0), None);
    }

    #[test]
    fn stays_on_the_screen_when_it_grows() {
        let work = (0.0, 0.0, 1920.0, 1032.0);
        assert_eq!(on_screen((-400, -58), (720, 104), work), (0, 0));
        assert_eq!(on_screen((1176, 904), (720, 104), work), (1176, 904));
        // A second screen to the left.
        let left = (-1920.0, 0.0, 1920.0, 1032.0);
        assert_eq!(on_screen((-2000, 500), (720, 104), left), (-1920, 500));
    }

    #[test]
    fn opens_where_it_was_whatever_its_size_was() {
        assert_eq!(kept((1576, 962), (320, 46), 1.0), (1576.0, 962.0));
        assert_eq!(kept((1176, 904), (720, 104), 1.0), (1576.0, 962.0));
        assert_eq!(kept((2364, 1443), (480, 69), 1.5), (1576.0, 962.0));
    }

    #[test]
    fn shows_only_while_recording_with_the_main_window_away() {
        assert!(wanted(true, false));
        assert!(!wanted(true, true));
        assert!(!wanted(false, false));
        assert!(!wanted(false, true));
    }

    #[test]
    fn sits_in_the_bottom_right_corner_above_the_taskbar() {
        assert_eq!(corner((0.0, 0.0, 1920.0, 1032.0), 1.0), (1576.0, 962.0));
        // A screen scaled to 150 %: the same corner in logical pixels.
        assert_eq!(corner((0.0, 0.0, 2880.0, 1548.0), 1.5), (1576.0, 962.0));
    }
}
