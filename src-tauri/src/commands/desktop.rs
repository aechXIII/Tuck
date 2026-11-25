use std::sync::{Mutex, PoisonError};

use serde::{Deserialize, Serialize};
use tauri::window::{ProgressBarState, ProgressBarStatus};
use tauri::{Emitter, LogicalSize, UserAttentionType};

use crate::backend::protocol::PublicBackendError;

/// The layout is designed for at least this many CSS pixels.
pub(crate) const MIN_LAYOUT_WIDTH: f64 = 960.0;
pub(crate) const MIN_LAYOUT_HEIGHT: f64 = 640.0;

// the minimum tauri.conf.json gives the main window, until one is set here
static WINDOW_MIN_SIZE: Mutex<(f64, f64)> = Mutex::new((MIN_LAYOUT_WIDTH, MIN_LAYOUT_HEIGHT));

const MAX_NOTIFICATION_TITLE: usize = 120;
const MAX_NOTIFICATION_BODY: usize = 400;
const MAX_EXPORT_ID: usize = 64;

/// A finished export's notification buttons, as the action id sent back to the page and the label.
const EXPORT_ACTIONS: [(&str, &str); 2] = [
    ("copy-file", "Copy file"),
    ("show-in-folder", "Show in folder"),
];
const NOTIFICATION_ACTION_EVENT: &str = "notification-action";

/// A button pressed on a finished export's notification. The page does the rest, as it does for
/// its own Copy file and Show in folder, so the file and its checks stay where they are.
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
struct NotificationAction {
    action: &'static str,
    export_id: String,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum InterfaceSize {
    Compact,
    Default,
    Large,
}

impl InterfaceSize {
    pub fn zoom(self) -> f64 {
        1.0
    }

