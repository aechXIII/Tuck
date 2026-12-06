use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::backend::{BackendState, PublicBackendError};

// matches the sidecar's own limit, which checks the request again
const MAX_JOIN_VIDEOS: usize = 100;

/// The generic Send To shortcuts Tuck can manage. Serde rejects any other
/// value before a request reaches the sidecar.
#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SendToKind {
    Open,
    Compress,
    Upscale,
    Cut,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum TimelineFrameMode {
    Center,
    Whole,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(tag = "command", content = "payload", rename_all = "snake_case")]
pub enum BackendCommand {
    Health,
    ListLuts,
    ClearLutHistory,
    LoadLut {
        path: String,
    },
    ProbeFile {
        path: String,
    },
    ProbeAudioFile {
        path: String,
    },
    GetWaveform {
        path: String,
        // a video's second audio track is 1; the first is asked for without it
        #[serde(default, skip_serializing_if = "Option::is_none")]
        track: Option<u32>,
    },
    GetThumbnail {
        path: String,
    },
    CheckSourceTracks {
        path: String,
    },
    GetTimelineFrames {
        path: String,
        start: f64,
        step: f64,
        count: u8,
        mode: TimelineFrameMode,
        exact: bool,
    },
    ExportFrame {
        request: Value,
    },
    GetMediaUrl {
        path: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        track: Option<u32>,
    },
    ReleaseMediaToken {
        token: String,
    },
    LoadSavedEdits {
        path: String,
    },
    SaveEdits {
        path: String,
        edits: Value,
    },
    ClearSavedEdits {
        path: String,
    },
    AnalyzeCut {
        path: String,
        work_id: String,
        // a read ahead for a video that isn't on screen; it waits behind the one that is
        #[serde(default, skip_serializing_if = "std::ops::Not::not")]
        background: bool,
        // Read keyframes again: read the file even when an earlier read of it is kept
        #[serde(default, skip_serializing_if = "std::ops::Not::not")]
        again: bool,
    },
    GetCutAnalysis {
        path: String,
        // a long keyframe list arrives in pages; the sidecar validates the pair
        #[serde(default, skip_serializing_if = "Option::is_none")]
        keyframes_revision: Option<u64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        keyframes_from: Option<u64>,
    },
    CancelCutWork {
        work_id: String,
    },
    /// joins Library videos, in this order, into one new file beside the first one
    JoinVideos {
        paths: Vec<String>,
        work_id: String,
    },
    GetJoin {
        work_id: String,
    },
    CancelJoin {
        work_id: String,
    },
    CreatePlan {
        request: Value,
    },
    /// encodes a few short pieces of a Quality export to estimate its size; a newer one stops it
    EstimateSize {
        request: Value,
    },
    CancelSizeEstimate,
    /// Save as GIF: makes the GIF the dialog shows; a newer one stops it
    MakeGifPreview {
        request: Value,
    },
    /// stops the preview being made and removes the one shown, as the dialog closes
    CancelGifPreview,
    /// Compare: a few seconds of the export from a place in it; a newer one stops it
    MakeComparePreview {
        request: Value,
    },
    /// how much of Motionade's preview is made, and what of it is ready to show
    ComparePreviewProgress,
    /// stops making more of Motionade's preview and keeps what is ready
    StopComparePreview,
    /// stops the piece being made and removes the one shown, as Compare turns off
    CancelComparePreview,
    EnqueueGif {
        request: Value,
    },
    /// the native player's preview mix for an export request
    CompilePreviewMix {
        request: Value,
    },
    EnqueueWithOptions {
        request: Value,
    },
    EnqueueBatch {
        requests: Value,
    },
    GetQueueState,
    CancelItem {
        item_id: String,
    },
    RemoveItem {
        item_id: String,
    },
    CancelAllItems,
    ClearCompleted,
    /// completed and canceled exports; failed ones stay for a retry
    ClearFinished,
    RetryAllItems,
    /// exports brought back paused from an earlier run
    ResumeExports,
    /// holds the running export where it is until ContinueExports
    PauseExports,
    ContinueExports,
    MoveItem {
        item_id: String,
        new_index: i64,
    },
    RetryItem {
        item_id: String,
    },
    StopAfterCurrent,
    GetDiagnostics {
        context: Option<Value>,
    },
    GetStoragePaths,
    GetSettings,
    SaveSettings {
        settings: Value,
    },
    RefreshEncoders,
    CheckTenBit {
        encoder: String,
    },
    ExportSettingsToFile {
        path: String,
    },
    ImportSettingsFromFile {
        path: String,
    },
    ResetSettings,
    GetProfilesJson,
    CreateProfile {
        profile: Value,
    },
    UpdateProfile {
        profile_id: String,
        profile: Value,
    },
    DeleteProfile {
        profile_id: String,
    },
    DuplicateProfile {
        profile_id: String,
    },
    ImportProfilesFromFile {
        path: String,
    },
    ImportMotionadeSettings {
        path: String,
    },
    FindMotionadeSettings,
    SettingsCode {
        task: String,
        settings: Value,
        name: String,
    },
    ImportSettingsCode {
        text: String,
    },
    AddSettingsCode {
        text: String,
        base_profile_id: String,
    },
    ProfileSettingsCode {
        profile_id: String,
    },
    AddMotionadeProfiles {
        items: Value,
        base_profile_id: String,
    },
    ExportProfileToFile {
        path: String,
        profile_id: String,
    },
    // the shortcut target is always resolved natively, never named by the webview
    InstallGenericSendto {
        kind: SendToKind,
    },
    RemoveGenericSendto {
        kind: SendToKind,
    },
    RepairGenericSendto {
        kind: SendToKind,
    },
    InstallProfileSendto {
        profile_id: String,
        action: Option<String>,
    },
    RemoveProfileSendto {
        profile_id: String,
    },
    RepairProfileSendto {
        profile_id: String,
        action: Option<String>,
    },
    ListSendtoShortcuts,
}

