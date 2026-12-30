//! The system Share menu (`NSSharingServicePicker`) for a file the assistant showed in Chat: AirDrop, Mail, Messages,
//! Notes and whatever else this Mac offers, exactly as Finder's Share menu. MAIN THREAD ONLY (`chat_file_share` calls it
//! inside `run_on_main_thread`). The same raw objc2 calls as `desktop_shell::spawn_activation_watch`, so no extra crate.

use objc2::encode::{Encode, Encoding};
use objc2::rc::Retained;
use objc2::runtime::{AnyClass, AnyObject};
use objc2::msg_send;
use std::ffi::{c_void, CString};

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
struct Point {
    x: f64,
    y: f64,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
struct Size {
    width: f64,
    height: f64,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
struct Rect {
    origin: Point,
    size: Size,
}

unsafe impl Encode for Point {
    const ENCODING: Encoding = Encoding::Struct("CGPoint", &[f64::ENCODING, f64::ENCODING]);
}
unsafe impl Encode for Size {
    const ENCODING: Encoding = Encoding::Struct("CGSize", &[f64::ENCODING, f64::ENCODING]);
}
unsafe impl Encode for Rect {
    const ENCODING: Encoding = Encoding::Struct("CGRect", &[Point::ENCODING, Size::ENCODING]);
}

/// Where the menu points from, in the view's own coordinates: `x`, `y` are window points from the TOP left (the
/// webview's), and an unflipped AppKit view counts from the bottom.
fn anchor(x: f64, y: f64, height: f64, flipped: bool) -> Rect {
    let y = if flipped { y } else { height - y };
    Rect { origin: Point { x: x.max(0.0), y: y.max(0.0) }, size: Size { width: 1.0, height: 1.0 } }
}

pub fn show_share_picker(ns_view: *mut c_void, path: &std::path::Path, x: f64, y: f64) -> Result<(), String> {
    let fail = || "The Share menu could not be shown.".to_string();
    if ns_view.is_null() {
        return Err(fail());
    }
    let c_path = CString::new(path.to_string_lossy().as_bytes()).map_err(|_| fail())?;
    let (Some(ns_string), Some(ns_url), Some(ns_array), Some(picker_class)) = (
        AnyClass::get(c"NSString"),
        AnyClass::get(c"NSURL"),
        AnyClass::get(c"NSArray"),
        AnyClass::get(c"NSSharingServicePicker"),
    ) else {
        return Err(fail());
    };
    unsafe {
        let view: &AnyObject = &*(ns_view as *mut AnyObject);
        let s: Option<Retained<AnyObject>> = msg_send![ns_string, stringWithUTF8String: c_path.as_ptr()];
        let s = s.ok_or_else(fail)?;
        let url: Option<Retained<AnyObject>> = msg_send![ns_url, fileURLWithPath: &*s];
        let url = url.ok_or_else(fail)?;
        let items: Option<Retained<AnyObject>> = msg_send![ns_array, arrayWithObject: &*url];
        let items = items.ok_or_else(fail)?;
        let picker: *mut AnyObject = msg_send![picker_class, alloc];
        let picker: *mut AnyObject = msg_send![picker, initWithItems: &*items];
        if picker.is_null() {
            return Err(fail());
        }
        let bounds: Rect = msg_send![view, bounds];
        let flipped: bool = msg_send![view, isFlipped];
        let at = anchor(x, y, bounds.size.height, flipped);
        // NSRectEdgeMinY: the menu opens beside the click. The picker is deliberately NOT released: AppKit does not keep
        // it alive while its menu is up, and one small object per Share is the price of the menu not vanishing.
        let _: () = msg_send![picker, showRelativeToRect: at, ofView: view, preferredEdge: 1usize];
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// MUTATION: drop the flip in `anchor` -> red (the menu would open at the mirror-image height of the click).
    #[test]
    fn the_menu_points_at_the_click_in_either_coordinate_system() {
        let a = anchor(40.0, 100.0, 800.0, false);
        assert_eq!((a.origin.x, a.origin.y), (40.0, 700.0));
        let b = anchor(40.0, 100.0, 800.0, true);
        assert_eq!((b.origin.x, b.origin.y), (40.0, 100.0));
    }
}
