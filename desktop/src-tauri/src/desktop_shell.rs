//! THE SHELL for `outside.rs`: the only file that shows a tray, sets a badge, reads a dropped path or listens for a
//! `printerpilot://` link. Every decision it carries out is made, and tested, in `outside.rs`; this file is deliberately
//! thin because nothing here can run from a test (a test must never put an icon in someone's menu bar or register a
//! scheme with the operating system).
//!
//! WHAT DIFFERS BETWEEN THE TWO PLATFORMS, in one place:
//! * the dock badge number is Mac-only; Windows gets a taskbar overlay dot (`set_badge`, the one `cfg(windows)` here,
//!   because `Window::set_overlay_icon` does not exist off Windows);
//! * the scheme is registered by the INSTALLER on both (the Mac bundle's Info.plist and the NSIS installer both read it from
//!   `plugins.deep-link` in `tauri.conf.json`). This file never calls `register_all()`: that writes the Windows registry
//!   at run time and exists for portable and development runs. A development build therefore does not receive links;
//!   an installed one does. Said here rather than left to be discovered.
//! * a second launch (Windows hands the clicked link to a NEW process) is folded into the running one by the
//!   single-instance plugin.
//!
//! The webview is granted NOTHING for any of this: the tray, badge, drop and links are all driven from Rust, and the
//! window learns about them by asking `outside_take` (it can already invoke the app's own commands) and by an
//! `outside-wake` event (`core:default` already allows listening).

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use tauri::menu::{IsMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, Wry};
use tauri_plugin_deep_link::DeepLinkExt;

use crate::outside::{self, Action, Badge, TrayClick, TrayMenu};
use crate::AppState;

const TRAY_ID: &str = "printerpilot-tray";
/// Sent to the webview whenever something is waiting in `outside::Pending`.
pub const WAKE_EVENT: &str = "outside-wake";

/// Set by Quit (the tray's, or the app menu's via `RunEvent::ExitRequested`): from then on a close really closes.
static QUITTING: AtomicBool = AtomicBool::new(false);
/// The "still running in the menu bar" notice is said once per run, the first time the window is closed.
static TOLD_STILL_RUNNING: AtomicBool = AtomicBool::new(false);

pub fn single_instance() -> tauri::plugin::TauriPlugin<Wry> {
    tauri_plugin_single_instance::init(|app, _argv, _cwd| show_main(app))
}