    /// The smallest window, in logical pixels, that still gives the page its minimum layout.
    pub fn min_window_size(self) -> (f64, f64) {
        (MIN_LAYOUT_WIDTH, MIN_LAYOUT_HEIGHT)
    }
}

/// Clears page zoom from older density settings and preserves the supported layout size.
#[tauri::command]
pub fn set_interface_size(
    window: tauri::WebviewWindow,
    size: InterfaceSize,
) -> Result<(), PublicBackendError> {
    let failed =
        |_| PublicBackendError::new("INTERNAL_ERROR", "Could not change the interface size.");
    keep_minimum_size(&window, size).map_err(failed)?;
    window.set_zoom(size.zoom()).map_err(failed)?;
    crate::platform::window_chrome::set_page_zoom(size.zoom());
    place_caption_overlay(&window);
    Ok(())
}

/// Keeps the window at least as large as the page's minimum layout. Also called as the window
/// is set up, since the page only asks again when the interface size isn't the default.
pub(crate) fn keep_minimum_size(
    window: &tauri::WebviewWindow,
    size: InterfaceSize,
) -> tauri::Result<()> {
    let scale = window.scale_factor()?;
    let (mut min_width, mut min_height) = size.min_window_size();
    let frame = minimum_frame(window, scale);
    let (mut outer_width, mut outer_height) = (min_width + frame.0, min_height + frame.1);
    // keep the minimum within the current screen's usable area
    if let Ok(Some(monitor)) = window.current_monitor() {
        let screen = monitor
            .work_area()
            .size
            .to_logical::<f64>(monitor.scale_factor());
        min_width = min_width.min(screen.width);
        min_height = min_height.min(screen.height);
        outer_width = outer_width.min(screen.width);
        outer_height = outer_height.min(screen.height);
    }
    let normal = !window.is_maximized().unwrap_or(false)
        && !window.is_fullscreen().unwrap_or(false)
        && !window.is_minimized().unwrap_or(false);
    // Windows applies a new minimum by setting the size again, which also restores a maximized
    // window, so the minimum only changes when it differs and the window is at its normal size
    let mut applied = WINDOW_MIN_SIZE
        .lock()
        .unwrap_or_else(PoisonError::into_inner);
    if normal && *applied != (outer_width, outer_height) {
        window.set_min_size(Some(LogicalSize::new(outer_width, outer_height)))?;
        *applied = (outer_width, outer_height);
    }
    drop(applied);
    let current = window.inner_size()?.to_logical::<f64>(scale);
    if normal && (current.width < min_width || current.height < min_height) {
        window.set_size(LogicalSize::new(
            current.width.max(min_width),
            current.height.max(min_height),
        ))?;
    }
    Ok(())
}

// tao gives a window without decorations its minimum as the outer size, but Windows keeps the
// resize borders around the page, so they are added back to keep the page at its minimum
#[cfg(windows)]
fn minimum_frame(window: &tauri::WebviewWindow, scale: f64) -> (f64, f64) {
    match (window.outer_size(), window.inner_size()) {
        (Ok(outer), Ok(inner)) => (
            f64::from(outer.width.saturating_sub(inner.width)) / scale,
            f64::from(outer.height.saturating_sub(inner.height)) / scale,
        ),
        _ => (0.0, 0.0),
    }
}

// GTK applies the minimum to the page itself
#[cfg(not(windows))]
fn minimum_frame(_window: &tauri::WebviewWindow, _scale: f64) -> (f64, f64) {
    (0.0, 0.0)
}

// clearing old page zoom also moves the maximize button under its Snap Layouts overlay
#[cfg(windows)]
fn place_caption_overlay(window: &tauri::WebviewWindow) {
    let target = window.as_ref().window();
    let _ = window.run_on_main_thread(move || {
        crate::platform::windows_caption::reposition(&target);
    });
}

#[cfg(not(windows))]
fn place_caption_overlay(_window: &tauri::WebviewWindow) {}

fn validate_notification(
    title: &str,
    body: &str,
    export_id: Option<&str>,
) -> Result<(), PublicBackendError> {
    let invalid = |text: &str, max: usize, lines: usize| {
        text.trim().is_empty()
            || text.chars().count() > max
            || text.chars().any(|c| c.is_control() && c != '\n')
            || text.lines().count() > lines
            || text.lines().any(|line| line.trim().is_empty())
    };
    // a body may name the file on one line and its size on the next
    if invalid(title, MAX_NOTIFICATION_TITLE, 1)
        || (!body.is_empty() && invalid(body, MAX_NOTIFICATION_BODY, 2))
    {
        return Err(PublicBackendError::new(
            "INVALID_REQUEST",
            "The notification text is empty, too long, or has control characters.",
        ));
    }
    if export_id.is_some_and(|id| {
        id.is_empty()
            || id.len() > MAX_EXPORT_ID
            || !id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    }) {
        return Err(PublicBackendError::new(
            "INVALID_REQUEST",
            "The notification names an export Tuck doesn't know.",
        ));
    }
    Ok(())
}

/// Shows a system notification, but only while Tuck isn't the focused window; when it is, the
/// queue's own status already says the same thing. Returns whether one was asked for. With an
/// export, the notification has Copy file and Show in folder, which come back to the page as
/// a `notification-action` event.
#[tauri::command]
pub fn notify_when_unfocused(
    window: tauri::WebviewWindow,
    title: String,
    body: String,
    export_id: Option<String>,
) -> Result<bool, PublicBackendError> {
    validate_notification(&title, &body, export_id.as_deref())?;
    if window.is_focused().unwrap_or(false) {
        return Ok(false);
    }
    let notification = system_notification(&window, &title, &body, export_id.is_some());
    // showing it talks to the notification server, and waiting for a click lasts as long as the
    // notification, so neither runs on the thread that called
    std::thread::Builder::new()
        .name("notification".into())
        .spawn(move || show_and_wait(notification, &window, export_id.as_deref()))
        .map_err(|_| {
            PublicBackendError::new("INTERNAL_ERROR", "Could not show the notification.")
        })?;
    Ok(true)
}

fn system_notification(
    window: &tauri::WebviewWindow,
    title: &str,
    body: &str,
    export_buttons: bool,
) -> notify_rust::Notification {
    let mut notification = notify_rust::Notification::new();
    notification.summary(title);
    // a Windows toast has a title and two lines under it, and only the second of those is the body
    #[cfg(windows)]
    match body.split_once('\n') {
        Some((first, second)) => {
            notification.subtitle(first).body(second);
        }
        None => {
            notification.body(body);
        }
    }
    #[cfg(not(windows))]
    notification.body(body);
    notification.auto_icon();
    if export_buttons {
        for (id, label) in EXPORT_ACTIONS {
            notification.action(id, label);
        }
    }
    // Windows shows a toast only for an app id it knows, which the installer registers; a build
    // run from its target folder keeps notify-rust's default instead
    #[cfg(windows)]
    if installed_build() {
        notification.app_id(&tauri::Manager::config(window).identifier);
    }
    #[cfg(not(windows))]
    let _ = window;
    notification
}

#[cfg(windows)]
fn installed_build() -> bool {
    let Ok(exe) = tauri::utils::platform::current_exe() else {
        return false;
    };
    let Some(folder) = exe.parent() else {
        return false;
    };
    !["debug", "release"].iter().any(|profile| {
        folder.file_name().is_some_and(|name| name == *profile)
            && folder
                .parent()
                .and_then(|parent| parent.file_name())
                .is_some_and(|name| name == "target")
    })
}

/// The action a pressed button stands for, only for a notification that had the buttons.
fn export_action(action: &str, export_id: Option<&str>) -> Option<NotificationAction> {
    let export_id = export_id?;
    let (action, _) = EXPORT_ACTIONS.into_iter().find(|(id, _)| *id == action)?;
    Some(NotificationAction {
        action,
        export_id: export_id.to_owned(),
    })
}

fn send_action(window: &tauri::WebviewWindow, action: &str, export_id: Option<&str>) {
    let Some(action) = export_action(action, export_id) else {
        return;
    };
    if let Err(error) = window.emit(NOTIFICATION_ACTION_EVENT, action) {
        eprintln!("could not pass on the notification button: {error}");
    }
}

// Windows reports a click only while the toast is on screen; once it has gone to the Action
// Center, the wait is over
#[cfg(windows)]
fn show_and_wait(
    notification: notify_rust::Notification,
    window: &tauri::WebviewWindow,
    export_id: Option<&str>,
) {
    let handle = match notification.show() {
        Ok(handle) => handle,
        Err(error) => {
            eprintln!("could not show the notification: {error}");
            return;
        }
    };
    let _ = handle.wait_for_response(|response: &notify_rust::NotificationResponse| {
        match response {
            // a click on the toast itself brings Tuck forward
            notify_rust::NotificationResponse::Default => {
                crate::commands::startup::bring_forward(window);
            }
            notify_rust::NotificationResponse::Action(action) => {
                send_action(window, action, export_id);
            }
            _ => {}
        }
    });
}

// the wait keeps the connection that sent the notification open, since GNOME takes a notification
// down once that connection closes; a server without buttons shows the text alone
#[cfg(not(windows))]
fn show_and_wait(
    notification: notify_rust::Notification,
    window: &tauri::WebviewWindow,
    export_id: Option<&str>,
) {
    let handle = match notification.show() {
        Ok(handle) => handle,
        Err(error) => {
            eprintln!("could not show the notification: {error}");
            return;
        }
    };
    handle.wait_for_action(|action| send_action(window, action, export_id));
}

/// What the taskbar button shows for the export queue.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum TaskbarProgress {
    None,
    Normal,
    Indeterminate,
    Paused,
    Error,
}