impl BackendCommand {
    fn is_send_to_command(&self) -> bool {
        matches!(
            self,
            Self::InstallGenericSendto { .. }
                | Self::RemoveGenericSendto { .. }
                | Self::RepairGenericSendto { .. }
                | Self::InstallProfileSendto { .. }
                | Self::RemoveProfileSendto { .. }
                | Self::RepairProfileSendto { .. }
                | Self::ListSendtoShortcuts
        )
    }

    pub fn to_sidecar_request(&self, request_id: &str) -> Result<Value, PublicBackendError> {
        let (method, params) = match self {
            Self::ListLuts => ("list_luts", json!({})),
            Self::ClearLutHistory => ("clear_lut_history", json!({})),
            Self::LoadLut { path } => ("load_lut", json!({ "path": path })),
            Self::Health => ("health", json!({})),
            Self::ProbeFile { path } => ("probe_file", json!({ "path": path })),
            Self::ProbeAudioFile { path } => ("probe_audio_file", json!({ "path": path })),
            Self::GetWaveform { path, track } => {
                let mut payload = json!({ "path": path });
                if let Some(track) = track {
                    payload["track"] = json!(track);
                }
                ("get_waveform", payload)
            }
            Self::GetThumbnail { path } => ("get_thumbnail", json!({ "path": path })),
            Self::CheckSourceTracks { path } => ("check_source_tracks", json!({ "path": path })),
            Self::GetTimelineFrames {
                path,
                start,
                step,
                count,
                mode,
                exact,
            } => {
                if !start.is_finite()
                    || *start < 0.0
                    || !step.is_finite()
                    || *step <= 0.0
                    || !(1..=32).contains(count)
                {
                    return Err(PublicBackendError::new(
                        "INVALID_REQUEST",
                        "Timeline picture parameters are invalid.",
                    ));
                }
                (
                    "get_timeline_frames",
                    json!({"path": path, "start": start, "step": step,
                                             "count": count, "mode": mode, "exact": exact}),
                )
            }
            Self::ExportFrame { request } => ("export_frame", json!({ "request": request })),
            Self::GetMediaUrl { path, track } => {
                let mut payload = json!({ "path": path });
                if let Some(track) = track {
                    payload["track"] = json!(track);
                }
                ("get_media_url", payload)
            }
            Self::ReleaseMediaToken { token } => ("release_media_token", json!({ "token": token })),
            Self::LoadSavedEdits { path } => ("load_saved_edits", json!({ "path": path })),
            Self::SaveEdits { path, edits } => {
                ("save_edits", json!({ "path": path, "edits": edits }))
            }
            Self::ClearSavedEdits { path } => ("clear_saved_edits", json!({ "path": path })),
            Self::AnalyzeCut {
                path,
                work_id,
                background,
                again,
            } => {
                let mut payload = json!({ "path": path, "work_id": work_id });
                if *background {
                    payload["background"] = json!(true);
                }
                if *again {
                    payload["again"] = json!(true);
                }
                ("analyze_cut", payload)
            }
            Self::GetCutAnalysis {
                path,
                keyframes_revision,
                keyframes_from,
            } => {
                let mut payload = json!({ "path": path });
                if let Some(revision) = keyframes_revision {
                    payload["keyframes_revision"] = json!(revision);
                }
                if let Some(from) = keyframes_from {
                    payload["keyframes_from"] = json!(from);
                }
                ("get_cut_analysis", payload)
            }
            Self::CancelCutWork { work_id } => ("cancel_cut_work", json!({ "work_id": work_id })),
            Self::JoinVideos { paths, work_id } => {
                if !(2..=MAX_JOIN_VIDEOS).contains(&paths.len()) {
                    return Err(PublicBackendError::new(
                        "INVALID_REQUEST",
                        "Choose between 2 and 100 videos to join.",
                    ));
                }
                ("join_videos", json!({ "paths": paths, "work_id": work_id }))
            }
            Self::GetJoin { work_id } => ("get_join", json!({ "work_id": work_id })),
            Self::CancelJoin { work_id } => ("cancel_join", json!({ "work_id": work_id })),
            Self::CreatePlan { request } => ("create_plan", json!({ "request": request })),
            Self::EstimateSize { request } => ("estimate_size", json!({ "request": request })),
            Self::CancelSizeEstimate => ("cancel_size_estimate", json!({})),
            Self::MakeGifPreview { request } => ("make_gif_preview", json!({ "request": request })),
            Self::CancelGifPreview => ("cancel_gif_preview", json!({})),
            Self::MakeComparePreview { request } => {
                ("make_compare_preview", json!({ "request": request }))
            }
            Self::ComparePreviewProgress => ("compare_preview_progress", json!({})),
            Self::StopComparePreview => ("stop_compare_preview", json!({})),
            Self::CancelComparePreview => ("cancel_compare_preview", json!({})),
            Self::EnqueueGif { request } => ("enqueue_gif", json!({ "request": request })),
            Self::CompilePreviewMix { request } => {
                ("compile_preview_mix", json!({ "request": request }))
            }
            Self::EnqueueWithOptions { request } => {
                ("enqueue_with_options", json!({ "request": request }))
            }
            Self::EnqueueBatch { requests } => ("enqueue_batch", json!({ "requests": requests })),
            Self::GetQueueState => ("get_queue_state", json!({})),
            Self::CancelItem { item_id } => ("cancel_item", json!({ "item_id": item_id })),
            Self::RemoveItem { item_id } => ("remove_item", json!({ "item_id": item_id })),
            Self::CancelAllItems => ("cancel_all_items", json!({})),
            Self::ClearCompleted => ("clear_completed", json!({})),
            Self::ClearFinished => ("clear_finished", json!({})),
            Self::RetryAllItems => ("retry_all_items", json!({})),
            Self::ResumeExports => ("resume_exports", json!({})),
            Self::PauseExports => ("pause_exports", json!({})),
            Self::ContinueExports => ("continue_exports", json!({})),
            Self::MoveItem { item_id, new_index } => (
                "move_item",
                json!({ "item_id": item_id, "new_index": new_index }),
            ),
            Self::RetryItem { item_id } => ("retry_item", json!({ "item_id": item_id })),
            Self::StopAfterCurrent => ("stop_after_current", json!({})),
            Self::GetDiagnostics { context } => {
                if let Some(ctx) = context {
                    ("get_diagnostics", json!({ "context": ctx }))
                } else {
                    ("get_diagnostics", json!({}))
                }
            }
            Self::GetStoragePaths => ("get_storage_paths", json!({})),
            Self::GetSettings => ("get_settings", json!({})),
            Self::SaveSettings { settings } => ("save_settings", json!({ "settings": settings })),
            Self::RefreshEncoders => ("refresh_encoders", json!({})),
            Self::CheckTenBit { encoder } => ("check_ten_bit", json!({ "encoder": encoder })),
            Self::ExportSettingsToFile { path } => {
                ("export_settings_to_file", json!({ "path": path }))
            }
            Self::ImportSettingsFromFile { path } => {
                ("import_settings_from_file", json!({ "path": path }))
            }
            Self::ResetSettings => ("reset_settings", json!({})),
            Self::GetProfilesJson => ("get_profiles_json", json!({})),
            Self::CreateProfile { profile } => ("create_profile", json!({ "profile": profile })),
            Self::UpdateProfile {
                profile_id,
                profile,
            } => (
                "update_profile",
                json!({ "profile_id": profile_id, "profile": profile }),
            ),
            Self::DeleteProfile { profile_id } => {
                ("delete_profile", json!({ "profile_id": profile_id }))
            }
            Self::DuplicateProfile { profile_id } => {
                ("duplicate_profile", json!({ "profile_id": profile_id }))
            }
            Self::ImportProfilesFromFile { path } => {
                ("import_profiles_from_file", json!({ "path": path }))
            }
            Self::ImportMotionadeSettings { path } => {
                ("import_motionade_settings", json!({ "path": path }))
            }
            Self::FindMotionadeSettings => ("find_motionade_settings", json!({})),
            Self::SettingsCode {
                task,
                settings,
                name,
            } => (
                "settings_code",
                json!({ "task": task, "settings": settings, "name": name }),
            ),
            Self::ImportSettingsCode { text } => ("import_settings_code", json!({ "text": text })),
            Self::AddSettingsCode {
                text,
                base_profile_id,
            } => (
                "add_settings_code",
                json!({ "text": text, "base_profile_id": base_profile_id }),
            ),
            Self::ProfileSettingsCode { profile_id } => {
                ("profile_settings_code", json!({ "profile_id": profile_id }))
            }
            Self::AddMotionadeProfiles {
                items,
                base_profile_id,
            } => (
                "add_motionade_profiles",
                json!({ "items": items, "base_profile_id": base_profile_id }),
            ),
            Self::ExportProfileToFile { path, profile_id } => (
                "export_profile_to_file",
                json!({ "path": path, "profile_id": profile_id }),
            ),
            Self::InstallGenericSendto { kind } => {
                ("install_generic_sendto", json!({ "kind": kind }))
            }
            Self::RemoveGenericSendto { kind } => {
                ("remove_generic_sendto", json!({ "kind": kind }))
            }
            Self::RepairGenericSendto { kind } => {
                ("repair_generic_sendto", json!({ "kind": kind }))
            }
            Self::InstallProfileSendto { profile_id, action } => (
                "install_profile_sendto",
                profile_sendto_params(profile_id, action.as_deref()),
            ),
            Self::RemoveProfileSendto { profile_id } => {
                ("remove_profile_sendto", json!({ "profile_id": profile_id }))
            }
            Self::RepairProfileSendto { profile_id, action } => (
                "repair_profile_sendto",
                profile_sendto_params(profile_id, action.as_deref()),
            ),
            Self::ListSendtoShortcuts => ("list_sendto_shortcuts", json!({})),
        };
        crate::backend::protocol::request_frame(request_id, method, params)
    }
}