pub fn install(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let handle = app.handle().clone();

    let mut tray = TrayIconBuilder::with_id(TRAY_ID)
        .menu(&build_menu(&handle, &outside::not_connected_menu())?)
        .tooltip(outside::not_connected_menu().tooltip)
        .on_menu_event(|app, event| on_click(app, event.id().as_ref()))
        // A double-click on the icon brings the window back (the Windows habit; harmless on the Mac).
        .on_tray_icon_event(|tray, event| {
            if let tauri::tray::TrayIconEvent::DoubleClick { .. } = event {
                show_main(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;

    let h = handle.clone();
    app.deep_link().on_open_url(move |event| {
        for u in event.urls() {
            on_link(&h, u.as_str());
        }
    });
    if let Ok(Some(urls)) = app.deep_link().get_current() {
        for u in urls {
            on_link(&handle, u.as_str());
        }
    }

    // A click on one of this app's notifications opens the printer it is about (`outside::Banners`).
    {
        use tauri_plugin_notification::NotificationExt;
        let h = handle.clone();
        let _ = handle.notification().on_action(move |performed| {
            let banner = performed.notification().map(|n| n.id());
            let action = h.state::<outside::Banners>().clicked(performed.action_id(), banner);
            show_main(&h);
            if let Some(a) = action {
                tell_window(&h, a);
            }
        });
    }

    #[cfg(target_os = "macos")]
    spawn_activation_watch(handle.clone());
    spawn_alerts(handle.clone());
    // The chat's MakerWorld downloads, made in this app's own signed-in session (`chat_fetch.rs`).
    crate::chat_fetch::spawn(handle.clone());
    spawn_poll(handle);
    Ok(())
}

// ------------------------------------------------------------------------------------------------ closing

/// The main window's close button. Hides the window instead of closing it (unless quitting), so the app stays in the
/// menu bar / system tray and its notifications keep coming. Said once per run, as a notification.
pub fn on_close_requested(window: &tauri::Window, api: &tauri::CloseRequestApi) {
    if window.label() != "main" {
        return;
    }
    if outside::on_close(QUITTING.load(Ordering::SeqCst)) == outside::OnClose::HideToTray {
        api.prevent_close();
        let _ = window.hide();
        if !TOLD_STILL_RUNNING.swap(true, Ordering::SeqCst) {
            use tauri_plugin_notification::NotificationExt;
            let (title, body) = outside::still_running(cfg!(target_os = "windows"));
            let _ = window.app_handle().notification().builder().title(title).body(body).show();
        }
    }
}

/// Quit really quits: from the tray, or (`RunEvent::ExitRequested`) the app menu / Cmd+Q.
pub fn quit(app: &AppHandle) {
    QUITTING.store(true, Ordering::SeqCst);
    app.exit(0);
}

pub fn mark_quitting() {
    QUITTING.store(true, Ordering::SeqCst);
}

/// The Mac's Dock icon clicked while the window is hidden: show it again.
pub fn reopen(app: &AppHandle) {
    show_main(app);
}

/// A MAC CLICK ON A NOTIFICATION ACTIVATES THE APP, and that is often all it does: with a Focus on, or once the banner has
/// gone to Notification Centre, the notification library is no longer listening for the click (measured, real app, fake
/// hub). So the app watches for itself coming to the front with its window hidden, shows the window, and opens the printer
/// of the newest notification not yet opened (`outside::Banners::activated`). Read on the main thread, a few times a
/// second; nothing is sent anywhere.
#[cfg(target_os = "macos")]
fn spawn_activation_watch(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        let mut was_active = true;
        loop {
            tokio::time::sleep(Duration::from_millis(300)).await;
            let (tx, rx) = std::sync::mpsc::channel();
            let _ = app.run_on_main_thread(move || {
                use objc2::runtime::AnyObject;
                use objc2::{class, msg_send};
                let ns: *mut AnyObject = unsafe { msg_send![class!(NSApplication), sharedApplication] };
                let active: bool = if ns.is_null() { false } else { unsafe { msg_send![ns, isActive] } };
                let _ = tx.send(active);
            });
            let Ok(active) = tokio::task::spawn_blocking(move || rx.recv_timeout(Duration::from_secs(2))).await.unwrap_or(Err(std::sync::mpsc::RecvTimeoutError::Timeout)) else {
                continue;
            };
            let visible = app.get_webview_window("main").and_then(|w| w.is_visible().ok()).unwrap_or(true);
            if outside::came_forward_hidden(was_active, active, visible) {
                let opened = app.state::<outside::Banners>().activated(std::time::Instant::now());
                show_main(&app);
                if let Some(a) = opened {
                    tell_window(&app, a);
                }
            }
            was_active = active;
        }
    });
}

/// WITH THE WINDOW HIDDEN the screen that used to ask for new alerts every ten seconds is not being looked at (and its
/// timers may be slowed), so the app asks itself, on the same clock, and raises the notifications. With the window open
/// the screen's own tick does it; both are safe together, because a sweep re-reads what was already announced inside the
/// notifier's lock (`alerts_tick_in`).
fn spawn_alerts(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(outside::POLL_SECS.max(outside::MIN_POLL_SECS))).await;
            let visible = app.get_webview_window("main").and_then(|w| w.is_visible().ok()).unwrap_or(false);
            if !outside::sweep_in_background(visible) {
                continue;
            }
            let state = app.state::<AppState>();
            if state.is_connected() {
                let _ = crate::alerts_tick_in(&state).await;
            }
        }
    });
}

// ------------------------------------------------------------------------------------------------ the window

fn show_main<R: tauri::Runtime>(app: &AppHandle<R>) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Hand `a` to the window: kept until it asks, and a wake-up for a window that is already listening.
fn tell_window<R: tauri::Runtime>(app: &AppHandle<R>, a: Action) {
    app.state::<outside::Pending>().push(a);
    let _ = app.emit(WAKE_EVENT, ());
}

// ------------------------------------------------------------------------------------------------ tray + badge

fn build_menu(app: &AppHandle, m: &TrayMenu) -> tauri::Result<Menu<Wry>> {
    let mut items: Vec<Box<dyn IsMenuItem<Wry>>> = Vec::new();
    for r in &m.rows {
        items.push(Box::new(MenuItem::with_id(app, &r.id, &r.text, true, None::<&str>)?));
    }
    if let Some(n) = &m.note {
        items.push(Box::new(MenuItem::with_id(app, "note", n, false, None::<&str>)?));
    }
    items.push(Box::new(PredefinedMenuItem::separator(app)?));
    items.push(Box::new(MenuItem::with_id(app, outside::OPEN_ID, outside::OPEN_LABEL, true, None::<&str>)?));
    items.push(Box::new(MenuItem::with_id(app, outside::QUIT_ID, outside::QUIT_LABEL, true, None::<&str>)?));
    let refs: Vec<&dyn IsMenuItem<Wry>> = items.iter().map(|b| b.as_ref()).collect();
    Menu::with_items(app, &refs)
}