fn progress_bar_state(
    state: TaskbarProgress,
    progress: Option<u8>,
) -> Result<ProgressBarState, PublicBackendError> {
    if progress.is_some_and(|value| value > 100) {
        return Err(PublicBackendError::new(
            "INVALID_REQUEST",
            "Taskbar progress must be between 0 and 100.",
        ));
    }
    let progress = progress.map(u64::from);
    let (status, progress) = match state {
        TaskbarProgress::None => (ProgressBarStatus::None, None),
        TaskbarProgress::Normal => (ProgressBarStatus::Normal, Some(progress.unwrap_or(0))),
        TaskbarProgress::Indeterminate => (ProgressBarStatus::Indeterminate, None),
        // held exports keep their measured progress, drawn in the paused color
        TaskbarProgress::Paused => (ProgressBarStatus::Paused, Some(progress.unwrap_or(0))),
        // a failed batch fills the button red so it reads as finished, not stuck
        TaskbarProgress::Error => (ProgressBarStatus::Error, Some(progress.unwrap_or(100))),
    };
    Ok(ProgressBarState {
        status: Some(status),
        progress,
    })
}

/// Mirrors queue progress on the taskbar button. `flash` asks for attention once, and only
/// while Tuck is in the background. Linux shows this only on desktops with libunity.
#[tauri::command]
pub fn set_taskbar_progress(
    window: tauri::WebviewWindow,
    state: TaskbarProgress,
    progress: Option<u8>,
    flash: bool,
) -> Result<(), PublicBackendError> {
    let bar = progress_bar_state(state, progress)?;
    window.set_progress_bar(bar).map_err(|_| {
        PublicBackendError::new("INTERNAL_ERROR", "Could not update the taskbar progress.")
    })?;
    if flash && !window.is_focused().unwrap_or(false) {
        // the progress already shows the result, so a refused flash isn't worth an error
        let _ = window.request_user_attention(Some(UserAttentionType::Informational));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_parse_from_the_stored_setting_names_only() {
        for (name, size) in [
            ("compact", InterfaceSize::Compact),
            ("default", InterfaceSize::Default),
            ("large", InterfaceSize::Large),
        ] {
            assert_eq!(
                serde_json::from_value::<InterfaceSize>(serde_json::json!(name)).unwrap(),
                size
            );
        }
        for name in ["Large", "huge", "", "1.5"] {
            assert!(serde_json::from_value::<InterfaceSize>(serde_json::json!(name)).is_err());
        }
    }

    #[test]
    fn the_minimum_window_keeps_the_layout_at_960_by_640() {
        for size in [
            InterfaceSize::Compact,
            InterfaceSize::Default,
            InterfaceSize::Large,
        ] {
            assert_eq!(size.min_window_size(), (960.0, 640.0));
        }
    }

    #[test]
    fn density_never_changes_page_zoom() {
        for size in [
            InterfaceSize::Compact,
            InterfaceSize::Default,
            InterfaceSize::Large,
        ] {
            assert_eq!(size.zoom(), 1.0);
        }
    }

    #[test]
    fn notification_text_is_checked() {
        assert!(validate_notification("Exports finished", "3 videos saved", None).is_ok());
        assert!(validate_notification("Exports finished", "", None).is_ok());
        assert!(validate_notification("", "body", None).is_err());
        assert!(validate_notification("   ", "body", None).is_err());
        assert!(validate_notification("Title\u{0007}", "body", None).is_err());
        assert!(
            validate_notification("Title", &"a".repeat(MAX_NOTIFICATION_BODY + 1), None).is_err()
        );
    }

    #[test]
    fn a_finished_export_names_its_file_and_size_on_two_lines() {
        let body = "Clip_tucked.mp4\n9.8 MB, was 289.8 MB";
        assert!(validate_notification("Export finished", body, Some("3f2a9c1b7d40")).is_ok());
        assert!(validate_notification("Export\nfinished", "body", None).is_err());
        assert!(validate_notification("Title", "one\ntwo\nthree", None).is_err());
        assert!(validate_notification("Title", "one\n\ntwo", None).is_err());
        assert!(validate_notification("Title", "one\r\ntwo", None).is_err());
    }

    #[test]
    fn only_a_plain_export_id_gets_buttons() {
        assert!(validate_notification("Title", "body", Some("3f2a9c1b7d40")).is_ok());
        assert!(validate_notification("Title", "body", Some("")).is_err());
        assert!(validate_notification("Title", "body", Some("../x")).is_err());
        assert!(validate_notification("Title", "body", Some("a b")).is_err());
        assert!(
            validate_notification("Title", "body", Some(&"a".repeat(MAX_EXPORT_ID + 1))).is_err()
        );
    }

    #[test]
    fn a_pressed_button_becomes_the_page_action_for_its_export() {
        assert_eq!(
            export_action("copy-file", Some("3f2a9c1b7d40")),
            Some(NotificationAction {
                action: "copy-file",
                export_id: "3f2a9c1b7d40".to_owned()
            })
        );
        assert_eq!(
            export_action("show-in-folder", Some("3f2a9c1b7d40")).map(|action| action.action),
            Some("show-in-folder")
        );
        // a click on the notification itself, a close, and buttons nobody offered do nothing
        assert_eq!(export_action("default", Some("3f2a9c1b7d40")), None);
        assert_eq!(export_action("__closed", Some("3f2a9c1b7d40")), None);
        assert_eq!(export_action("delete", Some("3f2a9c1b7d40")), None);
        assert_eq!(export_action("copy-file", None), None);
        let payload =
            serde_json::to_value(export_action("copy-file", Some("abc")).unwrap()).unwrap();
        assert_eq!(
            payload,
            serde_json::json!({ "action": "copy-file", "exportId": "abc" })
        );
    }

    #[test]
    fn taskbar_states_parse_from_their_names_only() {
        for (name, state) in [
            ("none", TaskbarProgress::None),
            ("normal", TaskbarProgress::Normal),
            ("indeterminate", TaskbarProgress::Indeterminate),
            ("paused", TaskbarProgress::Paused),
            ("error", TaskbarProgress::Error),
        ] {
            assert_eq!(
                serde_json::from_value::<TaskbarProgress>(serde_json::json!(name)).unwrap(),
                state
            );
        }
        for name in ["Normal", "Paused", ""] {
            assert!(serde_json::from_value::<TaskbarProgress>(serde_json::json!(name)).is_err());
        }
    }

    #[test]
    fn taskbar_progress_maps_to_the_native_bar() {
        let bar = progress_bar_state(TaskbarProgress::Normal, Some(42)).unwrap();
        assert!(matches!(bar.status, Some(ProgressBarStatus::Normal)));
        assert_eq!(bar.progress, Some(42));

        let bar = progress_bar_state(TaskbarProgress::Indeterminate, Some(42)).unwrap();
        assert!(matches!(bar.status, Some(ProgressBarStatus::Indeterminate)));
        assert_eq!(bar.progress, None);

        let bar = progress_bar_state(TaskbarProgress::Paused, Some(42)).unwrap();
        assert!(matches!(bar.status, Some(ProgressBarStatus::Paused)));
        assert_eq!(bar.progress, Some(42));

        let bar = progress_bar_state(TaskbarProgress::Error, None).unwrap();
        assert!(matches!(bar.status, Some(ProgressBarStatus::Error)));
        assert_eq!(bar.progress, Some(100));

        let bar = progress_bar_state(TaskbarProgress::None, Some(10)).unwrap();
        assert!(matches!(bar.status, Some(ProgressBarStatus::None)));
        assert_eq!(bar.progress, None);

        assert!(progress_bar_state(TaskbarProgress::Normal, Some(101)).is_err());
    }
}