fn profile_sendto_params(profile_id: &str, action: Option<&str>) -> Value {
    let mut params = serde_json::Map::new();
    params.insert("profile_id".into(), json!(profile_id));
    if let Some(action) = action {
        params.insert("action".into(), json!(action));
    }
    Value::Object(params)
}

#[tauri::command]
pub async fn backend_request(
    state: tauri::State<'_, BackendState>,
    command: BackendCommand,
) -> Result<Value, PublicBackendError> {
    reject_unsupported_backend_command(
        &command,
        &crate::platform::current_capabilities().platform,
    )?;
    state.request(command).await
}

fn reject_unsupported_backend_command(
    command: &BackendCommand,
    platform: &str,
) -> Result<(), PublicBackendError> {
    if platform == "linux" && command.is_send_to_command() {
        return Err(PublicBackendError::new(
            "UNSUPPORTED_OPERATION",
            "Send To integration is not supported on Linux.",
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn found_motionade_settings_reach_the_sidecar() {
        let find: BackendCommand =
            serde_json::from_value(json!({ "command": "find_motionade_settings" }))
                .expect("finding settings is allowlisted");
        let envelope = find.to_sidecar_request("find-1").unwrap();
        assert_eq!(envelope["method"], "find_motionade_settings");
        assert_eq!(envelope["params"], json!({}));
        let items = json!([{ "path": "H:/smoothie-rs/recipes/cs.ini", "name": "Smoothie CS" }]);
        let add: BackendCommand = serde_json::from_value(json!({
            "command": "add_motionade_profiles",
            "payload": { "items": items, "base_profile_id": "motionade-quality" },
        }))
        .expect("adding found settings is allowlisted");
        let envelope = add.to_sidecar_request("add-1").unwrap();
        assert_eq!(envelope["method"], "add_motionade_profiles");
        assert_eq!(
            envelope["params"],
            json!({ "items": items, "base_profile_id": "motionade-quality" })
        );
    }

    #[test]
    fn settings_codes_reach_the_sidecar() {
        let settings = json!({ "schema_version": 1 });
        let make: BackendCommand = serde_json::from_value(json!({
            "command": "settings_code",
            "payload": { "task": "motionade", "settings": settings, "name": "CS2 montage" },
        }))
        .expect("making a code is allowlisted");
        let envelope = make.to_sidecar_request("code-1").unwrap();
        assert_eq!(envelope["method"], "settings_code");
        assert_eq!(
            envelope["params"],
            json!({ "task": "motionade", "settings": settings, "name": "CS2 montage" })
        );
        let read: BackendCommand = serde_json::from_value(json!({
            "command": "import_settings_code",
            "payload": { "text": "TuckCS2MontageM1abc" },
        }))
        .expect("reading a code is allowlisted");
        let envelope = read.to_sidecar_request("code-2").unwrap();
        assert_eq!(envelope["method"], "import_settings_code");
        assert_eq!(envelope["params"], json!({ "text": "TuckCS2MontageM1abc" }));
        let add: BackendCommand = serde_json::from_value(json!({
            "command": "add_settings_code",
            "payload": { "text": "TuckCS2MontageM1abc", "base_profile_id": "motionade-quality-18" },
        }))
        .expect("adding a code as a profile is allowlisted");
        let envelope = add.to_sidecar_request("code-4").unwrap();
        assert_eq!(envelope["method"], "add_settings_code");
        assert_eq!(
            envelope["params"],
            json!({ "text": "TuckCS2MontageM1abc", "base_profile_id": "motionade-quality-18" })
        );
        let saved: BackendCommand = serde_json::from_value(json!({
            "command": "profile_settings_code",
            "payload": { "profile_id": "discord-20" },
        }))
        .expect("a saved profile's code is allowlisted");
        let envelope = saved.to_sidecar_request("code-3").unwrap();
        assert_eq!(envelope["method"], "profile_settings_code");
        assert_eq!(envelope["params"], json!({ "profile_id": "discord-20" }));
    }

    #[test]
    fn size_estimates_reach_the_sidecar_and_cancel_takes_no_payload() {
        let request = json!({ "source": "clip.mp4", "rate_control_method": "crf", "crf": 23 });
        let estimate: BackendCommand = serde_json::from_value(
            json!({ "command": "estimate_size", "payload": { "request": request } }),
        )
        .expect("estimate is allowlisted");
        let envelope = estimate.to_sidecar_request("estimate-1").unwrap();
        assert_eq!(envelope["method"], "estimate_size");
        assert_eq!(envelope["params"]["request"], request);
        let cancel: BackendCommand =
            serde_json::from_value(json!({ "command": "cancel_size_estimate" })).unwrap();
        let envelope = cancel.to_sidecar_request("estimate-2").unwrap();
        assert_eq!(envelope["method"], "cancel_size_estimate");
        assert_eq!(envelope["params"], json!({}));
    }

    #[test]
    fn gif_requests_reach_the_sidecar_and_cancel_takes_no_payload() {
        let request = json!({ "plan": { "source": "clip.mp4" }, "gif": { "width": 480 } });
        for (command, method) in [
            ("make_gif_preview", "make_gif_preview"),
            ("enqueue_gif", "enqueue_gif"),
        ] {
            let parsed: BackendCommand = serde_json::from_value(
                json!({ "command": command, "payload": { "request": request } }),
            )
            .expect("GIF requests are allowlisted");
            let envelope = parsed.to_sidecar_request("gif-1").unwrap();
            assert_eq!(envelope["method"], method);
            assert_eq!(envelope["params"]["request"], request);
        }
        let cancel: BackendCommand =
            serde_json::from_value(json!({ "command": "cancel_gif_preview" })).unwrap();
        let envelope = cancel.to_sidecar_request("gif-2").unwrap();
        assert_eq!(envelope["method"], "cancel_gif_preview");
        assert_eq!(envelope["params"], json!({}));
    }

    #[test]
    fn compare_requests_reach_the_sidecar_and_cancel_takes_no_payload() {
        let request = json!({ "plan": { "source": "clip.mp4" }, "at": 4.5 });
        let parsed: BackendCommand = serde_json::from_value(
            json!({ "command": "make_compare_preview", "payload": { "request": request } }),
        )
        .expect("Compare is allowlisted");
        let envelope = parsed.to_sidecar_request("compare-1").unwrap();
        assert_eq!(envelope["method"], "make_compare_preview");
        assert_eq!(envelope["params"]["request"], request);
        let cancel: BackendCommand =
            serde_json::from_value(json!({ "command": "cancel_compare_preview" })).unwrap();
        let envelope = cancel.to_sidecar_request("compare-2").unwrap();
        assert_eq!(envelope["method"], "cancel_compare_preview");
        assert_eq!(envelope["params"], json!({}));
        let progress: BackendCommand =
            serde_json::from_value(json!({ "command": "compare_preview_progress" })).unwrap();
        let envelope = progress.to_sidecar_request("compare-3").unwrap();
        assert_eq!(envelope["method"], "compare_preview_progress");
        assert_eq!(envelope["params"], json!({}));
        let stop: BackendCommand =
            serde_json::from_value(json!({ "command": "stop_compare_preview" })).unwrap();
        let envelope = stop.to_sidecar_request("compare-4").unwrap();
        assert_eq!(envelope["method"], "stop_compare_preview");
        assert_eq!(envelope["params"], json!({}));
    }

    #[test]
    fn saved_edits_reach_the_sidecar_unchanged() {
        let edits = json!({ "version": 1, "markers": [2.5] });
        let save: BackendCommand = serde_json::from_value(json!({
            "command": "save_edits",
            "payload": { "path": "C:/a.mp4", "edits": edits },
        }))
        .unwrap();
        let envelope = save.to_sidecar_request("edits-1").unwrap();
        assert_eq!(envelope["method"], "save_edits");
        assert_eq!(
            envelope["params"],
            json!({ "path": "C:/a.mp4", "edits": edits })
        );
        let forget: BackendCommand = serde_json::from_value(json!({
            "command": "save_edits",
            "payload": { "path": "C:/a.mp4", "edits": null },
        }))
        .unwrap();
        assert_eq!(
            forget.to_sidecar_request("edits-2").unwrap()["params"]["edits"],
            Value::Null
        );
        for command in ["load_saved_edits", "clear_saved_edits"] {
            let call: BackendCommand = serde_json::from_value(
                json!({ "command": command, "payload": { "path": "C:/a.mp4" } }),
            )
            .unwrap();
            assert_eq!(
                call.to_sidecar_request("edits-3").unwrap()["method"],
                command
            );
            assert!(
                serde_json::from_value::<BackendCommand>(json!({ "command": command })).is_err()
            );
        }
    }

    #[test]
    fn ten_bit_check_names_its_encoder() {
        let check: BackendCommand = serde_json::from_value(
            json!({ "command": "check_ten_bit", "payload": { "encoder": "hevc_vaapi" } }),
        )
        .expect("10-bit check is allowlisted");
        let envelope = check.to_sidecar_request("ten-bit").unwrap();
        assert_eq!(envelope["method"], "check_ten_bit");
        assert_eq!(envelope["params"], json!({ "encoder": "hevc_vaapi" }));
        assert!(
            serde_json::from_value::<BackendCommand>(json!({ "command": "check_ten_bit" }))
                .is_err()
        );
    }

    #[test]
    fn whole_queue_actions_take_no_payload() {
        for (command, method) in [
            ("clear_finished", "clear_finished"),
            ("retry_all_items", "retry_all_items"),
            ("resume_exports", "resume_exports"),
            ("pause_exports", "pause_exports"),
            ("continue_exports", "continue_exports"),
        ] {
            let parsed: BackendCommand = serde_json::from_value(json!({ "command": command }))
                .expect("queue action is allowlisted");
            let request = parsed.to_sidecar_request("queue").unwrap();
            assert_eq!(request["method"], method);
            assert_eq!(request["params"], json!({}));
        }
    }

    #[test]
    fn timeline_frames_validate_and_forward_the_source_grid() {
        let params = json!({"path": "clip.mp4", "start": 4.0, "step": 0.25,
                           "count": 16, "mode": "center", "exact": true});
        let command = serde_json::from_value::<BackendCommand>(json!({
            "command": "get_timeline_frames", "payload": params
        }));
        assert!(
            command.is_ok(),
            "timeline frames command must be allowlisted"
        );
        let request = command.unwrap().to_sidecar_request("timeline").unwrap();
        assert_eq!(request["params"], params);
        for (field, value) in [
            ("start", json!(-1)),
            ("step", json!(0)),
            ("count", json!(33)),
            ("count", json!(true)),
            ("mode", json!("other")),
            ("exact", json!(1)),
        ] {
            let mut invalid = params.clone();
            invalid[field] = value;
            let parsed = serde_json::from_value::<BackendCommand>(json!({
                "command": "get_timeline_frames", "payload": invalid
            }));
            assert!(parsed.is_err() || parsed.unwrap().to_sidecar_request("bad").is_err());
        }
    }

    #[test]
    fn frame_export_forwards_the_request_without_changing_its_fields() {
        let payload = json!({
            "source": "/media/recording.mp4", "output": "/pictures/frame.png", "time": 5.75,
            "transform": {"rotation": 90}, "lut": {"enabled": false}
        });
        let command: BackendCommand = serde_json::from_value(json!({
            "command": "export_frame", "payload": {"request": payload}
        }))
        .expect("frame export is allowlisted");
        let request = command.to_sidecar_request("frame-1").unwrap();
        assert_eq!(request["method"], "export_frame");
        assert_eq!(request["params"], json!({"request": payload}));
        assert!(serde_json::from_value::<BackendCommand>(json!({
            "command": "export_frame", "payload": {}
        }))
        .is_err());
    }

    #[test]
    fn linux_rejects_every_send_to_command_before_sidecar_ipc() {
        let commands = [
            BackendCommand::InstallGenericSendto {
                kind: SendToKind::Open,
            },
            BackendCommand::RemoveGenericSendto {
                kind: SendToKind::Compress,
            },
            BackendCommand::RepairGenericSendto {
                kind: SendToKind::Cut,
            },
            BackendCommand::InstallProfileSendto {
                profile_id: "profile-1".into(),
                action: None,
            },
            BackendCommand::RemoveProfileSendto {
                profile_id: "profile-1".into(),
            },
            BackendCommand::RepairProfileSendto {
                profile_id: "profile-1".into(),
                action: None,
            },
            BackendCommand::ListSendtoShortcuts,
        ];

        for command in commands {
            assert_eq!(
                reject_unsupported_backend_command(&command, "linux")
                    .expect_err("Linux must reject Send To IPC")
                    .code,
                "UNSUPPORTED_OPERATION"
            );
        }
    }

    #[test]
    fn windows_keeps_send_to_commands_available() {
        assert!(reject_unsupported_backend_command(
            &BackendCommand::RemoveGenericSendto {
                kind: SendToKind::Open
            },
            "windows"
        )
        .is_ok());
    }

    #[test]
    fn generic_send_to_commands_carry_an_allowlisted_kind() {
        for (command, method) in [
            ("install_generic_sendto", "install_generic_sendto"),
            ("remove_generic_sendto", "remove_generic_sendto"),
            ("repair_generic_sendto", "repair_generic_sendto"),
        ] {
            for kind in ["open", "compress", "upscale", "cut"] {
                let parsed: BackendCommand =
                    serde_json::from_value(json!({"command": command, "payload": {"kind": kind}}))
                        .expect("allowlisted kind");
                let request = parsed.to_sidecar_request("kind").unwrap();
                assert_eq!(request["method"], method);
                assert_eq!(request["params"], json!({ "kind": kind }));
            }
        }
    }

    #[test]
    fn generic_send_to_commands_reject_other_kinds() {
        for payload in [
            json!({}),
            json!({"kind": "trim"}),
            json!({"kind": "Open"}),
            json!({"kind": 1}),
            json!({"kind": null}),
        ] {
            for command in [
                "install_generic_sendto",
                "remove_generic_sendto",
                "repair_generic_sendto",
            ] {
                assert!(
                    serde_json::from_value::<BackendCommand>(
                        json!({"command": command, "payload": payload.clone()})
                    )
                    .is_err(),
                    "{command} accepted {payload}"
                );
            }
        }
    }

    #[test]
    fn a_read_ahead_is_forwarded_only_when_asked_for() {
        let ahead = serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w1", "background": true},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(
            ahead["params"],
            json!({"path": "/media/a.mp4", "work_id": "w1", "background": true})
        );
        let shown = serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w2"},
        }))
        .unwrap()
        .to_sidecar_request("r2")
        .unwrap();
        assert_eq!(
            shown["params"],
            json!({"path": "/media/a.mp4", "work_id": "w2"})
        );
        assert!(serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w3", "background": "yes"},
        }))
        .is_err());
    }

    #[test]
    fn reading_keyframes_again_is_forwarded_only_when_asked_for() {
        let again = serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w1", "again": true},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(
            again["params"],
            json!({"path": "/media/a.mp4", "work_id": "w1", "again": true})
        );
        let plain = serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w2", "again": false},
        }))
        .unwrap()
        .to_sidecar_request("r2")
        .unwrap();
        assert_eq!(
            plain["params"],
            json!({"path": "/media/a.mp4", "work_id": "w2"})
        );
        assert!(serde_json::from_value::<BackendCommand>(json!({
            "command": "analyze_cut",
            "payload": {"path": "/media/a.mp4", "work_id": "w3", "again": 1},
        }))
        .is_err());
    }

    #[test]
    fn join_commands_forward_the_videos_in_order_and_nothing_else() {
        let paths = json!(["/media/b.mp4", "/media/a.mp4"]);
        let request = serde_json::from_value::<BackendCommand>(json!({
            "command": "join_videos",
            "payload": {"paths": paths, "work_id": "join-1"},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(request["method"], "join_videos");
        assert_eq!(
            request["params"],
            json!({"paths": paths, "work_id": "join-1"})
        );
        for (command, method) in [("get_join", "get_join"), ("cancel_join", "cancel_join")] {
            let request = serde_json::from_value::<BackendCommand>(json!({
                "command": command, "payload": {"work_id": "join-1"},
            }))
            .unwrap()
            .to_sidecar_request("r2")
            .unwrap();
            assert_eq!(request["method"], method);
            assert_eq!(request["params"], json!({"work_id": "join-1"}));
        }
        // one video is nothing to join, and an output path is never the webview's to name
        let one = serde_json::from_value::<BackendCommand>(json!({
            "command": "join_videos",
            "payload": {"paths": ["/media/a.mp4"], "work_id": "join-2"},
        }))
        .unwrap();
        assert_eq!(
            one.to_sidecar_request("r3").unwrap_err().code,
            "INVALID_REQUEST"
        );
        let request = serde_json::from_value::<BackendCommand>(json!({
            "command": "join_videos",
            "payload": {"paths": paths, "work_id": "join-3", "output": "/media/x.mp4"},
        }))
        .unwrap()
        .to_sidecar_request("r4")
        .unwrap();
        assert!(request["params"].get("output").is_none());
        assert!(serde_json::from_value::<BackendCommand>(json!({
            "command": "join_videos",
            "payload": {"paths": "/media/a.mp4", "work_id": "join-4"},
        }))
        .is_err());
    }

    #[test]
    fn cut_analysis_forwards_the_keyframe_cursor_only_when_given() {
        let paged = serde_json::from_value::<BackendCommand>(json!({
            "command": "get_cut_analysis",
            "payload": {"path": "/media/a.mp4", "keyframes_revision": 3, "keyframes_from": 4096},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(
            paged["params"],
            json!({"path": "/media/a.mp4", "keyframes_revision": 3, "keyframes_from": 4096})
        );

        let plain = serde_json::from_value::<BackendCommand>(json!({
            "command": "get_cut_analysis",
            "payload": {"path": "/media/a.mp4"},
        }))
        .unwrap()
        .to_sidecar_request("r2")
        .unwrap();
        assert_eq!(plain["params"], json!({"path": "/media/a.mp4"}));
    }

    #[test]
    fn waveform_forwards_the_audio_track_only_when_given() {
        let second = serde_json::from_value::<BackendCommand>(json!({
            "command": "get_waveform",
            "payload": {"path": "/media/a.mkv", "track": 1},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(
            second["params"],
            json!({"path": "/media/a.mkv", "track": 1})
        );

        let first = serde_json::from_value::<BackendCommand>(json!({
            "command": "get_waveform",
            "payload": {"path": "/media/a.mkv"},
        }))
        .unwrap()
        .to_sidecar_request("r2")
        .unwrap();
        assert_eq!(first["params"], json!({"path": "/media/a.mkv"}));

        for track in [json!(-1), json!("1"), json!(1.5)] {
            assert!(serde_json::from_value::<BackendCommand>(json!({
                "command": "get_waveform",
                "payload": {"path": "/media/a.mkv", "track": track},
            }))
            .is_err());
        }
    }

    #[test]
    fn source_track_check_forwards_only_the_path() {
        let request = serde_json::from_value::<BackendCommand>(json!({
            "command": "check_source_tracks",
            "payload": {"path": "/media/medal.mp4"},
        }))
        .unwrap()
        .to_sidecar_request("r1")
        .unwrap();
        assert_eq!(request["method"], "check_source_tracks");
        assert_eq!(request["params"], json!({"path": "/media/medal.mp4"}));
        assert!(serde_json::from_value::<BackendCommand>(json!({
            "command": "check_source_tracks",
            "payload": {},
        }))
        .is_err());
    }

    #[test]
    fn media_url_forwards_an_explicit_audio_track() {
        for track in [None, Some(0), Some(1)] {
            let mut payload = json!({"path": "/media/a.mkv"});
            if let Some(track) = track {
                payload["track"] = json!(track);
            }
            let request = serde_json::from_value::<BackendCommand>(json!({
                "command": "get_media_url", "payload": payload,
            }))
            .unwrap()
            .to_sidecar_request("r1")
            .unwrap();
            assert_eq!(request["params"], payload);
        }
        for track in [json!(-1), json!(true), json!("1"), json!(1.5)] {
            assert!(serde_json::from_value::<BackendCommand>(json!({
                "command": "get_media_url", "payload": {"path": "/media/a.mkv", "track": track},
            }))
            .is_err());
        }
    }

    #[test]
    fn send_to_commands_never_carry_a_webview_supplied_executable() {
        for (command, payload) in [
            (
                "install_generic_sendto",
                json!({"kind": "upscale", "executable_path": "C:\\Tuck\\Tuck.exe"}),
            ),
            (
                "repair_generic_sendto",
                json!({"kind": "upscale", "executable_path": "C:\\Tuck\\Tuck.exe"}),
            ),
            (
                "install_profile_sendto",
                json!({"profile_id": "p", "executable_path": "C:\\evil.exe"}),
            ),
            (
                "repair_profile_sendto",
                json!({"profile_id": "p", "action": "start", "executable_path": "C:\\evil.exe"}),
            ),
        ] {
            let request = serde_json::from_value::<BackendCommand>(
                json!({"command": command, "payload": payload}),
            )
            .expect("unknown payload fields are dropped, not forwarded")
            .to_sidecar_request("path")
            .unwrap();
            assert!(
                request["params"].get("executable_path").is_none(),
                "{command} forwarded an executable path"
            );
        }
        let request = BackendCommand::InstallProfileSendto {
            profile_id: "p".into(),
            action: Some("review".into()),
        }
        .to_sidecar_request("profile")
        .unwrap();
        assert_eq!(
            request["params"],
            json!({"profile_id": "p", "action": "review"})
        );
    }

    #[test]
    fn the_webview_cannot_request_a_backend_shutdown() {
        assert!(serde_json::from_value::<BackendCommand>(json!({"command": "shutdown"})).is_err());
    }

    #[test]
    fn settings_backup_commands_reach_the_sidecar_with_only_a_path() {
        for (command, method) in [
            ("export_settings_to_file", "export_settings_to_file"),
            ("import_settings_from_file", "import_settings_from_file"),
        ] {
            let parsed: BackendCommand = serde_json::from_value(
                json!({"command": command, "payload": {"path": "backup.json"}}),
            )
            .expect("allowlisted backup command");
            let request = parsed.to_sidecar_request("backup").unwrap();
            assert_eq!(request["method"], method);
            assert_eq!(request["params"], json!({ "path": "backup.json" }));
        }
        let reset: BackendCommand =
            serde_json::from_value(json!({"command": "reset_settings"})).expect("reset");
        let request = reset.to_sidecar_request("reset").unwrap();
        assert_eq!(request["method"], "reset_settings");
        assert_eq!(request["params"], json!({}));
    }

    #[test]
    fn lut_import_is_allowlisted_and_preserves_the_path() {
        let command: BackendCommand =
            serde_json::from_value(json!({"command":"load_lut","payload":{"path":"look.cube"}}))
                .unwrap();
        let request = command.to_sidecar_request("lut-test").unwrap();
        assert_eq!(request["method"], "load_lut");
        assert_eq!(request["params"]["path"], "look.cube");
    }

    #[test]
    fn frame_blending_settings_reach_the_sidecar_unchanged() {
        let request = json!({
            "source": "clip.mp4",
            "custom_fps": 29.97,
            "frame_blending": {
                "enabled": true,
                "amount": 1.5,
                "curve": "gaussian",
                "sigma": 0.25,
                "custom_weights": [1.0, 2.0, 1.0],
                "linear_light": true
            }
        });
        for command in [
            BackendCommand::CreatePlan {
                request: request.clone(),
            },
            BackendCommand::EnqueueWithOptions {
                request: request.clone(),
            },
        ] {
            let envelope = command
                .to_sidecar_request("blend-1")
                .expect("valid request");
            assert_eq!(envelope["params"]["request"], request);
        }
    }

    #[test]
    fn video_source_ranges_and_project_positions_reach_the_sidecar_unchanged() {
        let request = json!({
            "source": "clip.mp4",
            "segments": [{ "start": 10.0, "end": 60.0, "timeline_start": 0.0 }],
            "audio_tracks": [{ "track_id": "song", "clips": [{
                "source": "song.wav", "source_in": 0.0, "source_out": 60.0,
                "timeline_start": 0.0, "timeline_duration": 60.0
            }] }]
        });
        for command in [
            BackendCommand::CreatePlan {
                request: request.clone(),
            },
            BackendCommand::EnqueueWithOptions {
                request: request.clone(),
            },
            BackendCommand::CompilePreviewMix {
                request: request.clone(),
            },
        ] {
            let envelope = command.to_sidecar_request("placement-1").unwrap();
            assert_eq!(envelope["params"]["request"], request);
        }
    }

    #[test]
    fn hardware_encoding_requests_reach_the_sidecar_unchanged() {
        for encoder in ["h264_vaapi", "hevc_vaapi", "h264_nvenc", "hevc_nvenc"] {
            let preset = if encoder.ends_with("_nvenc") {
                "p5"
            } else {
                "balanced"
            };
            let request = json!({
                "source": "clip.mp4",
                "video_encoder": encoder,
                "preset": preset,
                "rate_control_method": "vbr",
                "target_size_bytes": 10485760,
                "two_pass": false
            });
            for command in [
                BackendCommand::CreatePlan {
                    request: request.clone(),
                },
                BackendCommand::EnqueueWithOptions {
                    request: request.clone(),
                },
            ] {
                assert!(reject_unsupported_backend_command(&command, "linux").is_ok());
                let envelope = command.to_sidecar_request("vaapi-1").unwrap();
                assert_eq!(envelope["params"]["request"], request);
            }
        }
    }
}