fn on_click(app: &AppHandle, id: &str) {
    match outside::tray_click(id) {
        Some(TrayClick::OpenWindow) => show_main(app),
        Some(TrayClick::Printer(printer)) => {
            show_main(app);
            tell_window(app, Action::OpenPrinter { id: printer });
        }
        Some(TrayClick::Quit) => quit(app),
        None => {}
    }
}

fn set_badge(app: &AppHandle, b: Badge) {
    let Some(w) = app.get_webview_window("main") else { return };
    // The Mac dock number. Windows: documented as unsupported, so this does nothing there (and says so in `outside.rs`).
    let _ = w.set_badge_count(b.count);
    #[cfg(target_os = "windows")]
    {
        let dot = tauri::image::Image::new_owned(outside::overlay_dot_rgba(), outside::DOT_SIZE, outside::DOT_SIZE);
        let _ = w.set_overlay_icon(b.overlay_dot.then_some(dot));
    }
}

/// One hub read per `POLL_SECS`, and none until the app is connected. A failed read leaves the badge as it was (an
/// unreachable hub is not "nothing unread") and says so in the menu.
fn spawn_poll(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        let mut last_menu: Option<TrayMenu> = None;
        let mut last_badge: Option<Badge> = None;
        loop {
            let state = app.state::<AppState>();
            let (menu, badge) = if !state.is_connected() {
                (outside::not_connected_menu(), Some(outside::badge_for(0)))
            } else {
                match crate::outside_snapshot_in(&state).await {
                    Ok((ps, unread)) => (outside::tray_menu(Some(&ps), chrono::Utc::now()), Some(outside::badge_for(unread))),
                    Err(_) => (outside::tray_menu(None, chrono::Utc::now()), None),
                }
            };
            if last_menu.as_ref() != Some(&menu) {
                if let (Some(tray), Ok(m)) = (app.tray_by_id(TRAY_ID), build_menu(&app, &menu)) {
                    let _ = tray.set_menu(Some(m));
                    let _ = tray.set_tooltip(Some(&menu.tooltip));
                }
                last_menu = Some(menu);
            }
            if let Some(b) = badge {
                if last_badge != Some(b) {
                    set_badge(&app, b);
                    last_badge = Some(b);
                }
            }
            tokio::time::sleep(Duration::from_secs(outside::POLL_SECS.max(outside::MIN_POLL_SECS))).await;
        }
    });
}

// ------------------------------------------------------------------------------------------------ links

pub fn on_link<R: tauri::Runtime>(app: &AppHandle<R>, url: &str) {
    show_main(app);
    tell_window(app, outside::route_link(url));
}

// ------------------------------------------------------------------------------------------------ a dropped model

/// A drop on the main window. The decision is `outside::decide_drop`; the import is `make::import_in`, the SAME door the
/// Make tab's "add a file from this computer" uses, so a hub reached through the relay refuses it in its own words
/// (`IMPORT_NEEDS_DIRECT`). Nothing else is uploaded.
pub fn on_drop<R: tauri::Runtime>(app: &AppHandle<R>, paths: Vec<std::path::PathBuf>) {
    // CHAT IS OPEN: the drop is for the message being written, any kind of file (`chat::stage_paths`), nothing imported.
    if crate::CHAT_TAKES_DROPS.load(std::sync::atomic::Ordering::SeqCst) {
        show_main(app);
        tell_window(app, Action::ChatFiles { staged: crate::chat::stage_paths(&paths) });
        return;
    }
    match outside::decide_drop(&paths) {
        outside::DropDecision::Refuse(sentence) => {
            show_main(app);
            tell_window(app, Action::refused(sentence));
        }
        outside::DropDecision::Import { path, file_name } => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                show_main(&app);
                tell_window(&app, Action::said(format!("Adding {file_name} to your Library...")));
                let name = file_name.clone();
                let read = tauri::async_runtime::spawn_blocking(move || -> Result<Vec<u8>, String> {
                    let unreadable = || "That file could not be read on this computer.".to_string();
                    if !outside::is_droppable_file(&path) {
                        return Err(unreadable());
                    }
                    let len = std::fs::metadata(&path).map_err(|_| unreadable())?.len();
                    if let Some(no) = outside::size_refusal(&name, len) {
                        return Err(no);
                    }
                    std::fs::read(&path).map_err(|_| unreadable())
                })
                .await
                .unwrap_or_else(|_| Err("That file could not be read on this computer.".to_string()));
                let outcome = match read {
                    Ok(bytes) => {
                        let state = app.state::<AppState>();
                        crate::make::import_in(&state, &file_name, bytes, &format!("desk-{:032x}", rand::random::<u128>())).await
                    }
                    Err(no) => Err(no),
                };
                tell_window(&app, match outcome {
                    Ok(arrived) => Action::Dropped { arrived },
                    Err(no) => Action::refused(no),
                });
            });
        }
    }
}
